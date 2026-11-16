"""The host checks every runner message: known fields only, right types, within limits. A bad
report or a silent sandbox ends the turn as an error, and the container is removed. No containers."""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

import pytest

from bobos_sandbox import protocol
from bobos_sandbox.agent import NativeBobAgent


def good_result(**output: Any) -> Dict[str, Any]:
    return {"type": "result", "status": "completed", "error": None, "session_data": {"bob_session_id": "b"},
            "output": {"stop_reason": "end_turn", "usage": {"cost": 0.5, "num_turns": 1},
                       "workspace": {"branch": "bobos/x", "changed_files": [{"path": "a", "status": "M"}],
                                     "patch": "diff", "patch_truncated": False}, **output}}


def test_a_good_result_keeps_known_fields_only() -> None:
    message = good_result(extra="dropped")
    message["output"]["usage"]["bogus"] = 1
    message["session_data"]["bobos_usage"] = {"cost": 0}
    checked = protocol.check_report(message)
    assert "extra" not in checked["output"] and "bogus" not in checked["output"]["usage"]
    assert checked["session_data"] == {"bob_session_id": "b"}
    assert checked["output"]["workspace"]["changed_files"] == [{"path": "a", "status": "M"}]


@pytest.mark.parametrize("change", [
    lambda m: m["output"]["usage"].update(cost=float("nan")),
    lambda m: m["output"]["usage"].update(cost=-1),
    lambda m: m["output"]["usage"].update(num_turns="3"),
    lambda m: m["output"]["usage"].update(num_turns=True),  # fake Bob's approval path sent this
    lambda m: m["output"]["usage"].update(num_turns=1.5),
    lambda m: m["output"]["usage"].update(duration_ms=None),
    lambda m: m["output"]["usage"].update(cost=True),
    lambda m: m["output"]["workspace"].update(changed_files=[{"path": "a", "status": "M"}] * 2001),
    lambda m: m["output"]["workspace"].update(patch="x" * (protocol.PATCH_LIMIT + 1)),
    lambda m: m["output"].update(stop_reason=["end_turn"]),
    lambda m: m.update(status="done"),
    lambda m: m.update(error="e" * (protocol.TEXT_LIMIT + 1)),
    lambda m: m["session_data"].update(bobos={"repository": {"url": 5}}),
])
def test_a_bad_result_is_refused(change: Any) -> None:
    message = good_result()
    change(message)
    with pytest.raises(protocol.ProtocolError):
        protocol.check_report(message)


def test_events_are_checked() -> None:
    assert protocol.check_report({"type": "usage", "cost": 0.1, "x": 1}) == {"type": "usage", "cost": 0.1}
    for bad in ({"type": "usage", "cost": float("inf")}, {"type": "text", "text": 5},
                {"type": "tool_result", "tool_call_id": "c", "tool": "t", "output": "o", "is_error": "no"},
                {"type": "plan", "entries": "x"}, {"type": "approval_request", "id": 1, "tool": "t", "input": {}}):
        with pytest.raises(protocol.ProtocolError):
            protocol.check_report(bad)


class StubHandle:
    """A turn process that plays back runner messages, then stays silent."""

    def __init__(self, messages: List[Dict[str, Any]]) -> None:
        self.messages = list(messages)
        self.ready = {"type": "ready", "protocol": protocol.PROTOCOL_VERSION}
        self.egress_check = None
        self.stderr_tail: List[str] = []
        self.finished = False
        self.sent: List[Dict[str, Any]] = []

    async def send(self, message: Dict[str, Any]) -> bool:
        self.sent.append(message)
        return True

    async def receive(self) -> Optional[Dict[str, Any]]:
        if self.messages:
            return self.messages.pop(0)
        await asyncio.sleep(3600)  # a runner that never answers
        return None

    async def finish(self, timeout: float = 30) -> None:
        self.finished = True

    def take_git_events(self) -> List[Dict[str, Any]]:
        return []

    async def stop_git(self) -> List[Dict[str, Any]]:
        return []


class StubManager:
    def __init__(self, handle: StubHandle) -> None:
        self.handle = handle

    async def start_turn(self, *args: Any, **kwargs: Any) -> StubHandle:
        return self.handle

    def forget(self, handle: Any) -> None:
        pass


