"""A scripted stand-in for Bob Shell, for tests that must not spend credits.

Enabled by `BOBOS_FAKE_BOB=1` in the environment of the process that runs the
adapter (the sandbox). It yields the same bob-agent-sdk messages that
`bob_agent_sdk.query()` yields, so everything around Bob (files, workspace,
commits, patch, metadata, approvals, session continuity) runs unchanged.

One turn, always:
- a `SystemMessage("init")` with the fake Bob session id;
- a plan with two entries;
- text chunks that name the turn number `n` of this Bob session;
- one tool call `write_to_file` that writes `fake-<n>.txt` in the working directory, and its result;
- a `ResultMessage` with `stop_reason="end_turn"` and zero cost.

Words in the input change the turn:
- `APPROVAL`: first asks for approval of `execute_command` (`echo approved`) through
  the same callback real Bob uses. Allowed: writes `approved-<n>.txt`. Denied: says so.
- `SLOW`: sleeps about 30 seconds in 1-second steps, sending a chunk each step.
- `FAIL`: raises after the init message, so the run fails.

The fake keeps its sessions in `$HOME/.bobos/fake-bob.json`, which is in the
sandbox's checkpointed native root. Resuming a session that file does not hold
raises, as Bob does, so a lost checkpoint fails closed.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import bob_agent_sdk as sdk

ENV = "BOBOS_FAKE_BOB"
SLOW_SECONDS = 30


def enabled() -> bool:
    return os.environ.get(ENV) == "1"


def _state_path() -> Path:
    return Path(os.environ.get("HOME", "/tmp")) / ".bobos" / "fake-bob.json"


def _chunk(session_id: str, text: str) -> sdk.StreamEvent:
    return sdk.StreamEvent(
        session_id=session_id,
        event={"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}},
    )


async def query(*, prompt: str, options: sdk.BobAgentOptions) -> AsyncIterator[Any]:
    started = time.monotonic()
    path = _state_path()
    state: dict[str, Any] = json.loads(path.read_text()) if path.exists() else {"sessions": {}}
    cwd = Path(options.cwd or os.getcwd())
    if options.resume:
        if options.resume not in state["sessions"]:
            raise sdk.BobSDKError(f"Fake Bob has no session {options.resume}; its state was not restored")
        session_id = options.resume
    else:
        session_id = "fake-" + uuid.uuid4().hex[:16]
        state["sessions"][session_id] = {"turns": 0, "cwd": str(cwd)}
    record = state["sessions"][session_id]
    record["turns"] += 1
    n = record["turns"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state))

    yield sdk.SystemMessage(subtype="init", data={"session_id": session_id, "cwd": str(cwd), "fake": True})
    if "FAIL" in prompt:
        raise sdk.BobSDKError("Fake Bob failed on purpose (FAIL in the input)")
    yield sdk.PlanMessage(
        entries=[
            sdk.PlanEntry(content=f"Write fake-{n}.txt", status="in_progress"),
            sdk.PlanEntry(content="Report the result", status="pending"),
        ]
    )
    text: list[str] = []

    def say(part: str) -> sdk.StreamEvent:
        text.append(part)
        return _chunk(session_id, part)

    yield say(f"Fake Bob turn {n} in mode {options.mode or 'agent'}. ")
    tool_calls = 0

    if "APPROVAL" in prompt:
        tool = sdk.ToolUseBlock(
            id=f"fake-approval-{n}", title="echo approved", kind="execute",
            input={"command": "echo approved"}, name="execute_command",
        )
        if options.auto_approve:
            allowed = True
        elif options.can_use_tool is not None:
            decision = await options.can_use_tool(tool, sdk.ToolPermissionContext(session_id=session_id, options=[]))
            allowed = isinstance(decision, sdk.PermissionResultAllow)
        else:
            allowed = False
        if allowed:
            yield sdk.AssistantMessage(content=[tool])
            (cwd / f"approved-{n}.txt").write_text("approved\n")
            tool_calls += 1
            yield sdk.ToolResultMessage(tool_use_id=tool.id, status="completed", output="approved", content=[])
            yield say("The command was approved. ")
        else:
            yield say("The command was denied. ")

    if "SLOW" in prompt:
        for step in range(1, SLOW_SECONDS + 1):
            await asyncio.sleep(1)
            yield say(f"[slow {step}/{SLOW_SECONDS}] ")

    write = sdk.ToolUseBlock(
        id=f"fake-write-{n}", title=f"fake-{n}.txt", kind="edit",
        input={"path": f"fake-{n}.txt", "content": f"fake turn {n}\n"}, name="write_to_file",
    )
    yield sdk.AssistantMessage(content=[write])
    (cwd / f"fake-{n}.txt").write_text(f"fake turn {n}\n")
    tool_calls += 1
    yield sdk.ToolResultMessage(tool_use_id=write.id, status="completed", output=f"Wrote fake-{n}.txt", content=[])
    yield sdk.PlanMessage(
        entries=[
            sdk.PlanEntry(content=f"Write fake-{n}.txt", status="completed"),
            sdk.PlanEntry(content="Report the result", status="completed"),
        ]
    )
    yield say(f"Wrote fake-{n}.txt. Done.")
    yield sdk.ResultMessage(
        session_id=session_id,
        stop_reason="end_turn",
        duration_ms=int((time.monotonic() - started) * 1000),
        num_tool_calls=tool_calls,
        result="".join(text),
        num_turns=1,
        cost=0.0,
        total_cost=0.0,
    )
