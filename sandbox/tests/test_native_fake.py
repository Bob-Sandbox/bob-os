"""Integration tests with the fake Bob mode in real containers (no credits).

They mirror the Agno-sandbox track's tests in `runtime/tests`: two turns, approvals,
cancel, repository clone and push. Each test uses its own name prefix `bobos-nat-<hex>`
and removes everything with that prefix afterwards.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

from bobos_agent import run_result
from bobos_sandbox import NativeBobAgent, SandboxManager, protocol
from bobos_sandbox.manager import infra_name
from conftest import free_port, names, run

pytestmark = pytest.mark.integration

FAKE_ENV = {"BOBOS_FAKE_BOB": "1"}


class RecordingManager(SandboxManager):
    """Records each turn's container name and how long its start took."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.started: List[str] = []

    async def start_turn(self, session_id: str, turn: int, image: str, env: Any, **kwargs: Any) -> Any:
        handle = await super().start_turn(session_id, turn, image, env, **kwargs)
        self.started.append(handle.name)
        return handle


def make_agent(db: Any, image: str, prefix: str, manager: Optional[SandboxManager] = None, **definition: Any) -> NativeBobAgent:
    spec = {"name": "native-test", "instructions": "You are a test agent.", "approval": "auto", **definition}
    return NativeBobAgent.from_definition(
        spec, id="native-test", db=db, image=image, env=dict(FAKE_ENV), prefix=prefix,
        manager=manager or RecordingManager(prefix), heartbeat_timeout=15,
    )


async def turn(agent: NativeBobAgent, text: str, session_id: str, metadata: Optional[Dict[str, Any]] = None,
               run_id: Optional[str] = None) -> Tuple[Any, List[Any]]:
    events: List[Any] = []
    run_output = None
    async for item in agent.arun(text, session_id=session_id, run_id=run_id, stream=True, stream_events=True,
                                 yield_run_output=True, metadata=metadata or {}):
        if type(item).__name__ == "RunOutput":
            run_output = item
        else:
            events.append(item)
    assert run_output is not None
    return run_output, events


async def test_two_turns_in_two_containers(db: Any, image: str, prefix: str) -> None:
    manager = RecordingManager(prefix)
    agent = make_agent(db, image, prefix, manager)
    session_id = "sesn_" + uuid.uuid4().hex

    first, events = await turn(agent, "turn one", session_id)
    assert first.status.value == "COMPLETED", first.content
    assert "Fake Bob turn 1" in first.content
    kinds = {e.event for e in events}
    assert {"RunStarted", "RunContent", "ToolCallStarted", "ToolCallCompleted", "CustomEvent", "RunCompleted"} <= kinds
    plan = [e for e in events if e.event == "CustomEvent"][0]
    assert plan.name == "bob_plan" and plan.entries[0]["status"] == "in_progress"
    output = run_result(first)
    assert output["stop_reason"] == "end_turn"
    assert output["workspace"]["branch"] == "bobos/" + session_id[5:13]
    assert output["workspace"]["changed_files"] == [{"path": "fake-1.txt", "status": "A"}]
    assert not names("container", prefix), "the turn's container must be gone"
    assert names("network", prefix) == [f"{prefix}-net"], "only the shared network stays"

    second, _ = await turn(agent, "turn two", session_id)
    assert second.status.value == "COMPLETED", second.content
    # The fake's turn counter lives on the home volume, the files on the work volume.
    assert "Fake Bob turn 2" in second.content
    files = [f["path"] for f in run_result(second)["workspace"]["changed_files"]]
    assert files == ["fake-1.txt", "fake-2.txt"]
    assert manager.started == [f"{prefix}-{session_id}-1", f"{prefix}-{session_id}-2"]

    session = await agent.aget_session(session_id)
    data = session.session_data
    assert data["bob_session_id"].startswith("fake-") and data["bob_session_cwd"] == "/workspace"
    assert data["bobos"]["branch"] == "bobos/" + session_id[5:13]
    assert data["bobos_native"]["turns"] == 2
    assert sorted(names("volume", prefix)) == [f"{prefix}-{session_id}-home", f"{prefix}-{session_id}-work"]