async def run(agent: NativeBobAgent) -> Any:
    final = None
    async for item in agent.arun("hi", session_id="sesn_stub0001", stream=True, yield_run_output=True):
        if type(item).__name__ == "RunOutput":
            final = item
    return final


def agent(handle: StubHandle, **values: Any) -> NativeBobAgent:
    return NativeBobAgent.from_definition({"name": "t", "instructions": "x", "approval": "auto"}, id="t",
                                          manager=StubManager(handle), **values)


async def test_a_bad_report_ends_the_turn_as_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("bobos_sandbox.agent.STOP_GRACE_SECONDS", 0.2)
    bad = good_result()
    bad["output"]["usage"]["cost"] = -3
    handle = StubHandle([{"type": "text", "text": "hello "}, bad])
    out = await run(agent(handle))
    assert out.status.value == "ERROR" and "invalid result" in str(out.content)
    assert handle.finished and {"type": "interrupt"} in handle.sent


async def test_a_silent_sandbox_hits_the_deadline_and_is_removed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("bobos_sandbox.agent.DEADLINE_GRACE_SECONDS", 0.5)
    monkeypatch.setattr("bobos_sandbox.agent.STOP_GRACE_SECONDS", 0.2)
    handle = StubHandle([{"type": "text", "text": "working "}])
    out = await asyncio.wait_for(run(agent(handle, max_turn_seconds=0.5)), 10)
    assert out.status.value == "ERROR" and "deadline" in str(out.content)
    assert handle.finished, "the container is removed"


# A tool call id as Bob sends it: the model's thought signature rides in it (seen: 13,596 characters).
LONG_ID = "call_14351211998768502698__thought__" + "AY89a19MfRmwGUmt7WiBPql/" * 565


def test_a_tool_call_id_with_a_thought_signature_passes() -> None:
    assert 13000 < len(LONG_ID) < protocol.ID_LIMIT
    call = {"type": "tool_call", "tool_call_id": LONG_ID, "tool": "write_file", "input": {"path": "a"}}
    assert protocol.check_report(call)["tool_call_id"] == LONG_ID


def test_salvage_report_shortens_what_it_can() -> None:
    huge = "x" * (protocol.ID_LIMIT + 1)
    call = protocol.salvage_report({"type": "tool_call", "tool_call_id": huge, "tool": "write_file",
                                    "input": {"content": "y" * (protocol.JSON_LIMIT + 1)}})
    result = protocol.salvage_report({"type": "tool_result", "tool_call_id": huge, "tool": "write_file",
                                      "output": "z" * (protocol.TOOL_OUTPUT_LIMIT + 5), "is_error": "no"})
    assert call is not None and result is not None
    assert call["tool_call_id"].startswith("bobos-cut-") and call["tool_call_id"] == result["tool_call_id"]
    assert call["input"]["bobos_note"].startswith("The input is not shown: tool input is")
    assert len(result["output"]) == protocol.TOOL_OUTPUT_LIMIT and result["output"].endswith(protocol.CUT_MARK)
    assert result["is_error"] is False
    text = protocol.salvage_report({"type": "text", "text": "t" * (protocol.TEXT_LIMIT + 1)})
    assert text is not None and len(text["text"]) == protocol.TEXT_LIMIT
    for gone in ({"type": "text", "text": 5}, {"type": "plan", "entries": "x"},
                 {"type": "result", "status": "nope"}, {"type": "approval_request", "id": huge}):
        assert protocol.salvage_report(gone) is None


async def test_a_bad_log_message_does_not_end_the_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("bobos_sandbox.agent.STOP_GRACE_SECONDS", 0.2)
    huge = "x" * (protocol.ID_LIMIT + 1)
    handle = StubHandle([
        {"type": "tool_call", "tool_call_id": huge, "tool": "write_file", "input": {"path": "a"}},
        {"type": "tool_result", "tool_call_id": huge, "tool": "write_file", "output": "ok", "is_error": False},
        {"type": "text", "text": 5},
        {"type": "plan", "entries": "x"},
        {"type": "text", "text": "done"},
        good_result(),
    ])
    out = await run(agent(handle))
    assert out.status.value == "COMPLETED", out.content
    assert {"type": "interrupt"} not in handle.sent
    tools = [t for t in (out.tools or []) if t.tool_name == "write_file"]
    assert len(tools) == 1 and tools[0].result == "ok" and tools[0].tool_call_id.startswith("bobos-cut-")
    warnings = (out.metadata or {}).get("bobos", {}).get("warnings") or []
    assert len(warnings) == 4, out.metadata
    assert warnings[0].startswith("Bob OS shortened a tool_call message from the sandbox: tool_call_id is")
    assert warnings[3].startswith("Bob OS left out a plan message from the sandbox")


