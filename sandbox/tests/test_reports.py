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