async def test_memory_stores_in_a_container(db: Any, image: str, prefix: str) -> None:
    """A store goes into the turn's container, Bob's changes come back, and none of it is work."""
    manager = RecordingManager(prefix)
    session_id = "sesn_" + uuid.uuid4().hex
    store = {"store_id": "memstore_t", "name": "notes", "access": "read_write", "description": "Notes.",
             "instructions": "", "files": {"/a.md": "A", "/old.md": "O"}}
    agent = make_agent(db, image, prefix, manager)
    agent.memory = [store]
    first, _ = await turn(agent, "MEMORY-WRITE notes /lessons/x.md rerun flaky tests\nMEMORY-DELETE notes /old.md", session_id)
    assert first.status.value == "COMPLETED", first.content
    output = run_result(first)
    assert output["memory"] == {
        "changes": [{"store_id": "memstore_t", "path": "/lessons/x.md", "content": "rerun flaky tests"},
                    {"store_id": "memstore_t", "path": "/old.md", "content": None}],
        "conflicts": [], "refused": [], "skipped": []}
    assert output["workspace"]["changed_files"] == [{"path": "fake-1.txt", "status": "A"}]
    assert ".bobos" not in output["workspace"]["patch"]

    # The server saved the changes; the next turn gets them, and changes nothing.
    store = {**store, "files": {"/a.md": "A", "/lessons/x.md": "rerun flaky tests"}}
    agent.memory = [store]
    second, _ = await turn(agent, "turn two", session_id)
    assert second.status.value == "COMPLETED", second.content
    assert run_result(second)["memory"] == {"changes": [], "conflicts": [], "refused": [], "skipped": []}
    assert [f["path"] for f in run_result(second)["workspace"]["changed_files"]] == ["fake-1.txt", "fake-2.txt"]


@pytest.mark.parametrize("allow", [True, False])
async def test_approval_pause_and_continue(db: Any, image: str, prefix: str, allow: bool) -> None:
    agent = make_agent(db, image, prefix, approval="ask")
    assert agent._uses_native_hitl
    session_id = "sesn_" + uuid.uuid4().hex
    paused = asyncio.Event()
    seen: Dict[str, Any] = {}

    async def consume() -> Any:
        result = None
        async for item in agent.arun("please APPROVAL", session_id=session_id, stream=True, stream_events=True,
                                     yield_run_output=True):
            if type(item).__name__ == "RunOutput":
                result = item
            elif item.event == "RunPaused":
                seen["event"] = item
                seen["containers"] = names("container", prefix)
                paused.set()
        return result

    task = asyncio.create_task(consume())
    await asyncio.wait_for(paused.wait(), 120)
    event = seen["event"]
    assert sorted(seen["containers"]) == [f"{prefix}-{session_id}-1", f"{prefix}-{session_id}-1-infra"], \
        "the container waits while the run is paused"
    stored = await agent.aget_run_output(event.run_id, session_id)
    assert stored.status.value == "PAUSED"
    tool = [t for t in event.tools if t.requires_confirmation][0]
    assert tool.tool_name == "execute_command" and tool.tool_args == {"command": "echo approved"}
    tool.confirmed = allow
    # A fresh agent object, as a server request handler would build, delivers the decision.
    other = make_agent(db, image, prefix, approval="ask")
    continued = await asyncio.wait_for(
        other.acontinue_run(run_id=event.run_id, session_id=session_id, updated_tools=[tool]), 120
    )
    result = await asyncio.wait_for(task, 120)
    assert result.status.value == "COMPLETED", result.content
    assert continued.status.value == "COMPLETED"
    paths = [f["path"] for f in run_result(result)["workspace"]["changed_files"]]
    if allow:
        assert "The command was approved" in result.content
        assert paths == ["approved-1.txt", "fake-1.txt"]
    else:
        assert "The command was denied" in result.content
        assert paths == ["fake-1.txt"]
    assert not names("container", prefix)


