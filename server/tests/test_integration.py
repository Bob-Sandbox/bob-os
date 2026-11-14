"""Integration tests: real BobAgent turns through Agno's sandbox on Podman/Docker, with the
runtime's fake Bob mode (no credits). Run with `uv run pytest -m integration`.

Needs Postgres (see conftest), the engine, and the sandbox image (BOBOS_TEST_IMAGE,
default localhost/bobos-sandbox:0.1.0). Sandboxes are named bobos-dev-it-sbx-*.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import tempfile

import pytest

from conftest import make_settings, running_app
from test_api import types, wait_idle

pytestmark = pytest.mark.integration

IMAGE = os.environ.get("BOBOS_TEST_IMAGE", "localhost/bobos-sandbox:0.1.0")
ENGINE = os.environ.get("BOBOS_ENGINE") or shutil.which("podman") and "podman" or "docker"
PROJECT = "bobos-dev-it"
REPO = os.environ.get("BOBOS_TEST_REPO", "https://github.com/octocat/Hello-World")
AGENT = {"manifest": {"name": "it-agent", "approval": "ask"}, "instructions": "You help."}


def _engine_ready() -> bool:
    try:
        return subprocess.run([ENGINE, "image", "inspect", IMAGE], capture_output=True).returncode == 0
    except FileNotFoundError:
        return False


@pytest.fixture
def settings(database_url):
    if not _engine_ready():
        pytest.skip(f"{ENGINE} or the image {IMAGE} is not available")
    checkpoints = tempfile.mkdtemp(prefix="bobos-it-")
    yield make_settings(database_url, runner="sandbox", fake_bob=True, sandbox_image=IMAGE,
                        checkpoint_dir=checkpoints, project=PROJECT, engine=ENGINE)
    shutil.rmtree(checkpoints, ignore_errors=True)
    out = subprocess.run([ENGINE, "ps", "-aq", "--filter", f"name={PROJECT}-sbx"], capture_output=True, text=True)
    leftovers = out.stdout.split()
    if leftovers:
        subprocess.run([ENGINE, "rm", "-f", "-v", *leftovers], capture_output=True)
    assert not leftovers, f"sandbox containers left behind: {leftovers}"


def sandboxes() -> list[str]:
    out = subprocess.run([ENGINE, "ps", "-a", "--format", "{{.Names}}", "--filter", f"name={PROJECT}-sbx"],
                         capture_output=True, text=True)
    return out.stdout.split()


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


async def test_restart_reattaches_to_the_turn(settings):
    async with running_app(settings) as client:
        s = await start(client, "SLOW")
        await asyncio.sleep(8)
        before = (await client.get(f"/v1/sessions/{s['id']}/events")).json()["events"]
    # The server stopped during the turn (graceful shutdown detaches); the sandbox keeps running.
    assert sandboxes(), "the sandbox should outlive the server"
    async with running_app(settings) as client:
        s = await wait_idle(client, s["id"], timeout=120)
        assert s["reason"] == "end_turn", s
        events = (await client.get(f"/v1/sessions/{s['id']}/events?limit=1000")).json()["events"]
        assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
        assert events[: len(before)] == before
        assert types(events).count("agent.tool_call") == 1  # replayed events were not logged twice
        assert "session.error" not in types(events)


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
