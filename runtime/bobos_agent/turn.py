"""One Bob OS turn, without Agno: workspace, files, Bob (or the fake), commit and run output.

The Agno adapter (`agent.py`) and the native sandbox runner (`bobos_sandbox`)
both drive this class. It needs no Agno import.

    turn = Turn(Definition.from_dict(definition), text, session_id=..., run_id=...,
                session_data=data, request=metadata.get("bobos") or {},
                cwd=Path("/workspace"), home=Path(os.environ["HOME"]), approve=ask)
    async for event in turn.events():
        ...                  # plain JSON dicts, see below
    turn.output              # the per-run output of CONTRACTS section 2

Events (each a dict with `type`):
- `{"type": "text", "text"}`: a chunk of Bob's answer.
- `{"type": "plan", "entries": [{"content", "status"}]}`: Bob's whole current plan.
- `{"type": "tool_call", "tool_call_id", "tool", "input"}`
- `{"type": "tool_result", "tool_call_id", "tool", "output", "is_error"}`
- `{"type": "usage", "cost"}`: the cost of the turn, once, at the end.

`session_data` is the session's own record and is updated in place:
`bob_session_id` and `bob_session_cwd` (Bob's conversation, for resume) and
`bobos` (the workspace: repository, branch, base commit, path) and `bobos_usage`
(the session's running totals for its limits). The caller
must store it after the turn, also after a failed turn.

`approve(tool, input, tool_call_id) -> bool` is awaited when Bob asks for
approval and the definition says `approval: ask`. Without it, such requests
are refused.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Dict, List, Optional

import bob_agent_sdk as sdk

from bobos_agent import fake
from bobos_agent.materialize import command_hook, materialize
from bobos_agent.workspace import Workspace

PUSH_COMMAND = "/bobos:push"
SESSION_KEY = "bob_session_id"
CWD_KEY = "bob_session_cwd"
WORKSPACE_KEY = "bobos"
# The session's running totals for its limits: {"num_turns": model requests, "cost": Bobcoins}.
USAGE_KEY = "bobos_usage"
# Every session data key a turn reads and updates. A caller that stores session data between
# turns (the native sandbox protocol) must keep all of them, or the session's limits reset.
SESSION_DATA_KEYS = (SESSION_KEY, CWD_KEY, WORKSPACE_KEY, USAGE_KEY)
_STOP_REASONS = {"max_turn_requests": "max_turns"}

Approve = Callable[[str, Dict[str, Any], str], Awaitable[bool]]


@dataclass
class Definition:
    """The compiled agent definition of CONTRACTS section 2."""

    name: Optional[str] = None
    description: Optional[str] = None
    instructions: str = ""
    groups: Optional[List[str]] = None
    mode: Optional[str] = None
    skills: List[str] = field(default_factory=list)
    subagents: List[str] = field(default_factory=list)
    mcp_servers: Dict[str, Any] = field(default_factory=dict)
    hooks: Dict[str, Any] = field(default_factory=dict)
    approval: str = "ask"
    max_turns: Optional[int] = None
    max_cost: Optional[float] = None
    secrets: List[str] = field(default_factory=list)
    files: Dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Definition":
        names = {f.name for f in fields(cls)}
        unknown = sorted(set(data) - names)
        if unknown:
            raise ValueError(f"Unknown agent definition keys: {', '.join(unknown)}")
        return cls(**{k: v for k, v in data.items() if v is not None})

    def to_dict(self) -> Dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}


DEFINITION_KEYS = tuple(f.name for f in fields(Definition))


def tool_name(tool: sdk.ToolUseBlock) -> str:
    """Bob's tool name (`execute_command`) when hooks give it, else the kind or the title."""
    if tool.name:
        return tool.name
    if tool.kind and tool.kind != "other":
        return tool.kind
    return tool.title or "tool"


def empty_output() -> Dict[str, Any]:
    return {
        "stop_reason": None,
        "usage": {"cost": 0.0, "total_cost": 0.0, "num_turns": 0, "duration_ms": 0, "num_tool_calls": 0},
        "workspace": {},
    }