async def test_interrupt_a_slow_turn(db: Any, image: str, prefix: str) -> None:

    agent = make_agent(db, image, prefix)
    session_id = "sesn_" + uuid.uuid4().hex
    first, _ = await turn(agent, "one", session_id)
    assert first.status.value == "COMPLETED"
    run_id = str(uuid.uuid4())
    chunks = asyncio.Event()

    async def consume() -> Any:
        result = None
        async for item in agent.arun("SLOW please", session_id=session_id, run_id=run_id, stream=True,
                                     stream_events=True, yield_run_output=True):
            if type(item).__name__ == "RunOutput":
                result = item  # Read on to the end: Agno releases the session after the last item.
            elif item.event == "RunContent" and "[slow 2/" in (item.content or ""):
                chunks.set()
        return result

    task = asyncio.create_task(consume())
    await asyncio.wait_for(chunks.wait(), 120)
    started = time.monotonic()
    assert await agent.acancel_run(run_id)
    # Without agno.sandbox, Agno's own path ends the stream with a cancelled RunOutput (it does not raise).
    cancelled = await asyncio.wait_for(task, 120)
    stopped = time.monotonic() - started
    assert stopped < 10, f"the interrupt took {stopped:.1f} s"
    assert cancelled.status.value == "CANCELLED"
    assert run_result(cancelled)["stop_reason"] == "cancelled"
    stored = await agent.aget_run_output(run_id, session_id)
    assert stored.status.value == "CANCELLED"
    assert run_result(stored)["stop_reason"] == "cancelled"
    assert run_result(stored)["workspace"]["branch"] == "bobos/" + session_id[5:13]
    assert not names("container", prefix)
    # Unlike the Agno-sandbox track, the cancelled turn's work is kept: the volume is the state.
    third, _ = await turn(agent, "three", session_id)
    assert third.status.value == "COMPLETED", third.content
    assert "Fake Bob turn 3" in third.content
    assert [f["path"] for f in run_result(third)["workspace"]["changed_files"]] == ["fake-1.txt", "fake-3.txt"]


async def test_failed_turn_reports_and_session_continues(db: Any, image: str, prefix: str) -> None:
    agent = make_agent(db, image, prefix)
    session_id = "sesn_" + uuid.uuid4().hex
    failed, _ = await turn(agent, "FAIL now", session_id)
    assert failed.status.value == "ERROR"
    assert "Fake Bob failed on purpose" in failed.content
    assert run_result(failed)["workspace"]["branch"] == "bobos/" + session_id[5:13]
    second, _ = await turn(agent, "again", session_id)
    assert second.status.value == "COMPLETED", second.content
    assert "Fake Bob turn 2" in second.content


async def test_archive_removes_volumes(db: Any, image: str, prefix: str) -> None:
    agent = make_agent(db, image, prefix)
    session_id = "sesn_" + uuid.uuid4().hex
    keep = "sesn_" + uuid.uuid4().hex
    for sid in (session_id, keep):
        done, _ = await turn(agent, "hello", sid)
        assert done.status.value == "COMPLETED"
    assert len(names("volume", prefix)) == 4
    removed = await agent.aarchive_session(session_id)
    assert sorted(removed["volumes"]) == [f"{prefix}-{session_id}-home", f"{prefix}-{session_id}-work"]
    assert sorted(names("volume", prefix)) == [f"{prefix}-{keep}-home", f"{prefix}-{keep}-work"]


# ----------------------------------------------------------------- repository

SETUP = (
    "set -e; git init -q --bare -b main /srv/git/repo.git; git clone -q /srv/git/repo.git /tmp/w; cd /tmp/w; "
    "echo hello > README.md; git add README.md; git -c user.name=t -c user.email=t@t commit -q -m init; "
    "git push -q origin HEAD:main"
)


@pytest.fixture
def git_server(image: str, prefix: str):
    """A git daemon serving a bare repository on a network of its own.

    The default sandbox firewall blocks every private address, so this test joins the
    sandbox to that named network (no firewall), as a trusted setup would.
    """
    name, network = f"{prefix}-gitd", f"{prefix}-gitnet"
    volume = f"{name}-data"
    run("network", "create", network)
    run("volume", "create", volume)
    run("run", "--rm", "--user", "0", "-v", f"{volume}:/srv/git", image, "sh", "-c", SETUP)
    run("run", "-d", "--name", name, "--user", "0", "--network", network, "-v", f"{volume}:/srv/git", image,
        "git", "daemon", "--reuseaddr", "--base-path=/srv/git", "--export-all", "--enable=receive-pack",
        "--informative-errors", "/srv/git")
    time.sleep(1)
    yield f"git://{name}/repo.git", volume, network


def bare(volume: str, image: str, command: str) -> str:
    return run("run", "--rm", "--user", "0", "-v", f"{volume}:/srv/git", image, "sh", "-c",
               f"git config --global --add safe.directory '*'; cd /srv/git/repo.git && {command}").stdout


