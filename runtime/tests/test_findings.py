"""Regression tests for the five review findings (runtime). No container, no credits."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator

import pytest

from bobos_agent import BobAgent, run_result
from bobos_agent.materialize import command_hook
from bobos_agent.turn import Definition, Turn
from bobos_agent.workspace import Workspace, WorkspaceError, encode_patch


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    monkeypatch.setenv("HOME", str(path))
    monkeypatch.setenv("BOBOS_FAKE_BOB", "1")
    return path


async def collect(agent: BobAgent, text: str, session_id: str) -> Any:
    run = None
    async for item in agent.arun(text, session_id=session_id, stream=True, stream_events=True, yield_run_output=True):
        if type(item).__name__ == "RunOutput":
            run = item
    return run


def sqlite_agent(tmp_path: Path, **values: Any) -> BobAgent:
    from agno.db.sqlite import SqliteDb

    return BobAgent(name="t", instructions="T", approval="auto", db=SqliteDb(db_file=str(tmp_path / "db.sqlite")),
                    cwd=str(tmp_path / "ws"), **values)


# 1. Limits are for the session: counted by the server when it sends a budget, else here ---


async def test_without_a_server_the_limit_is_counted_in_session_data(tmp_path: Path, home: Path) -> None:
    agent = sqlite_agent(tmp_path, max_turns=4)
    sid = "sesn_limits01"
    first = await collect(agent, "MANY", sid)  # 3 model requests
    assert run_result(first)["stop_reason"] == "end_turn" and run_result(first)["usage"]["num_turns"] == 3
    out = run_result(await collect(agent, "MANY", sid))  # 1 request is left
    assert out["stop_reason"] == "max_turns" and out["usage"]["num_turns"] == 1
    third = await collect(agent, "hello", sid)  # nothing left: Bob does not start
    assert run_result(third)["stop_reason"] == "max_turns" and "Bob was not started" in third.content
    session = await agent.aget_session(sid)
    assert session.session_data["bobos_usage"]["num_turns"] == 4


async def test_without_a_server_max_cost_is_counted(tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOBOS_FAKE_COST", "0.5")
    agent = sqlite_agent(tmp_path, max_cost=1.0)
    assert run_result(await collect(agent, "hello", "sesn_limits02"))["stop_reason"] == "end_turn"
    out = run_result(await collect(agent, "MANY", "sesn_limits02"))
    assert out["stop_reason"] == "max_cost" and out["usage"]["cost"] == 0.5


def test_the_servers_budget_wins_over_session_data(tmp_path: Path) -> None:
    """With `bobos.budget`, totals in session data (which the sandbox can write) change nothing."""
    planted = {"bobos_usage": {"num_turns": 0, "cost": 0.0}}
    turn = Turn(Definition(max_turns=10), "x", session_id="s", session_data=planted,
                request={"budget": {"max_turns": 0, "max_cost": None}}, cwd=tmp_path, home=tmp_path)
    assert turn.exhausted() == "max_turns"
    turn = Turn(Definition(max_turns=10), "x", session_id="s", session_data={"bobos_usage": {"num_turns": 99}},
                request={"budget": {"max_turns": 3, "max_cost": None}}, cwd=tmp_path, home=tmp_path)
    assert turn.remaining() == (3, None) and turn.exhausted() is None
    # Standalone, a planted total that is not a number counts as 0.
    turn = Turn(Definition(max_turns=10), "x", session_id="s", session_data={"bobos_usage": {"num_turns": "x"}},
                cwd=tmp_path, home=tmp_path)
    assert turn.remaining() == (10, None)


@pytest.mark.parametrize("allow", [True, False])
async def test_an_approval_turn_reports_whole_number_usage(tmp_path: Path, home: Path, allow: bool) -> None:
    """Regression: fake Bob reported the approval decision (True) as num_turns."""
    async def approve(tool: str, arguments: Any, call_id: str, subagent: Any = None) -> bool:
        return allow

    turn = Turn(Definition(name="t", instructions="T", approval="ask"), "APPROVAL", session_id="sesn_appr0001",
                session_data={}, cwd=tmp_path / "ws", home=home, approve=approve)
    async for _ in turn.events():
        pass
    usage = turn.output["usage"]
    assert type(usage["num_turns"]) is int and usage["num_turns"] == 1 and type(usage["num_tool_calls"]) is int


async def test_no_budget_left_does_not_start_bob(tmp_path: Path, home: Path) -> None:
    agent = sqlite_agent(tmp_path, max_turns=5)
    run = None
    async for item in agent.arun("hello", session_id="sesn_limits03", stream=True, stream_events=True,
                                 yield_run_output=True, metadata={"bobos": {"budget": {"max_turns": 0}}}):
        if type(item).__name__ == "RunOutput":
            run = item
    out = run_result(run)
    assert run.status.value == "COMPLETED" and out["stop_reason"] == "max_turns"
    assert "Bob was not started" in run.content and out["usage"]["num_turns"] == 0
    assert not (home / ".bobos/fake-bob.json").exists(), "Bob never ran"


async def test_a_cancelled_turn_reports_bobs_usage(tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Cancel while Bob works: the turn still reads Bob's usage (regression: it reported cost 0)."""
    import asyncio

    monkeypatch.setenv("BOBOS_FAKE_COST", "0.25")
    turn = Turn(Definition(name="t", instructions="T", approval="auto"), "SLOW", session_id="sesn_cancel01",
                session_data={}, cwd=tmp_path / "ws", home=home)

    async def run() -> None:
        async for _ in turn.events():
            pass

    task = asyncio.create_task(run())
    await asyncio.sleep(2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert turn.output["usage"]["cost"] == 0.25 and turn.output["usage"]["num_turns"] == 1
    assert turn.output["stop_reason"] == "cancelled"


# 2. Hook timeouts --------------------------------------------------------------------


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(out) and not out.startswith("Z")


async def test_hook_timeout_denies_and_kills_the_process_group(tmp_path: Path) -> None:
    hook = command_hook(f"sleep 60 & echo $! > {tmp_path}/pid; wait", tmp_path, timeout=0.5)
    reply = await hook({"hook_event_name": "PreToolUse", "tool_name": "execute_command"})
    specific = reply["hookSpecificOutput"]
    assert specific["permissionDecision"] == "deny" and "hook timed out" in specific["permissionDecisionReason"]
    pid = int((tmp_path / "pid").read_text())
    for _ in range(20):
        if not alive(pid):
            break
        time.sleep(0.1)
    assert not alive(pid), "the hook's child process must be killed"
    # An event that cannot be blocked goes on without an answer.
    assert await command_hook("sleep 5", tmp_path, timeout=0.2)({"hook_event_name": "PostToolUse"}) is None


async def test_cancelled_hook_kills_its_process(tmp_path: Path) -> None:
    import asyncio

    task = asyncio.create_task(command_hook(f"echo $$ > {tmp_path}/pid; sleep 60", tmp_path)({}))
    for _ in range(50):
        if (tmp_path / "pid").exists() and (tmp_path / "pid").read_text().strip():
            break
        await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not alive(int((tmp_path / "pid").read_text()))


def test_the_sdk_timeout_cannot_cancel_a_hook_first(tmp_path: Path, home: Path) -> None:
    from bobos_agent.materialize import Layout

    turn = Turn(Definition(), "x", session_id="s", session_data={}, cwd=tmp_path, home=home)
    layout = Layout(mode=None, agent_dir=home, mcp_servers={}, hooks={"PreToolUse": [(None, "true", 60.0)]})
    options = turn.options(layout)
    assert options.hooks["PreToolUse"][0].timeout is None


# 3. A tracked .bob/settings.json is never changed (the SDK's hooks are in Bob's global settings)

SETTINGS = '{\n    "ibm-bob-shell": {"note": "café"},\n    "hooks": {}\n}'


async def test_tracked_bob_settings_is_not_committed(tmp_path: Path, home: Path) -> None:
    ws = tmp_path / "ws" / ".bob"
    ws.mkdir(parents=True)
    (ws / "settings.json").write_text(SETTINGS)  # tracked: part of the session's base commit
    agent = sqlite_agent(tmp_path)
    run = await collect(agent, "hello", "sesn_settings1")
    assert run.status.value == "COMPLETED", run.content
    assert run_result(run)["workspace"]["changed_files"] == [{"path": "fake-1.txt", "status": "A"}]
    assert (ws / "settings.json").read_text() == SETTINGS


# 4. An incomplete first clone does not block the session ---------------------------------


@pytest.fixture
def served_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    monkeypatch.setenv("BOBOS_TEST_INSECURE_GIT", "1")  # A local http server stands in for an https host.
    source = tmp_path / "source"
    subprocess.run(["git", "init", "-q", "-b", "main", str(source)], check=True)
    (source / "README.md").write_text("hi\n")
    git = ["git", "-C", str(source), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "init"], check=True)
    served = tmp_path / "served"
    subprocess.run(["git", "clone", "-q", "--bare", str(source), str(served / "repo.git")], check=True)
    subprocess.run(["git", "-C", str(served / "repo.git"), "update-server-info"], check=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=str(served)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/repo.git"
    server.shutdown()


def test_failed_first_clone_can_be_retried(tmp_path: Path, served_repo: str) -> None:
    state: dict[str, Any] = {}
    ws = Workspace(tmp_path / "ws", "sesn_clone001", state)
    with pytest.raises(WorkspaceError):
        ws.prepare({"url": served_repo, "ref": "no-such-ref"})
    assert not (tmp_path / "ws" / "repository").exists() and "base_commit" not in state
    # A killed clone can also leave a half-written repository folder.
    junk = tmp_path / "ws" / "repository"
    junk.mkdir()
    (junk / "half").write_text("x")
    ws.prepare({"url": served_repo, "ref": "main"})
    assert (junk / "README.md").read_text() == "hi\n" and not (junk / "half").exists()
    assert state["base_commit"]


# 5. Non-UTF-8 content and non-ASCII paths -------------------------------------------------


def test_non_utf8_patch_and_non_ascii_path(tmp_path: Path) -> None:
    ws = Workspace(tmp_path / "ws", "sesn_bytes001", {})
    ws.prepare(None)
    (ws.path / "ä.txt").write_bytes(b"caf\xe9\n")  # Latin-1, as in much IBM i source
    ws.commit("latin-1")
    report = ws.report()
    assert report["changed_files"] == [{"path": "ä.txt", "status": "A"}]
    raw = subprocess.run(["git", "diff", "--binary", "--no-color", report["base_commit"], "HEAD"],
                         cwd=ws.path, capture_output=True, check=True).stdout
    assert base64.b64decode(report["patch_base64"]) == raw
    assert "�" in report["patch"]
    # The bytes apply: a fresh checkout of the base plus the patch gives the same file.
    check = tmp_path / "check"
    subprocess.run(["git", "clone", "-q", str(ws.path), str(check)], check=True)
    subprocess.run(["git", "-C", str(check), "checkout", "-q", report["base_commit"]], check=True)
    subprocess.run(["git", "-C", str(check), "apply", "-"], input=raw, check=True)
    assert (check / "ä.txt").read_bytes() == b"caf\xe9\n"


def test_utf8_patch_has_no_base64_and_truncates_on_a_line() -> None:
    assert "patch_base64" not in encode_patch("é\n".encode())
    raw = ("x" * 99 + "\n").encode() * 30
    out = encode_patch(raw, limit=250)
    assert out["patch_truncated"] and out["patch"] == ("x" * 99 + "\n") * 2
