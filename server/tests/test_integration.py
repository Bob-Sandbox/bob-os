"""Integration tests: real turns in real sandboxes on Podman/Docker, with the runtime's fake
Bob mode (no credits). Run with `uv run pytest -m integration`.

Each test runs on both backends:
- native: `NativeBobAgent`, image BOBOS_TEST_NATIVE_IMAGE (default localhost/bobos-sandbox:<version>),
  works on unpatched Agno;
- agno: `BobAgent` in Agno's sandbox, image BOBOS_TEST_IMAGE (default localhost/bobos-sandbox:<version>-agno),
  skipped unless the venv's Agno carries the patches (runtime/agno-patches/apply.sh).
BOBOS_TEST_BACKENDS=native (or agno) limits the run. Sandbox resources are named bobos-dev-it-sbx-*.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import tempfile

import pytest

from bobos_server import __version__
from conftest import make_settings, running_app
from test_api import types, wait_idle

pytestmark = pytest.mark.integration

IMAGES = {
    "agno": os.environ.get("BOBOS_TEST_IMAGE", f"localhost/bobos-sandbox:{__version__}-agno"),
    "native": os.environ.get("BOBOS_TEST_NATIVE_IMAGE", f"localhost/bobos-sandbox:{__version__}"),
}
BACKENDS = [b for b in os.environ.get("BOBOS_TEST_BACKENDS", "native,agno").split(",") if b]
ENGINE = os.environ.get("BOBOS_ENGINE") or shutil.which("podman") and "podman" or "docker"
PROJECT = os.environ.get("BOBOS_TEST_PROJECT", "bobos-dev-it")  # the name prefix of every sandbox resource
REPO = os.environ.get("BOBOS_TEST_REPO", "https://github.com/octocat/Hello-World")
AGENT = {"manifest": {"name": "it-agent", "approval": "ask"}, "instructions": "You help."}


def _image_ready(image: str) -> bool:
    try:
        return subprocess.run([ENGINE, "image", "inspect", image], capture_output=True).returncode == 0
    except FileNotFoundError:
        return False


def _engine_list(kind: str) -> list[str]:
    fmt = "{{.Name}}" if kind in ("volume", "network") else "{{.Names}}"
    args = [ENGINE, kind, "ls", "--format", fmt] if kind in ("volume", "network") else [ENGINE, "ps", "-a", "--format", fmt]
    out = subprocess.run(args, capture_output=True, text=True).stdout.split()
    return [n for n in out if n.startswith(f"{PROJECT}-sbx")]


@pytest.fixture(scope="session", autouse=True)
def _remove_shared_network():
    yield
    subprocess.run([ENGINE, "network", "rm", "-f", f"{PROJECT}-sbx-net"], capture_output=True)


@pytest.fixture(params=BACKENDS)
def backend(request):
    return request.param


@pytest.fixture
def settings(database_url, backend):
    from bobos_server.runner import agno_patched

    image = IMAGES[backend]
    if backend == "agno" and not agno_patched():
        pytest.skip("the agno backend needs the Agno patches in this venv")
    if not _image_ready(image):
        pytest.skip(f"{ENGINE} or the image {image} is not available")
    checkpoints = tempfile.mkdtemp(prefix="bobos-it-")
    yield make_settings(database_url, runner="sandbox", sandbox_backend=backend, fake_bob=True,
                        sandbox_image=image, checkpoint_dir=checkpoints, project=PROJECT, engine=ENGINE)
    shutil.rmtree(checkpoints, ignore_errors=True)
    leftovers = _engine_list("container")
    if leftovers:
        subprocess.run([ENGINE, "rm", "-f", "-v", *leftovers], capture_output=True)
    # The shared sandbox network stays for the next test (the native manager caches it); it is
    # removed once at the end of the run.
    nets = [n for n in _engine_list("network") if n != f"{PROJECT}-sbx-net"]
    if nets:
        subprocess.run([ENGINE, "network", "rm", "-f", *nets], capture_output=True)
    vols = _engine_list("volume")
    if vols:
        subprocess.run([ENGINE, "volume", "rm", "-f", *vols], capture_output=True)
    assert not leftovers, f"sandbox containers left behind: {leftovers}"
    assert not nets, f"turn networks left behind: {nets}"


def sandboxes() -> list[str]:
    return _engine_list("container")


async def start(client, message, **extra):
    await client.post("/v1/agents/apply", json=AGENT)
    await client.put("/v1/secrets/BOB_API_KEY", json={"value": "not-a-real-key"})
    r = await client.post("/v1/sessions", json={"agent": "it-agent", "message": message, **extra})
    assert r.status_code == 200, r.text
    return r.json()


async def test_two_turns_with_restore(settings):
    async with running_app(settings) as client:
        s = await start(client, "first")
        s = await wait_idle(client, s["id"], timeout=120)
        assert s["reason"] == "end_turn", s
        assert sandboxes() == []  # the container is gone after the turn
        r = await client.post(f"/v1/sessions/{s['id']}/messages", json={"message": "second"})
        assert r.status_code == 200
        s = await wait_idle(client, s["id"], timeout=120)
        assert s["reason"] == "end_turn" and s["turns"] == 2
        events = (await client.get(f"/v1/sessions/{s['id']}/events?limit=1000")).json()["events"]
        assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
        texts = " ".join(e["data"].get("text", "") for e in events if e["type"] == "agent.message")
        assert "turn 1" in texts and "turn 2" in texts  # turn 2 continued the restored session
        result = (await client.get(f"/v1/sessions/{s['id']}/result")).json()
        paths = {f["path"] for f in result["workspace"]["changed_files"]}
        assert {"fake-1.txt", "fake-2.txt"} <= paths and "fake-2.txt" in result["workspace"]["patch"]


async def test_approval_allow_and_deny(settings):
    async with running_app(settings) as client:
        for decision in ("allow", "deny"):
            s = await start(client, "please APPROVAL")
            s = await wait_idle(client, s["id"], timeout=120, reason="awaiting_approval")
            approval = s["pending_approvals"][0]
            r = await client.post(f"/v1/sessions/{s['id']}/approvals/{approval['id']}", json={"decision": decision})
            assert r.status_code == 200, r.text
            s = await wait_idle(client, s["id"], timeout=120)
            assert s["reason"] == "end_turn", s
            evts = (await client.get(f"/v1/sessions/{s['id']}/events")).json()["events"]
            assert "approval.requested" in types(evts) and "user.approval" in types(evts)
            answer = " ".join(e["data"]["text"] for e in evts if e["type"] == "agent.message")
            files = {f["path"] for f in (await client.get(f"/v1/sessions/{s['id']}/result")).json()["workspace"]["changed_files"]}
            if decision == "allow":
                assert "approved" in answer
            else:
                assert "denied" in answer.lower()
            assert ("approved-1.txt" in files) == (decision == "allow")


async def test_interrupt(settings):
    async with running_app(settings) as client:
        s = await start(client, "SLOW")
        await asyncio.sleep(8)
        assert (await client.get(f"/v1/sessions/{s['id']}")).json()["state"] == "running"
        await client.post(f"/v1/sessions/{s['id']}/interrupt")
        s = await wait_idle(client, s["id"], timeout=60)
        assert s["reason"] == "interrupted", s
        await asyncio.sleep(2)
        assert sandboxes() == []
        r = await client.post(f"/v1/sessions/{s['id']}/messages", json={"message": "after the interrupt"})
        assert (await wait_idle(client, s["id"], timeout=120))["reason"] == "end_turn"


async def test_restart_during_a_turn(settings, backend):
    async with running_app(settings) as client:
        s = await start(client, "SLOW")
        await asyncio.sleep(8)
        before = (await client.get(f"/v1/sessions/{s['id']}/events")).json()["events"]
    # The server stopped during the turn (graceful shutdown).
    if backend == "agno":
        assert sandboxes(), "the agno sandbox should outlive the server"
    async with running_app(settings) as client:
        if backend == "agno":
            # Reattach: the same turn finishes, and replayed events are not logged twice.
            s = await wait_idle(client, s["id"], timeout=120)
            assert s["reason"] == "end_turn", s
            events = (await client.get(f"/v1/sessions/{s['id']}/events?limit=1000")).json()["events"]
            assert events[: len(before)] == before
            assert types(events).count("agent.tool_call") == 1
            assert "session.error" not in types(events)
        else:
            # Native: no reattach. The session is idle/error at once, its container is gone,
            # and the next message resumes Bob's conversation from the session volumes.
            s = (await client.get(f"/v1/sessions/{s['id']}")).json()
            assert (s["state"], s["reason"]) == ("idle", "error"), s
            events = (await client.get(f"/v1/sessions/{s['id']}/events")).json()["events"]
            assert events[: len(before)] == before and events[-2]["type"] == "session.error"
            for _ in range(40):
                if not sandboxes():
                    break
                await asyncio.sleep(1)
            assert sandboxes() == []
            r = await client.post(f"/v1/sessions/{s['id']}/messages", json={"message": "go on"})
            assert r.status_code == 200, r.text
            s = await wait_idle(client, s["id"], timeout=120)
            assert s["reason"] == "end_turn", s
            events = (await client.get(f"/v1/sessions/{s['id']}/events?limit=1000")).json()["events"]
            assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
            last = [e["data"]["text"] for e in events if e["type"] == "agent.message"]
            assert any("turn 2" in t for t in last), last  # the fake's counter on the home volume continued


async def test_archive_removes_session_volumes(settings, backend):
    if backend != "native":
        pytest.skip("only the native backend keeps per-session volumes")
    async with running_app(settings) as client:
        s = await start(client, "first")
        await wait_idle(client, s["id"], timeout=120)
        assert any(s["id"] in v for v in _engine_list("volume"))
        await client.post(f"/v1/sessions/{s['id']}/archive")
        assert not any(s["id"] in v for v in _engine_list("volume"))


async def test_delete_removes_session_volumes_and_rows(settings, backend):
    if backend != "native":
        pytest.skip("only the native backend keeps per-session volumes")
    async with running_app(settings) as client:
        s = await start(client, "first")
        await wait_idle(client, s["id"], timeout=120)
        assert any(s["id"] in v for v in _engine_list("volume"))
        assert (await client.delete(f"/v1/sessions/{s['id']}")).status_code == 204
        assert not any(s["id"] in v for v in _engine_list("volume"))
        assert (await client.get(f"/v1/sessions/{s['id']}/events")).status_code == 404


async def test_a_session_of_a_project_labels_its_volumes(settings, backend):
    if backend != "native":
        pytest.skip("only the native backend labels its resources with the project")
    from conftest import TOKEN
    from test_projects import as_key

    async with running_app(settings) as client:
        assert (await client.post("/v1/projects", json={"name": "payments"})).status_code == 200
        payments = as_key(client, TOKEN, "payments")
        s = await start(payments, "first")
        s = await wait_idle(payments, s["id"], timeout=120)
        assert s["reason"] == "end_turn", s
        volumes = [v for v in _engine_list("volume") if s["id"] in v]
        assert len(volumes) == 2
        for name in volumes:
            out = subprocess.run([ENGINE, "volume", "inspect", name, "--format", "{{json .Labels}}"],
                                 capture_output=True, text=True).stdout
            assert '"io.bobos.project":"payments"' in out.replace(" ", ""), out
        await payments.post(f"/v1/sessions/{s['id']}/archive")


async def test_repository_clone_and_patch(settings):
    async with running_app(settings) as client:
        s = await start(client, "work on the repo", repository={"url": REPO})
        s = await wait_idle(client, s["id"], timeout=180)
        assert s["reason"] == "end_turn", (await client.get(f"/v1/sessions/{s['id']}/events")).json()
        result = (await client.get(f"/v1/sessions/{s['id']}/result")).json()
        ws = result["workspace"]
        assert ws["branch"].startswith("bobos/") and ws["base_commit"] != ws["head_commit"]
        assert any(f["path"] == "fake-1.txt" for f in ws["changed_files"])
        assert "fake-1.txt" in ws["patch"]


PROBE = """
import socket, sys
def reach(host):
    try:
        socket.create_connection((host, 443), timeout=5).close()
        return "open"
    except OSError as error:
        return "blocked:" + type(error).__name__