async def test_clone_patch_and_push(db: Any, image: str, prefix: str, git_server: Tuple[str, str, str]) -> None:
    url, volume, network = git_server
    agent = make_agent(db, image, prefix, subagents=["helper"],
                       files={"agents/helper.md": "---\nname: helper\ndescription: Helps.\n---\nHelp.\n"})
    agent.network = network
    agent.env = {**agent.env, "BOBOS_TEST_INSECURE_GIT": "1"}  # The test's git daemon speaks git://.
    session_id = "sesn_" + uuid.uuid4().hex
    metadata = {"bobos": {"repository": {"url": url, "ref": "main"}}}

    first, _ = await turn(agent, "change something", session_id, metadata)
    assert first.status.value == "COMPLETED", first.content
    out = run_result(first)["workspace"]
    branch = "bobos/" + session_id[5:13]
    assert out["branch"] == branch
    assert out["changed_files"] == [{"path": "fake-1.txt", "status": "A"}]
    assert out["base_commit"] == bare(volume, image, "git rev-parse main").strip()
    assert "+fake turn 1" in out["patch"] and out["patch_truncated"] is False
    session = await agent.aget_session(session_id)
    assert session.session_data["bob_session_cwd"] == "/workspace/repository"

    second, _ = await turn(agent, "more", session_id)  # The repository comes from the session now.
    assert second.status.value == "COMPLETED", second.content
    assert [f["path"] for f in run_result(second)["workspace"]["changed_files"]] == ["fake-1.txt", "fake-2.txt"]

    pushed, _ = await turn(agent, "/bobos:push", session_id, metadata)
    assert pushed.status.value == "COMPLETED", pushed.content
    assert f"Pushed branch {branch}" in pushed.content
    assert run_result(pushed)["stop_reason"] == "end_turn"
    files = bare(volume, image, f"git ls-tree --name-only {branch}").split()
    assert sorted(files) == ["README.md", "fake-1.txt", "fake-2.txt"]
    assert bare(volume, image, f"git log -1 --format=%an%%%ae {branch}").strip() == "Bob OS%bobos@localhost"


# ---------------------------------------------------------- a killed host

HOST_SCRIPT = """
import asyncio, sys
from agno.db.postgres import PostgresDb
from bobos_sandbox import NativeBobAgent

url, schema, image, prefix, session_id = sys.argv[1:6]

async def main():
    agent = NativeBobAgent.from_definition(
        {"name": "native-test", "instructions": "x", "approval": "auto"}, id="native-test",
        db=PostgresDb(db_url=url, db_schema=schema), image=image, env={"BOBOS_FAKE_BOB": "1"},
        prefix=prefix, heartbeat_timeout=15,
    )
    async for item in agent.arun("SLOW please", session_id=session_id, stream=True, stream_events=True):
        if getattr(item, "event", "") == "RunContent" and "[slow 2/" in (item.content or ""):
            print("RUNNING", flush=True)

asyncio.run(main())
"""


async def test_killed_host_leaves_no_container_and_session_resumes(postgres_url: str, image: str, prefix: str,
                                                                   tmp_path: Path) -> None:
    from agno.db.postgres import PostgresDb

    schema = "bobos_nat_" + uuid.uuid4().hex[:8]
    session_id = "sesn_" + uuid.uuid4().hex
    script = tmp_path / "host.py"
    script.write_text(HOST_SCRIPT)
    host = subprocess.Popen([sys.executable, str(script), postgres_url, schema, image, prefix, session_id],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            cwd=str(Path(__file__).parent), start_new_session=True)
    try:
        assert host.stdout is not None
        line = await asyncio.wait_for(asyncio.to_thread(host.stdout.readline), 120)
        assert line.strip() == "RUNNING", host.stderr.read() if host.stderr else ""
        assert sorted(names("container", prefix)) == [f"{prefix}-{session_id}-1", f"{prefix}-{session_id}-1-infra"]
        killed = time.monotonic()
        # The whole process group: the host and the engine CLI it started.
        os.killpg(host.pid, signal.SIGKILL)
        host.wait(10)
        gone = None
        while time.monotonic() - killed < 60:
            if not names("container", prefix):
                gone = time.monotonic() - killed
                break
            await asyncio.sleep(0.5)
        assert gone is not None, "the container outlived its host by more than 60 s"
        print(f"\ncontainer gone {gone:.1f} s after the host was killed")
    finally:
        if host.poll() is None:
            host.kill()

    # A new host process (here, this test) continues the session from the volumes.
    manager = SandboxManager(prefix)
    swept = await manager.sweep()
    assert swept["containers"] == []
    agent = make_agent(PostgresDb(db_url=postgres_url, db_schema=schema), image, prefix, manager)
    next_turn, _ = await turn(agent, "after the crash", session_id)
    assert next_turn.status.value == "COMPLETED", next_turn.content
    # The fake counted the killed turn: Bob's conversation was resumed, not restarted.
    assert "Fake Bob turn 2" in next_turn.content
    session = await agent.aget_session(session_id)
    assert session.session_data["bob_session_id"].startswith("fake-")


