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
from bobos_agent.turn import USAGE_KEY, Definition, Turn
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


# 1. Limits are for the session ----------------------------------------------------------


async def test_max_turns_is_a_session_limit(tmp_path: Path, home: Path) -> None:
    agent = sqlite_agent(tmp_path, max_turns=4)
    sid = "sesn_limits01"
    first = await collect(agent, "MANY", sid)  # 3 model requests
    assert run_result(first)["stop_reason"] == "end_turn" and run_result(first)["usage"]["num_turns"] == 3
    second = await collect(agent, "MANY", sid)  # only 1 request is left
    out = run_result(second)
    assert out["stop_reason"] == "max_turns" and out["usage"]["num_turns"] == 1
    third = await collect(agent, "hello", sid)  # nothing left: Bob does not start
    out = run_result(third)
    assert third.status.value == "COMPLETED" and out["stop_reason"] == "max_turns"
    assert "limit of 4 model requests" in third.content and out["usage"]["num_turns"] == 0
    fake_state = json.loads((home / ".bobos/fake-bob.json").read_text())
    assert [s["turns"] for s in fake_state["sessions"].values()] == [2], "Bob ran only twice"
    session = await agent.aget_session(sid)
    assert session.session_data[USAGE_KEY]["num_turns"] == 4


async def test_max_cost_is_a_session_limit(tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOBOS_FAKE_COST", "0.5")
    agent = sqlite_agent(tmp_path, max_cost=1.0)
    sid = "sesn_limits02"
    first = await collect(agent, "hello", sid)  # 1 request, 0.5
    assert run_result(first)["stop_reason"] == "end_turn"
    second = await collect(agent, "MANY", sid)  # 0.5 left: stops after one request
    assert run_result(second)["stop_reason"] == "max_cost" and run_result(second)["usage"]["cost"] == 0.5
    third = await collect(agent, "hello", sid)
    assert run_result(third)["stop_reason"] == "max_cost" and "cost limit of 1.0" in third.content
    assert run_result(third)["usage"]["cost"] == 0.0


def test_each_turn_gets_only_what_is_left(tmp_path: Path) -> None:
    data = {USAGE_KEY: {"num_turns": 7, "cost": 1.25}}
    turn = Turn(Definition(max_turns=10, max_cost=2.0), "x", session_id="s", session_data=data,
                cwd=tmp_path, home=tmp_path)
    assert turn.remaining() == (3, 0.75) and turn.exhausted() is None
    data[USAGE_KEY]["cost"] = 2.5
    assert turn.exhausted() == "max_cost"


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
    layout = Layout(mode=None, agent_dir=home, mcp_servers={}, hooks={"PreToolUse": [(None, "true")]})
    options = turn.options(layout)
    assert options.hooks["PreToolUse"][0].timeout is None


# 3. The SDK's rewrite of a tracked .bob/settings.json is never committed -------------------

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


async def test_without_the_restore_the_fake_shows_the_sdk_rewrite(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Proves the fake runs the SDK's real bridge path (the finding's scenario).
    monkeypatch.setattr(Workspace, "restore_sdk_settings", lambda self, before: None)
    ws = tmp_path / "ws" / ".bob"
    ws.mkdir(parents=True)
    (ws / "settings.json").write_text(SETTINGS)
    run = await collect(sqlite_agent(tmp_path), "hello", "sesn_settings2")
    assert {"path": ".bob/settings.json", "status": "M"} in run_result(run)["workspace"]["changed_files"]


def test_restore_keeps_bobs_edit_and_drops_a_leftover_bridge(tmp_path: Path) -> None:
    from bob_agent_sdk._hooks import bridge_group

    ws = Workspace(tmp_path, "s", {"path": str(tmp_path)})
    path = tmp_path / ".bob" / "settings.json"
    path.parent.mkdir()
    before = SETTINGS.encode()
    # A cut-off turn left the bridge in place, and Bob changed nothing: original bytes come back.
    path.write_text(json.dumps({"ibm-bob-shell": {"note": "café"}, "hooks": {"PreToolUse": [bridge_group()]}}))
    ws.restore_sdk_settings(before)
    assert path.read_bytes() == before
    # Bob added a setting: it stays, the bridge goes.
    path.write_text(json.dumps({"ibm-bob-shell": {"note": "x"}, "hooks": {"Stop": [bridge_group()]}}))
    ws.restore_sdk_settings(before)
    assert json.loads(path.read_text()) == {"ibm-bob-shell": {"note": "x"}}


# 4. An incomplete first clone does not block the session ---------------------------------


@pytest.fixture
def served_repo(tmp_path: Path) -> Iterator[str]:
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