class Turn:
    def __init__(
        self,
        definition: Definition,
        text: str,
        *,
        session_id: str,
        run_id: str = "",
        session_data: Dict[str, Any],
        request: Optional[Dict[str, Any]] = None,
        cwd: Path,
        home: Path,
        approve: Optional[Approve] = None,
        check_resume: Optional[Callable[[Optional[str]], None]] = None,
    ) -> None:
        if not isinstance(request or {}, dict):
            raise ValueError("Run metadata 'bobos' must be an object")
        self.definition = definition
        self.text = text
        self.session_id = session_id
        self.run_id = run_id
        self.session_data = session_data
        self.request = request or {}
        self.home = home
        self.approve = approve
        self.check_resume = check_resume
        self.workspace = Workspace(Path(cwd), session_id, session_data.setdefault(WORKSPACE_KEY, {}))
        self.output: Dict[str, Any] = empty_output()
        self.warnings: List[str] = []

    @property
    def is_push(self) -> bool:
        return self.text.lstrip().startswith(PUSH_COMMAND)

    def options(self, layout: Any) -> sdk.BobAgentOptions:
        """The bob-agent-sdk options for this turn."""
        definition, data, path = self.definition, self.session_data, self.workspace.path
        earlier = data.get(SESSION_KEY)
        if self.check_resume is not None:
            # Fails closed when the session has run before but Bob's conversation id is gone.
            self.check_resume(earlier)
        hooks: Dict[Any, List[sdk.HookMatcher]] = {
            # timeout=None: command_hook owns the timeout and its outcome; the SDK's own 60 s
            # timeout would cancel it first and fail the whole turn.
            event: [sdk.HookMatcher(matcher=m, hooks=[command_hook(c, path, t)], timeout=None) for m, c, t in entries]
            for event, entries in layout.hooks.items()
        }
        options: Dict[str, Any] = {
            "cwd": data.get(CWD_KEY) if earlier and data.get(CWD_KEY) else str(path),
            "mode": layout.mode,
            "auto_approve": definition.approval == "auto",
            # The session's limits: each turn gets only what earlier turns left.
            "max_turns": self.remaining()[0],
            "max_cost": self.remaining()[1],
            "mcp_servers": layout.mcp_servers,
            # Always on: hooks also give Bob's tool names (execute_command) to events and approvals.
            "hooks": hooks,
            # In Bob's global settings (HOME is the session's own), so the SDK writes nothing
            # to the repository.
            "hook_scope": "global",
            "trust": True,
            "accept_license": True,
            "include_partial_messages": True,
        }
        if earlier:
            options["resume"] = earlier
        if definition.approval == "ask" and self.approve is not None:
            approve = self.approve

            async def can_use_tool(tool: sdk.ToolUseBlock, context: sdk.ToolPermissionContext) -> sdk.PermissionResult:
                allowed = await approve(tool_name(tool), tool.input, tool.id)
                return sdk.PermissionResultAllow() if allowed else sdk.PermissionResultDeny()

            options["can_use_tool"] = can_use_tool
        return sdk.BobAgentOptions(**options)

    @property
    def session_usage(self) -> Dict[str, Any]:
        usage = self.session_data.setdefault(USAGE_KEY, {})
        usage.setdefault("num_turns", 0)
        usage.setdefault("cost", 0.0)
        return usage

    def remaining(self) -> tuple[Optional[int], Optional[float]]:
        """What the session's `max_turns` (model requests) and `max_cost` leave for this turn."""
        used = self.session_usage
        turns = None if self.definition.max_turns is None else max(0, self.definition.max_turns - used["num_turns"])
        cost = None if self.definition.max_cost is None else max(0.0, self.definition.max_cost - used["cost"])
        return turns, cost

    def exhausted(self) -> Optional[str]:
        """The stop reason when the session has used up a limit, else None."""
        turns, cost = self.remaining()
        if turns is not None and turns <= 0:
            return "max_turns"
        if cost is not None and cost <= 0:
            return "max_cost"
        return None

    async def events(self) -> AsyncIterator[Dict[str, Any]]:
        started = time.monotonic()
        output = self.output
        try:
            # In a thread: a long clone must not block the event loop (signals, interrupts).
            await asyncio.to_thread(self.workspace.prepare, self.request.get("repository"))
            if self.is_push:
                message = await asyncio.to_thread(self.workspace.push)
                output["stop_reason"] = "end_turn"
                output["pushed"] = True
                yield {"type": "text", "text": message}
                return
            limit = self.exhausted()
            if limit is not None:
                # Bob does not start: the session has nothing left of this limit.
                used = self.session_usage
                output["stop_reason"] = limit
                yield {"type": "text", "text": (
                    f"This session reached its limit of {self.definition.max_turns} model requests (max_turns)."
                    if limit == "max_turns" else
                    f"This session reached its cost limit of {self.definition.max_cost} Bobcoins (max_cost); "
                    f"it has spent {used['cost']:.4f}."
                ) + " Bob was not started. Start a new session to continue."}
                return
            layout = materialize(self.definition, home=self.home, workspace=self.workspace)
            self.warnings += layout.warnings
            query = fake.query if fake.enabled() else sdk.query
            names: Dict[str, str] = {}
            async for message in query(prompt=self.text, options=self.options(layout)):
                if isinstance(message, sdk.StreamEvent):
                    update = message.event
                    content = update.get("content") or {}
                    if update.get("sessionUpdate") == "agent_message_chunk" and content.get("text"):
                        yield {"type": "text", "text": content["text"]}
                elif isinstance(message, sdk.SystemMessage):
                    if message.subtype == "init":
                        self.session_data[SESSION_KEY] = message.data["session_id"]
                        self.session_data[CWD_KEY] = message.data["cwd"]
                elif isinstance(message, sdk.PlanMessage):
                    yield {"type": "plan", "entries": [{"content": e.content, "status": e.status} for e in message.entries]}
                elif isinstance(message, sdk.AssistantMessage):
                    # Text already arrived in chunks; only tool calls are new.
                    for block in message.content:
                        if isinstance(block, sdk.ToolUseBlock):
                            names[block.id] = tool_name(block)
                            yield {"type": "tool_call", "tool_call_id": block.id, "tool": names[block.id], "input": block.input}
                elif isinstance(message, sdk.ToolResultMessage):
                    yield {
                        "type": "tool_result",
                        "tool_call_id": message.tool_use_id,
                        "tool": names.get(message.tool_use_id, "tool"),
                        "output": message.output or "",
                        "is_error": message.is_error,
                    }
                elif isinstance(message, sdk.ResultMessage):
                    # A limit or a refusal ends the turn normally: raising would make the sandbox
                    # discard the turn's work. The stop reason says why the turn ended.
                    output["stop_reason"] = _STOP_REASONS.get(message.stop_reason, message.stop_reason)
                    used = self.session_usage
                    used["num_turns"] += message.num_turns or 0
                    used["cost"] += message.cost or 0.0
                    output["usage"] = {
                        "cost": message.cost or 0.0,
                        "total_cost": message.total_cost or 0.0,
                        "num_turns": message.num_turns or 0,
                        "duration_ms": message.duration_ms,
                        "num_tool_calls": message.num_tool_calls,
                    }
                    if message.cost is not None:
                        yield {"type": "usage", "cost": message.cost}
        finally:
            self.finish(started)

    def finish(self, started: float) -> None:
        """Commit Bob's changes and complete the run output. Runs after every turn, also a failed one."""
        output = self.output
        try:
            self.workspace.commit(f"Bob OS: run {self.run_id}" if self.run_id else "Bob OS: run")
            output["workspace"] = self.workspace.report()
        except Exception as error:  # Reporting must not hide the turn's own outcome.
            self.warnings.append(f"Could not record the workspace: {error}")
        if not output["usage"]["duration_ms"]:
            output["usage"]["duration_ms"] = int((time.monotonic() - started) * 1000)
        warnings = self.warnings + self.workspace.warnings
        if warnings:
            output["warnings"] = warnings


def default_home() -> Path:
    return Path(os.environ.get("HOME") or Path.home())