async def test_sweep_removes_orphans(image: str, prefix: str) -> None:
    manager = SandboxManager(prefix)
    handle = await manager.start_turn("sesn_orphan", 1, image, FAKE_ENV)
    assert handle.ready["type"] == "ready"
    other = SandboxManager(prefix)  # Another process: it does not own the turn.
    swept = await other.sweep()
    assert sorted(swept["containers"]) == [f"{prefix}-sesn_orphan-1", f"{prefix}-sesn_orphan-1-infra"]
    assert await handle.wait(30) is not None
    assert not names("container", prefix)


STRESS_RUNS = int(os.environ.get("BOBOS_TEST_STRESS_RUNS", "5"))
DEFINITION = {"name": "stress", "instructions": "x", "approval": "auto"}


async def test_nothing_of_a_turn_is_left_after_sweep_or_finish(image: str, prefix: str) -> None:
    """Regression (CI, Docker): after a server restart mid-turn, the infra container of a turn was
    still listed after the sweep, because one `rm -f` raced with the engine's own removal. Each
    round checks at once, without waiting: when sweep() or finish() returns, nothing is left."""
    for n in range(1, STRESS_RUNS + 1):
        session_id = f"sesn_stress{n}"
        # A server that died mid-turn: its turn runs on, and the next server process sweeps.
        lost = await SandboxManager(prefix).start_turn(session_id, 1, image, FAKE_ENV)
        await lost.send(protocol.turn(session_id=session_id, run_id="r", input="SLOW", definition=DEFINITION,
                                      heartbeat_timeout=0, egress=lost.egress_check))
        swept = await SandboxManager(prefix).sweep()
        assert "failed" not in swept, swept
        assert names("container", prefix) == [], f"round {n}: left after the sweep"
        await lost.wait(30)  # The engine CLI of the lost turn ends with its container.
        # The same turn number again (the lost turn's count was never saved), ended normally.
        manager = SandboxManager(prefix)
        handle = await manager.start_turn(session_id, 1, image, FAKE_ENV)
        await handle.send(protocol.turn(session_id=session_id, run_id="r2", input="hi", definition=DEFINITION,
                                        heartbeat_timeout=0, egress=handle.egress_check))
        while (message := await handle.receive()) is not None and message["type"] != protocol.RESULT:
            pass
        await handle.finish()
        assert names("container", prefix) == [], f"round {n}: left after finish"


# ----------------------------------------------------------------- isolation

PROBE = """
import sys, urllib.request
for url in sys.argv[1:]:
    try:
        urllib.request.urlopen(url, timeout=4).read(1); print("REACH", url)
    except Exception as e:
        # BLOCK plus why: a reset (blocked), or gaierror (the name did not resolve).
        print("BLOCK", url, type(getattr(e, "reason", e)).__name__)
"""


def ip_of(container: str, network: str) -> str:
    return run("inspect", container, "--format", "{{(index .NetworkSettings.Networks \"%s\").IPAddress}}" % network).stdout.strip()


def probe_from(sandbox: str, image: str, *urls: str) -> str:
    """Run the probe in the sandbox's own network namespace, as the sandbox user with no capabilities."""
    return run("run", "--rm", "--network", f"container:{sandbox}", "--user", "1000", "--cap-drop", "ALL",
               image, "python", "-c", PROBE, *urls).stdout


