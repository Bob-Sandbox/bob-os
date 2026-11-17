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
- `CRASH`: as when Bob is killed during a turn: raises `ProcessError` after the init
  message and leaves the conversation `running` for `$BOBOS_FAKE_LEASE` seconds (default
  30). A resume in that time fails as real Bob's does: `ACPError` -32603, "Task <id> is
  currently running".
- `SUBAGENT`: starts the subagent `helper` (a `spawn_subagent` tool call) as bob-agent-sdk
  reports real Bob's subagents: while it runs, its `execute_command` call and successful result
  (`subagent` set); after the spawn's result, at the end of the turn and before the
  `ResultMessage`, its text, a failed `read_file` call and result, and a `SubagentResultMessage`
  (1 model request). With `APPROVAL` too, the subagent's call first asks for approval, with
  `ToolPermissionContext.subagent` set; denied, the call fails.
- `MANY`: the turn needs 3 model requests instead of 1. Each request costs
  `$BOBOS_FAKE_COST` Bobcoins (default 0). `max_turns` and `max_cost` stop the turn
  as bob-agent-sdk does, with `stop_reason` `max_turns` or `max_cost`.
- A line `MEMORY-WRITE <store> <path> <text>` writes `<text>` exactly (no newline added) to
  `<cwd>/.bobos/memory/<store><path>`, creating its folders, as a `write_to_file` tool call
  and its result. `<path>` starts with `/`; `<text>` is the rest of the line.