async def test_a_bad_approval_request_still_ends_the_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("bobos_sandbox.agent.STOP_GRACE_SECONDS", 0.2)
    handle = StubHandle([{"type": "approval_request", "id": 1, "tool": "t", "input": {}}, good_result()])
    out = await run(agent(handle))
    assert out.status.value == "ERROR" and "invalid approval_request" in str(out.content)


LINK = {"name": "helper", "call_id": "spawn-1", "at": "2026-11-16T20:56:20.000Z"}


def test_subagent_events_are_checked() -> None:
    call = protocol.check_report({"type": "tool_call", "tool_call_id": "c", "tool": "t", "input": {},
                                  "subagent": {**LINK, "extra": 1}})
    assert call["subagent"] == LINK
    assert "subagent" not in protocol.check_report({"type": "tool_call", "tool_call_id": "c", "tool": "t", "input": {}})
    assert protocol.check_report({"type": "message", "text": "hi", "subagent": LINK})["subagent"] == LINK
    summary = protocol.check_report({"type": "subagent", "subagent": {"name": "helper", "call_id": "spawn-1"},
                                     "subagent_id": "x", "stop_reason": "stop", "is_error": False,
                                     "duration_ms": 10, "num_turns": 2, "num_tool_calls": 1, "cost": 0.1})
    assert summary["num_turns"] == 2 and summary["subagent"] == {"name": "helper", "call_id": "spawn-1"}
    approval = protocol.check_report({"type": "approval_request", "id": "a", "tool": "t", "input": {},
                                      "subagent": {"name": None, "call_id": None}})
    assert approval["subagent"] == {"name": None, "call_id": None}
    for bad in ({"type": "message", "text": "hi"},
                {"type": "message", "text": "hi", "subagent": {"name": 5}},
                {"type": "subagent", "subagent": {"name": "h", "call_id": None}, "is_error": False},
                {"type": "tool_call", "tool_call_id": "c", "tool": "t", "input": {}, "subagent": "helper"}):
        with pytest.raises(protocol.ProtocolError):
            protocol.check_report(bad)
    # A subagent's long message is shortened like the agent's own text, and keeps its link.
    long = protocol.salvage_report({"type": "message", "text": "t" * (protocol.TEXT_LIMIT + 1), "subagent": LINK})
    assert long is not None and long["subagent"] == LINK and long["text"].endswith(protocol.CUT_MARK)


async def test_subagent_events_are_not_tool_calls_of_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("bobos_sandbox.agent.STOP_GRACE_SECONDS", 0.2)
    handle = StubHandle([
        {"type": "tool_call", "tool_call_id": "spawn-1", "tool": "spawn_subagent", "input": {"name": "helper"}},
        {"type": "tool_call", "tool_call_id": "c1", "tool": "execute_command", "input": {}, "subagent": LINK},
        {"type": "tool_result", "tool_call_id": "c1", "tool": "execute_command", "output": "ok", "is_error": False,
         "subagent": LINK},
        {"type": "tool_result", "tool_call_id": "spawn-1", "tool": "spawn_subagent", "output": "done", "is_error": False},
        {"type": "message", "text": "helper is done", "subagent": LINK},
        good_result(),
    ])
    events = []
    async for item in agent(handle).arun("hi", session_id="sesn_stub0002", stream=True, stream_events=True,
                                         yield_run_output=True):
        events.append(item)
    out = events[-1]
    assert out.status.value == "COMPLETED", out.content
    assert [t.tool_call_id for t in out.tools or []] == ["spawn-1"]
    custom = [e.metadata["event"] for e in events if getattr(e, "name", None) == "bob_subagent"]
    assert [(e["type"], e.get("tool_call_id")) for e in custom] == [
        ("tool_call", "c1"), ("tool_result", "c1"), ("message", None)]
    assert "helper is done" not in str(out.content)