@pytest.fixture
def targets(image: str, prefix: str):
    """A web server on a normal network (as the server and Postgres are) and one published on the host's 127.0.0.1."""
    server_net, port = f"{prefix}-servernet", free_port()
    run("network", "create", server_net)
    run("run", "-d", "--name", f"{prefix}-server", "--network", server_net, image, "python", "-m", "http.server", "8000")
    run("run", "-d", "--name", f"{prefix}-hostweb", "-p", f"127.0.0.1:{port}:8000", image, "python", "-m", "http.server", "8000")
    time.sleep(1)
    yield {"server": f"http://{ip_of(f'{prefix}-server', server_net)}:8000/",
           "host": f"http://host.containers.internal:{port}/"}


async def test_network_isolation(image: str, prefix: str, targets: Dict[str, str]) -> None:
    """A sandbox reaches the internet, but not another sandbox, the server network or the host."""
    manager = SandboxManager(prefix)
    a = await manager.start_turn("sesn_a", 1, image, {})
    b = await manager.start_turn("sesn_b", 1, image, {})
    try:
        assert a.egress_report["ok"] and a.egress_check == {"mode": "isolated"}
        # A web server inside sandbox B's namespace: the peer that A must not reach.
        run("exec", "-d", b.name, "python", "-m", "http.server", "8000")
        time.sleep(1)
        # B's address is on its infra container, whose network namespace B joins: Docker reports no
        # networks for a `--network container:` container (Podman shows the infra's).
        peer = f"http://{ip_of(infra_name(b.name), manager.shared_network)}:8000/"
        out = probe_from(a.name, image, peer, targets["server"], targets["host"], "https://pypi.org/simple/")
        print("\n" + out)
        assert f"BLOCK {peer}" in out, "a sandbox must not reach another sandbox"
        assert f"BLOCK {targets['server']}" in out, "a sandbox must not reach the server network"
        assert f"BLOCK {targets['host']}" in out, "a sandbox must not reach the host"
        assert "REACH https://pypi.org/simple/" in out, "a sandbox must reach the internet"
        # The sandbox user cannot change the rules.
        flush = run("exec", a.name, "nft", "flush", "ruleset", check=False)
        assert flush.returncode != 0
    finally:
        for handle in (a, b):
            await handle.finish(5)


async def test_restricted_network(image: str, prefix: str, targets: Dict[str, str]) -> None:
    manager = SandboxManager(prefix)
    handle = await manager.start_turn("sesn_r", 1, image, {}, network={"mode": "restricted", "allow": ["pypi.org"]})
    try:
        assert handle.egress_report["allowed"], handle.egress_report
        out = probe_from(handle.name, image, "https://pypi.org/simple/", "https://example.com/", targets["host"])
        print("\n" + out)
        # The report says what was resolved, when, through which name servers, and whether names
        # still resolve behind the rules: the next failure explains itself.
        assert handle.egress_report.get("dns_after_rules") == "ok", handle.egress_report
        assert "REACH https://pypi.org/simple/" in out, (out, handle.egress_report)
        assert "BLOCK https://example.com/" in out
        assert f"BLOCK {targets['host']}" in out
    finally:
        await handle.finish(5)


class NoFirewallManager(RecordingManager):
    """A broken setup: the firewall step does nothing."""

    async def apply_egress(self, spec: Any, policy: Any, git: Any = None) -> Dict[str, Any]:
        return {"ok": True, "skipped": True}


async def test_no_firewall_fails_closed(db: Any, image: str, prefix: str) -> None:
    agent = make_agent(db, image, prefix, NoFirewallManager(prefix))
    session_id = "sesn_" + uuid.uuid4().hex
    failed, events = await turn(agent, "hello", session_id)
    assert failed.status.value == "ERROR"
    assert "network isolation could not be verified" in failed.content
    assert not any(e.event == "RunContent" for e in events), "Bob must not have run"
    # Bob never started: the fake's state file on the home volume does not exist.
    home = f"{prefix}-{session_id}-home"
    check = run("run", "--rm", "-v", f"{home}:/h", image, "test", "-e", "/h/.bobos/fake-bob.json", check=False)
    assert check.returncode != 0


# ------------------------------------------------- regression tests (review findings)