- A line `MEMORY-DELETE <store> <path>` deletes that file, as an `execute_command` tool call
  (`rm -f ...`) and its result.
  These lines run before `FAIL` and `CRASH` act and before `APPROVAL` and `SLOW`, so a turn
  that fails or is stopped still made them. They count as tool calls. (`FAIL` and the other
  words act anywhere in the input, also inside a memory line's text.)
- With hooks on (always, from the runtime), the SDK's hook bridge is installed where
  `hook_scope` says (the runtime uses Bob's global settings) and removed at the end, as
  with real Bob.

The fake keeps its sessions in `$HOME/.bobos/fake-bob.json`, which is in the
sandbox's checkpointed native root. Resuming a session that file does not hold
raises `ACPError` -32002 (Resource not found), as Bob does.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import bob_agent_sdk as sdk

ENV = "BOBOS_FAKE_BOB"
# Bobcoins that each fake model request costs (default 0), to test max_cost without credits.
COST_ENV = "BOBOS_FAKE_COST"
# Seconds a conversation stays `running` after a `CRASH` turn (default 30, Bob's lease).
LEASE_ENV = "BOBOS_FAKE_LEASE"
MANY_REQUESTS = 3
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


def _memory_lines(prompt: str) -> list[tuple[str, str, str, str]]:
    """The `MEMORY-WRITE` and `MEMORY-DELETE` lines of the input: (kind, store, path, text)."""
    found = []
    for line in prompt.splitlines():
        words = line.strip().split(" ", 3)
        if words[0] == "MEMORY-WRITE" and len(words) >= 3:
            found.append((words[0], words[1], words[2], words[3] if len(words) == 4 else ""))
        elif words[0] == "MEMORY-DELETE" and len(words) >= 3:
            found.append((words[0], words[1], words[2], ""))
    return found


async def query(*, prompt: str, options: sdk.BobAgentOptions) -> AsyncIterator[Any]:
    started = time.monotonic()
    path = _state_path()
    state: dict[str, Any] = json.loads(path.read_text()) if path.exists() else {"sessions": {}}
    cwd = Path(options.cwd or os.getcwd())
    if options.resume:
        if options.resume not in state["sessions"]:
            # As real Bob answers `session/resume` for a session its database does not hold.
            raise sdk.ACPError(-32002, f"Resource not found: {options.resume}", {"uri": options.resume})
        session_id = options.resume
    else:
        session_id = "fake-" + uuid.uuid4().hex[:16]
        state["sessions"][session_id] = {"turns": 0, "cwd": str(cwd)}
    record = state["sessions"][session_id]
    # As real Bob: a conversation stays `running` after a killed turn until its lease expires.
    busy = record.get("running_until", 0) > time.time()
    if not busy:
        record.pop("running_until", None)
        record["turns"] += 1
        if "CRASH" in prompt:
            record["running_until"] = time.time() + float(os.environ.get(LEASE_ENV) or 30)
    n = record["turns"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state))

    # As the real client does: with hooks on, the SDK installs its hook bridge in the
    # settings file that `hook_scope` names and removes it when the session closes. The
    # workspace's own files object cleans up after dead sessions, also old in-workspace state.
    from bob_agent_sdk._workspace import GLOBAL_SETTINGS, WorkspaceFiles

    workspace = WorkspaceFiles(str(cwd))
    bridge = None
    if options.hooks is not None and options.hook_scope == "global":
        bridge = WorkspaceFiles(str(Path.home()))
        bridge.add_hook_bridge(GLOBAL_SETTINGS)
        bridge.install()
    elif options.hooks is not None:
        workspace.add_hook_bridge()
    workspace.install()
    try:
        async for message in _turn(prompt, options, session_id, cwd, n, started, busy):
            yield message
    finally:
        workspace.cleanup()
        if bridge is not None:
            bridge.cleanup()


class Client:
    """The fake's `bob_agent_sdk.BobSDKClient`: the calls the runtime makes.

    After `interrupt()`, `receive_response()` gives a `ResultMessage` with stop reason
    `cancelled` and the cost of one model request, as Bob reports the usage of a turn it stopped.
    """

    def __init__(self, options: sdk.BobAgentOptions) -> None:
        self.options = options
        self._messages: Any = None
        self._interrupted = False

    async def __aenter__(self) -> "Client":
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        if self._messages is not None:
            await self._messages.aclose()

    async def query(self, prompt: str) -> None:
        self._messages = query(prompt=prompt, options=self.options)

    async def interrupt(self) -> None:
        self._interrupted = True
        if self._messages is not None:
            await self._messages.aclose()

    async def receive_response(self) -> AsyncIterator[Any]:
        if self._interrupted:
            price = float(os.environ.get(COST_ENV) or 0)
            yield sdk.ResultMessage(session_id="fake", stop_reason="cancelled", duration_ms=0, num_tool_calls=0,
                                    result="", num_turns=1, cost=price, total_cost=price)
            return
        async for message in self._messages:
            yield message


async def _turn(
    prompt: str, options: sdk.BobAgentOptions, session_id: str, cwd: Path, n: int, started: float, busy: bool
) -> AsyncIterator[Any]:
    yield sdk.SystemMessage(subtype="init", data={"session_id": session_id, "cwd": str(cwd), "fake": True})
    # Real Bob sends its command list as soon as the session exists, before it reads the prompt.
    yield sdk.StreamEvent(session_id=session_id, event={"sessionUpdate": "available_commands_update",
                                                       "availableCommands": []})
    if busy:
        # Real Bob's answer to `session/prompt` in that state.
        raise sdk.ACPError(-32603, "Internal error", {"details": f"Task {session_id} is currently running"})
    tool_calls = 0
    for number, (kind, store, path, content) in enumerate(_memory_lines(prompt), 1):
        relative = f".bobos/memory/{store}{path}"
        target = cwd / relative
        if kind == "MEMORY-WRITE":
            tool = sdk.ToolUseBlock(id=f"fake-memory-{n}-{number}", title=relative, kind="edit",
                                    input={"path": relative, "content": content}, name="write_to_file")
            yield sdk.AssistantMessage(content=[tool])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
            output = f"Wrote {relative}"
        else:
            tool = sdk.ToolUseBlock(id=f"fake-memory-{n}-{number}", title=f"rm -f {relative}", kind="execute",
                                    input={"command": f"rm -f {relative}"}, name="execute_command")
            yield sdk.AssistantMessage(content=[tool])
            target.unlink(missing_ok=True)
            output = f"Deleted {relative}"
        tool_calls += 1
        yield sdk.ToolResultMessage(tool_use_id=tool.id, status="completed", output=output, content=[])
    if "FAIL" in prompt:
        raise sdk.BobSDKError("Fake Bob failed on purpose (FAIL in the input)")
    if "CRASH" in prompt:
        raise sdk.ProcessError(-9, "Fake Bob was killed (CRASH in the input)")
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

    # Model requests and cost, limited as bob-agent-sdk limits a real turn: it stops after the
    # request that reaches max_turns, or that brings the cost to max_cost.
    wanted = MANY_REQUESTS if "MANY" in prompt else 1
    price = float(os.environ.get(COST_ENV) or 0)
    allowed, stop = wanted, "end_turn"
    if options.max_turns is not None and options.max_turns < allowed:
        allowed, stop = options.max_turns, "max_turns"
    if options.max_cost is not None and price > 0 and math.ceil(options.max_cost / price) < allowed:
        allowed, stop = max(1, math.ceil(options.max_cost / price)), "max_cost"
    cost = allowed * price
    if stop != "end_turn":
        yield say(f"Stopped after {allowed} model requests ({stop}). ")
        yield sdk.ResultMessage(
            session_id=session_id, stop_reason=stop, duration_ms=int((time.monotonic() - started) * 1000),
            num_tool_calls=0, result="".join(text), num_turns=allowed, cost=cost, total_cost=cost, is_error=True,
        )
        return

    if "APPROVAL" in prompt:
        tool = sdk.ToolUseBlock(
            id=f"fake-approval-{n}", title="echo approved", kind="execute",
            input={"command": "echo approved"}, name="execute_command",
        )
        if options.auto_approve:
            approved = True
        elif options.can_use_tool is not None:
            decision = await options.can_use_tool(tool, sdk.ToolPermissionContext(session_id=session_id, options=[]))
            approved = isinstance(decision, sdk.PermissionResultAllow)
        else:
            approved = False
        # Not `allowed`: that is the number of model requests, reported as num_turns below.
        if approved:
            yield sdk.AssistantMessage(content=[tool])
            (cwd / f"approved-{n}.txt").write_text("approved\n")
            tool_calls += 1
            yield sdk.ToolResultMessage(tool_use_id=tool.id, status="completed", output="approved", content=[])
            yield say("The command was approved. ")
        else:
            yield say("The command was denied. ")

    late: list[Any] = []
    if "SUBAGENT" in prompt:
        async for message in _subagent(prompt, options, session_id, n, late):
            yield message
        tool_calls += 1
        allowed += 1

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
    for message in late:
        yield message
    yield sdk.ResultMessage(
        session_id=session_id,
        stop_reason="end_turn",
        duration_ms=int((time.monotonic() - started) * 1000),
        num_tool_calls=tool_calls,
        result="".join(text),
        num_turns=allowed,
        cost=cost,
        total_cost=cost,
    )


async def _subagent(
    prompt: str, options: sdk.BobAgentOptions, session_id: str, n: int, late: list[Any]
) -> AsyncIterator[Any]:
    """The `SUBAGENT` word: what bob-agent-sdk reports for one subagent of real Bob."""
    spawn = sdk.ToolUseBlock(
        id=f"fake-spawn-{n}", title="Running subagent: check the files", kind="other",
        input={"name": "helper", "description": "check the files"}, name="spawn_subagent",
    )
    yield sdk.AssistantMessage(content=[spawn])
    ref = sdk.SubagentRef(tool_use_id=spawn.id, name="helper")
    run = sdk.ToolUseBlock(id=f"fake-sub-run-{n}", title="execute_command", kind=None,
                           input={"command": "ls"}, name="execute_command")
    approved = True
    if "APPROVAL" in prompt:
        if options.auto_approve:
            approved = True
        elif options.can_use_tool is not None:
            context = sdk.ToolPermissionContext(session_id=session_id, options=[], subagent=ref)
            yield sdk.AssistantMessage(content=[run], subagent=ref)
            decision = await options.can_use_tool(run, context)
            approved = isinstance(decision, sdk.PermissionResultAllow)
        else:
            approved = False
    else:
        yield sdk.AssistantMessage(content=[run], subagent=ref)
    if approved:
        yield sdk.ToolResultMessage(tool_use_id=run.id, status="completed", output="fake-1.txt", content=[], subagent=ref)
    yield sdk.ToolResultMessage(tool_use_id=spawn.id, status="completed",
                                output="<task_result>helper checked the files</task_result>", content=[])
    at = time.time() - 1
    bad = sdk.ToolUseBlock(id=f"fake-sub-read-{n}", title="read_file", kind=None,
                           input={"path": "missing.txt"}, name="read_file")
    late += [
        sdk.AssistantMessage(content=[sdk.TextBlock("I will list the files.")], subagent=sdk.SubagentRef(spawn.id, "helper", at - 2)),
        sdk.AssistantMessage(content=[sdk.TextBlock("Now I read a file."), bad], subagent=sdk.SubagentRef(spawn.id, "helper", at - 1)),
        sdk.ToolResultMessage(tool_use_id=bad.id, status="failed", output="Error: missing.txt does not exist",
                              content=[], subagent=sdk.SubagentRef(spawn.id, "helper", at)),
        sdk.AssistantMessage(content=[sdk.TextBlock("helper checked the files")], subagent=sdk.SubagentRef(spawn.id, "helper", at)),
        sdk.SubagentResultMessage(tool_use_id=spawn.id, name="helper", subagent_id=f"fake-subagent-{n}",
                                  stop_reason="stop", is_error=False, duration_ms=1500, num_turns=1,
                                  num_tool_calls=2, cost=0.0),
    ]