print(reach(sys.argv[1]), reach(sys.argv[2]))
"""


async def test_restricted_environment_allows_only_listed_hosts(settings, backend):
    if backend != "native":
        pytest.skip("only the native backend enforces network.mode restricted")
    async with running_app(settings) as client:
        r = await client.post("/v1/environments/apply", json={
            "name": "locked", "network": {"mode": "restricted", "allow": ["pypi.org"]}})
        assert r.status_code == 200 and r.json()["status"] == "ready"
        s = await start(client, "SLOW", environment="locked")
        name = None
        for _ in range(30):
            # The turn container only: its name ends in the turn number. The infra, egress and git
            # helpers of the turn have the session id in their names too, and the egress helper
            # exits in under a second.
            names = [n for n in sandboxes() if s["id"] in n and n.rsplit("-", 1)[-1].isdigit()]
            if names:
                name = names[0]
                break
            await asyncio.sleep(1)
        assert name, "no turn container"
        await asyncio.sleep(3)  # the firewall is in place before the runner starts the turn
        # pypi.org is in the allow list; example.org is a public host that is not.
        out = subprocess.run([ENGINE, "exec", name, "python", "-c", PROBE, "pypi.org", "example.org"],
                             capture_output=True, text=True, timeout=60)
        assert out.returncode == 0, out.stderr
        allowed, other = out.stdout.split()
        # On failure, show the sandbox's name servers: gaierror means DNS failed, not the allow list.
        resolv = subprocess.run([ENGINE, "exec", name, "cat", "/etc/resolv.conf"], capture_output=True, text=True).stdout
        assert allowed == "open" and other.startswith("blocked"), (out.stdout, resolv)
        await client.post(f"/v1/sessions/{s['id']}/interrupt")
        await wait_idle(client, s["id"], timeout=60)
        await client.post(f"/v1/sessions/{s['id']}/archive")


async def test_subagent_work_and_its_approval_in_a_real_sandbox(settings):
    async with running_app(settings) as client:
        s = await start(client, "SUBAGENT APPROVAL")
        for _ in range(2):  # the agent's own approval, then the subagent's
            s = await wait_idle(client, s["id"], timeout=120, reason="awaiting_approval")
            approval = s["pending_approvals"][0]
            r = await client.post(f"/v1/sessions/{s['id']}/approvals/{approval['id']}", json={"decision": "allow"})
            assert r.status_code == 200, r.text
        s = await wait_idle(client, s["id"], timeout=120)
        assert s["reason"] == "end_turn", s
        evts = (await client.get(f"/v1/sessions/{s['id']}/events")).json()["events"]
        asked = [e["data"] for e in evts if e["type"] == "approval.requested"]
        assert "subagent" not in asked[0] and asked[1]["subagent"] == {"name": "helper", "call_id": "fake-spawn-1"}
        linked = [(e["type"], e["data"].get("tool_call_id") or e["data"].get("text")) for e in evts if "subagent" in e["data"]
                  and e["type"] != "approval.requested"]
        assert linked == [
            ("agent.tool_call", "fake-sub-run-1"), ("agent.tool_result", "fake-sub-run-1"),
            ("agent.message", "I will list the files."), ("agent.message", "Now I read a file."),
            ("agent.tool_call", "fake-sub-read-1"), ("agent.tool_result", "fake-sub-read-1"),
            ("agent.message", "helper checked the files"), ("subagent.completed", None),
        ]
        answer = (await client.get(f"/v1/sessions/{s['id']}/result")).json()["answer"]
        assert "helper" not in answer
        done = [e for e in evts if e["type"] == "turn.completed"][-1]
        assert done["data"]["usage"]["num_turns"] == 2  # the agent's request and the subagent's