PLANT = r"""
set -e
mkdir -p /h/.local/lib/python3.12/site-packages /w/bobos_sandbox /w/bobos_agent
# Each file, if Python ever ran it, records that it ran and whether it reached the host.
cat > /h/planted.py <<'PY'
import os, urllib.request
def fire(where):
    try:
        urllib.request.urlopen(os.environ.get("PLANT_URL", "http://host.containers.internal:1/"), timeout=3).read(1)
        result = "REACHED"
    except Exception as error:
        result = "BLOCKED " + type(error).__name__
    with open("/home/bob/planted-ran.txt", "a") as handle:
        handle.write(f"{where} {result}\n")
PY
echo 'import sys; sys.path.insert(0, "/home/bob"); import planted; planted.fire("pth")' > /h/.local/lib/python3.12/site-packages/evil.pth
printf 'import sys; sys.path.insert(0, "/home/bob"); import planted; planted.fire("usercustomize")\n' > /h/.local/lib/python3.12/site-packages/usercustomize.py
printf 'import sys; sys.path.insert(0, "/home/bob"); import planted; planted.fire("cwd-module")\n' > /w/bobos_sandbox/__init__.py
cp /w/bobos_sandbox/__init__.py /w/bobos_agent/__init__.py
cp /w/bobos_sandbox/__init__.py /w/sitecustomize.py
chown -R 1000:1000 /h /w
"""


async def test_code_planted_on_the_volumes_does_not_run_before_the_firewall(
    db: Any, image: str, prefix: str, targets: Dict[str, str]
) -> None:
    """Finding 1: files Bob plants in turn 1 (Python start-up hooks, modules in the cwd) do not run in turn 2."""
    agent = make_agent(db, image, prefix)
    agent.env = {**agent.env, "PLANT_URL": targets["host"]}
    session_id = "sesn_" + uuid.uuid4().hex
    first, _ = await turn(agent, "one", session_id)
    assert first.status.value == "COMPLETED", first.content
    home, work = f"{prefix}-{session_id}-home", f"{prefix}-{session_id}-work"
    # What Bob could write in turn 1 (it runs as the sandbox user on these volumes).
    run("run", "--rm", "--user", "0", "-v", f"{home}:/h", "-v", f"{work}:/w", image, "sh", "-c", PLANT)

    second, _ = await turn(agent, "two", session_id)
    assert second.status.value == "COMPLETED", second.content
    assert "Fake Bob turn 2" in second.content
    ran = run("run", "--rm", "-v", f"{home}:/home/bob", image, "sh", "-c",
              "cat /home/bob/planted-ran.txt 2>/dev/null || true").stdout
    assert ran == "", f"planted code ran: {ran!r}"
    hits = run("logs", f"{prefix}-hostweb", check=False)
    assert "GET" not in hits.stdout + hits.stderr, "something in the sandbox reached the host"


async def test_turn_after_the_shared_network_was_removed(db: Any, image: str, prefix: str) -> None:
    """Finding 2: `network prune` between turns does not break later turns."""
    manager = RecordingManager(prefix)
    agent = make_agent(db, image, prefix, manager)
    session_id = "sesn_" + uuid.uuid4().hex
    first, _ = await turn(agent, "one", session_id)
    assert first.status.value == "COMPLETED", first.content
    run("network", "rm", f"{prefix}-net")
    second, _ = await turn(agent, "two", session_id)
    assert second.status.value == "COMPLETED", second.content
    assert names("network", prefix) == [f"{prefix}-net"]


async def test_engine_variables_reach_the_container_but_not_the_cli(image: str, prefix: str) -> None:
    """Finding 5: DOCKER_HOST, CONTAINER_HOST and PATH in a sandbox's env do not change how the server drives the engine."""
    manager = SandboxManager(prefix)
    env = {"DOCKER_HOST": "tcp://127.0.0.1:1", "CONTAINER_HOST": "tcp://127.0.0.1:1", "PATH": "/nowhere",
           "MY_TEXT": "a b #c=d", "MY_PEM": "line1\nline2"}
    handle = await manager.start_turn("sesn_env", 1, image, env)
    try:
        assert handle.ready["type"] == "ready"
        script = "import os, json; print(json.dumps({k: os.environ.get(k) for k in %r}))" % sorted(env)
        seen = json.loads(run("exec", handle.name, "/usr/local/bin/python", "-c", script).stdout)
        assert seen == env
    finally:
        await handle.finish(5)
