"""Memory stores in the native protocol: messages, the runner as a local process, the host. No engine needed."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import pytest

from bobos_sandbox import protocol
from test_unit import LocalRunner, ScriptedManager, ScriptedTurn

NOTES = "memstore_notes"


def attachment(files: Dict[str, str] | None = None, **values: Any) -> Dict[str, Any]:
    return {"store_id": NOTES, "name": "notes", "access": "read_write", "description": "d", "instructions": None,
            "files": files if files is not None else {"/a.md": "A", "/old.md": "O"}, **values}


# ------------------------------------------------------------------ protocol


def test_turn_memory_entries_and_checks() -> None:
    entries = protocol.memory_entries([attachment()])
    assert entries == [{"store_id": NOTES, "name": "notes", "access": "read_write", "description": "d",
                        "instructions": None, "files": 2}]
    request = protocol.turn(session_id="s", run_id="r", input="x", definition={}, memory=entries)
    assert protocol.check_turn(request)["memory"] == entries
    assert "memory" not in protocol.turn(session_id="s", run_id="r", input="x", definition={}, memory=[])
    for bad in ([{**entries[0], "files": 2001}], [{**entries[0], "name": "Bad name"}], entries * 2,
                [{**entries[0], "access": "all"}], [{**entries[0], "store_id": f"s{i}", "name": f"n{i}"} for i in range(9)],
                {"not": "a list"}):
        with pytest.raises(protocol.ProtocolError):
            protocol.check_turn({**request, "memory": bad})
    with pytest.raises(protocol.ProtocolError):
        protocol.memory_entries([attachment({"/../x": "y"})])


def test_memory_file_and_change_checks() -> None:
    good = protocol.memory_file(NOTES, "/a.md", "A")
    assert protocol.decode(protocol.encode(good), protocol.HOST_TYPES) == good
    assert protocol.check_memory_file(good) == good
    for key, value in [("path", "a.md"), ("path", "/a/../b"), ("path", "/.bobos-x"), ("content", None),
                       ("content", "x" * (100 * 1024 + 1)), ("store_id", 3)]:
        with pytest.raises(protocol.ProtocolError):
            protocol.check_memory_file({**good, key: value})
    change = protocol.memory_change(NOTES, "/a.md", None)
    assert protocol.check_report(protocol.decode(protocol.encode(change), protocol.RUNNER_TYPES)) == change
    for key, value in [("path", "/a b"), ("content", 7), ("content", "é" * 60000), ("store_id", None)]:
        with pytest.raises(protocol.ProtocolError):
            protocol.check_report({**change, key: value})


def test_result_memory_notes_checks() -> None:
    notes = {"conflicts": [{"store_id": NOTES, "path": "/a.md"}],
             "refused": [{"store_id": NOTES, "path": "/odd name " + "x" * 900, "reason": "invalid path"}],
             "skipped": [{"store_id": NOTES, "reason": "the marker file is missing"}]}
    message = protocol.result(status="completed", output={"stop_reason": "end_turn"}, data={}, memory=notes)
    assert protocol.check_report(message)["memory"] == notes
    assert "memory" not in protocol.check_report(protocol.result(status="completed", output=None, data={}))
    for bad in ({**notes, "refused": [{**notes["refused"][0], "reason": "because"}]},
                {**notes, "conflicts": [{"store_id": NOTES, "path": "no-slash"}]},
                {**notes, "skipped": [{"store_id": NOTES, "reason": "x"}] * 9},
                {**notes, "refused": notes["refused"] * 801}):
        with pytest.raises(protocol.ProtocolError):
            protocol.check_report({**message, "memory": bad})


# -------------------------------------------------------------------- runner


async def start_with_memory(runner: LocalRunner, text: str, attachments: List[Dict[str, Any]],
                            between: List[Dict[str, Any]] | None = None) -> None:
    await runner.start()
    await runner.send(runner.request(text, memory=protocol.memory_entries(attachments)))
    for store in attachments:
        for path, content in store["files"].items():
            for extra in between or []:
                await runner.send(extra)
            await runner.send(protocol.memory_file(store["store_id"], path, content))


async def test_runner_turn_with_memory(tmp_path: Path) -> None:
    runner = LocalRunner(tmp_path)
    await start_with_memory(runner, "MEMORY-WRITE notes /lessons/x.md rerun flaky tests\nMEMORY-DELETE notes /old.md",
                            [attachment(), attachment({"/s.md": "S"}, store_id="memstore_std", name="std", access="read_only")],
                            between=[protocol.ping()])
    result, seen = await runner.until(protocol.RESULT)
    assert result["status"] == "completed", result
    changes = [m for m in seen if m["type"] == protocol.MEMORY_CHANGE]
    assert changes == [protocol.memory_change(NOTES, "/lessons/x.md", "rerun flaky tests"),
                       protocol.memory_change(NOTES, "/old.md", None)]
    assert seen.index(changes[-1]) < seen.index(result), "changes come before the result"
    assert result["memory"] == {"conflicts": [], "refused": [], "skipped": []}
    assert "memory" not in result["output"]
    assert result["output"]["workspace"]["changed_files"] == [{"path": "fake-1.txt", "status": "A"}]
    assert protocol.check_report(result)["memory"] == result["memory"]
    memory = runner.workspace / ".bobos/memory"
    assert (memory / "std/s.md").read_text() == "S"
    marker = json.loads((memory / "notes/.bobos-memory-store").read_text())
    # After sending them, the runner puts the changes in the marker's given.
    assert marker["store_id"] == NOTES and sorted(marker["given"]) == ["/a.md", "/lessons/x.md"]
    assert "notes" in (runner.home / ".bob/rules/bobos-memory.md").read_text()
    assert await runner.process.wait() == 0


async def test_runner_without_memory_sends_no_memory(tmp_path: Path) -> None:
    runner = LocalRunner(tmp_path)
    await runner.start()
    await runner.send(runner.request("hello"))
    result, seen = await runner.until(protocol.RESULT)
    assert "memory" not in result and not any(m["type"] == protocol.MEMORY_CHANGE for m in seen)
    assert not (runner.workspace / ".bobos").exists()


@pytest.mark.parametrize("bad", [
    protocol.memory_file("memstore_unknown", "/a.md", "A"),
    protocol.memory_file(NOTES, "/a b.md", "A"),
    {"type": "memory_file", "store_id": NOTES, "path": "/a.md"},
])
async def test_runner_fails_clearly_on_a_bad_memory_file(tmp_path: Path, bad: Dict[str, Any]) -> None:
    runner = LocalRunner(tmp_path)
    await runner.start()
    await runner.send(runner.request("hello", memory=protocol.memory_entries([attachment()])))
    await runner.send(bad)
    result = await runner.receive()
    assert result["type"] == "result" and result["status"] == "error"
    assert result["error"].startswith("The memory stores could not be received")
    assert await runner.process.wait() == 2
    assert not (runner.home / ".bobos/fake-bob.json").exists(), "Bob must not have run"


async def test_runner_interrupt_while_it_reads_the_memory(tmp_path: Path) -> None:
    runner = LocalRunner(tmp_path)
    await runner.start()
    await runner.send(runner.request("hello", memory=protocol.memory_entries([attachment()])))
    await runner.send(protocol.memory_file(NOTES, "/a.md", "A"))
    await runner.send(protocol.interrupt())
    result = await runner.receive()
    assert result["type"] == "result" and result["status"] == "cancelled"
    assert await runner.process.wait() == 0


async def test_changes_stay_left_changes_when_the_host_is_gone(tmp_path: Path) -> None:
    """The host closed the connection: the runner cannot know that it got the changes, so the
    marker keeps the old given and the next turn reports them again."""
    import asyncio

    runner = LocalRunner(tmp_path)
    await start_with_memory(runner, "MEMORY-WRITE notes /x.md hi\nSLOW", [attachment()])
    while "[slow 1/" not in (await runner.receive()).get("text", ""):
        pass
    runner.process.stdin.close()
    assert await asyncio.wait_for(runner.process.wait(), 15) == 0
    marker = json.loads((runner.workspace / ".bobos/memory/notes/.bobos-memory-store").read_text())
    assert "/x.md" not in marker["given"]

    again = LocalRunner(tmp_path)
    await start_with_memory(again, "hello", [attachment()])
    result, seen = await again.until(protocol.RESULT)
    assert [m for m in seen if m["type"] == protocol.MEMORY_CHANGE] == [protocol.memory_change(NOTES, "/x.md", "hi")]
    assert result["memory"]["conflicts"] == []


async def test_runner_stops_when_the_host_is_silent_while_it_reads_the_memory(tmp_path: Path) -> None:
    runner = LocalRunner(tmp_path)
    await runner.start()
    await runner.send(runner.request("hello", memory=protocol.memory_entries([attachment()]), heartbeat_timeout=1))
    import asyncio

    assert await asyncio.wait_for(runner.process.wait(), 15) == 0


# ---------------------------------------------------------------------- host


async def run_agent(messages: List[Dict[str, Any]], memory: Any, send_ok: bool = True) -> tuple[Any, ScriptedTurn]:
    from bobos_sandbox import NativeBobAgent

    turn = ScriptedTurn(messages)
    if not send_ok:
        async def refuse(message: Dict[str, Any]) -> bool:
            turn.sent.append(message)
            return message["type"] == protocol.TURN

        turn.send = refuse  # type: ignore[method-assign]
    agent = NativeBobAgent.from_definition({"name": "m", "instructions": "x", "approval": "auto"},
                                           manager=ScriptedManager(turn), memory=memory,
                                           redact=lambda text: text.replace("SECRET", "[redacted]"))
    run = None
    async for item in agent.arun("go", session_id="sesn_mem", stream=True, yield_run_output=True):
        if type(item).__name__ == "RunOutput":
            run = item
    return run, turn


def done(memory: Dict[str, Any] | None = None) -> Dict[str, Any]:
    return protocol.result(status="completed", output={"stop_reason": "end_turn", "usage": {}, "workspace": {}},
                           data={}, memory=memory)


async def test_host_sends_the_files_and_returns_memory_beside_the_workspace() -> None:
    from bobos_agent import run_result

    notes = {"conflicts": [{"store_id": NOTES, "path": "/a.md"}], "refused": [], "skipped": []}
    run, turn = await run_agent([
        protocol.memory_change(NOTES, "/new.md", "has SECRET"),
        protocol.memory_change(NOTES, "/old.md", None),
        done(notes),
    ], [attachment()])
    assert run.status.value == "COMPLETED"
    request = turn.sent[0]
    assert request["type"] == "turn" and request["memory"][0]["files"] == 2
    assert [m for m in turn.sent if m["type"] == protocol.MEMORY_FILE] == [
        protocol.memory_file(NOTES, "/a.md", "A"), protocol.memory_file(NOTES, "/old.md", "O")]
    result = run_result(run)
    assert "workspace" in result
    assert result["memory"] == {
        "changes": [{"store_id": NOTES, "path": "/new.md", "content": "has [redacted]"},
                    {"store_id": NOTES, "path": "/old.md", "content": None}],
        **notes}


async def test_host_without_memory_adds_nothing() -> None:
    from bobos_agent import run_result

    run, turn = await run_agent([done()], None)
    assert "memory" not in run_result(run) and "memory" not in turn.sent[0]
    assert not any(m["type"] == protocol.MEMORY_FILE for m in turn.sent)


@pytest.mark.parametrize("bad", [
    protocol.memory_change("memstore_other", "/x.md", "x"),
    protocol.memory_change(NOTES, "/never-sent.md", None),
    protocol.memory_change(NOTES, "/a b.md", "x"),
])
async def test_host_fails_the_turn_on_a_bad_memory_change(bad: Dict[str, Any]) -> None:
    from bobos_agent import run_result

    good = protocol.memory_change(NOTES, "/new.md", "N")
    run, _ = await run_agent([good, bad, done()], [attachment()])
    assert run.status.value == "ERROR" and "memory_change" in run.content
    # The runner counts what it sent as saved: the changes that passed still reach the server.
    assert run_result(run)["memory"]["changes"] == [{"store_id": NOTES, "path": "/new.md", "content": "N"}]


async def test_host_keeps_the_changes_of_a_failed_turn() -> None:
    from bobos_agent import run_result

    failed = protocol.result(status="error", output={"stop_reason": None, "usage": {}, "workspace": {}}, data={},
                             error="Fake Bob failed on purpose", memory={"conflicts": [], "refused": [], "skipped": []})
    run, _ = await run_agent([protocol.memory_change(NOTES, "/new.md", "N"), failed], [attachment()])
    assert run.status.value == "ERROR"
    assert run_result(run)["memory"]["changes"] == [{"store_id": NOTES, "path": "/new.md", "content": "N"}]


async def test_host_reports_the_runners_error_when_it_stops_before_the_files() -> None:
    """The runner refused the request: sending the files fails, and the runner's own result is the error."""
    early = protocol.result(status="error", output=None, data={}, error="Protocol 7 is not supported")
    run, turn = await run_agent([early], [attachment()], send_ok=False)
    assert run.status.value == "ERROR" and "Protocol 7" in run.content
    assert sum(1 for m in turn.sent if m["type"] == protocol.MEMORY_FILE) == 1, "stops after the first refused send"


def test_bad_memory_settings_are_refused() -> None:
    from bobos_sandbox import NativeBobAgent

    with pytest.raises(ValueError):
        NativeBobAgent.from_definition({"name": "m", "instructions": "x"}, manager=ScriptedManager(ScriptedTurn([])),
                                       memory=[attachment({"no-slash": "x"})])
