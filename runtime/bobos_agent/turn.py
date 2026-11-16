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

A subagent's work (bob-agent-sdk reports it, see its README) comes as the same `tool_call` and
`tool_result` with a `subagent` key, `{"name", "call_id", "at"}` (`call_id` is the
`spawn_subagent` tool call; `at` is when Bob recorded it, ISO 8601 UTC), and as:
- `{"type": "message", "text", "subagent"}`: a whole message of a subagent.
- `{"type": "subagent", "subagent": {"name", "call_id"}, "subagent_id", "stop_reason", "is_error",
  "duration_ms", "num_turns", "num_tool_calls", "cost"}`: how a subagent ended, at the end of the turn.

`session_data` is the session's own record and is updated in place:
`bob_session_id` and `bob_session_cwd` (Bob's conversation, for resume) and
`bobos` (the workspace: repository, branch, base commit, path) and `bobos_usage`
(the session's running totals for its limits) and `bob_session_lost` (a Bob
conversation that could not be resumed, see `Turn.bob`). The caller
must store it after the turn, also after a failed turn.

Limits (`max_turns`, `max_cost`) are for the whole session, see `Turn.remaining`. The Bob
OS server keeps the session's totals itself and sends what is left in the run metadata
(`bobos.budget`); then nothing in session data changes the budget, because the agent can
write to everything in the sandbox. Without a server (the adapter used on its own), the
turn counts the totals in session data (`bobos_usage`).
`turn.output["usage"]` carries Bob's usage on every way a turn ends, also when it is
cancelled or fails after Bob started (`Turn._query`).

`approve(tool, input, tool_call_id, subagent) -> bool` is awaited when Bob asks for
approval and the definition says `approval: ask`. Without it, such requests
are refused. `subagent` is None for the agent's own call, else `{"name", "call_id"}`
(either can be None when several subagents run at once).

`memory` is the session's memory stores with their files (CONTRACTS section 6):
`[{"store_id", "name", "access", "description", "instructions", "files": {path: content}}]`.
The turn places them in the workspace before Bob starts (`bobos_agent.memory`), and with
stores `turn.output["memory"]` is `{"changes", "conflicts", "refused", "skipped"}`.
"""

from __future__ import annotations

import asyncio
import dataclasses
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import bob_agent_sdk as sdk

from bobos_agent import fake
from bobos_agent.materialize import _write, command_hook, materialize
from bobos_agent.memory import EDIT_TOOLS, RULE as MEMORY_RULE, Memory
from bobos_agent.workspace import Workspace

PUSH_COMMAND = "/bobos:push"
SPAWN_TOOL = "spawn_subagent"
SESSION_KEY = "bob_session_id"
CWD_KEY = "bob_session_cwd"
WORKSPACE_KEY = "bobos"
# The session's running totals for its limits: {"num_turns": model requests, "cost": Bobcoins}.
USAGE_KEY = "bobos_usage"
# The Bob session id that a turn could not resume. The next turn starts a new Bob conversation.
LOST_KEY = "bob_session_lost"
# Every session data key a turn reads and updates. A caller that stores session data between
# turns (the native sandbox protocol) must keep all of them, or the session's limits reset.
SESSION_DATA_KEYS = (SESSION_KEY, CWD_KEY, WORKSPACE_KEY, USAGE_KEY, LOST_KEY)
# Bob marks its conversation `running` while a turn runs and holds a 30 s lease on it. When
# Bob is killed during a turn (out of memory, a killed container), the mark stays until the
# lease expires, and a new Bob process clears it only when it starts. A resume in that window
# fails with "Task <id> is currently running". The turn waits this long and starts Bob again.
BUSY_WAIT_SECONDS = 35.0
_STOP_REASONS = {"max_turn_requests": "max_turns"}
# Seconds to wait for Bob's final result after an interrupt, to read the turn's usage.
SETTLE_SECONDS = 20.0
# Built into the sandbox image (runtime/nodump/nodump.c): makes the Bob process non-dumpable,
# so the commands Bob runs (same uid) cannot ptrace it or read its /proc entries.
NODUMP_LIBRARY = "/usr/local/lib/bobos/nodump.so"

Approve = Callable[[str, Dict[str, Any], str, Optional[Dict[str, Any]]], Awaitable[bool]]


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


def subagent_link(ref: Optional[sdk.SubagentRef], at: bool = False) -> Optional[Dict[str, Any]]:
    """`{"name", "call_id"}` (and `at` with `at=True`) of a subagent, or None for the agent's own work."""
    if ref is None:
        return None
    link: Dict[str, Any] = {"name": ref.name, "call_id": ref.tool_use_id}
    if at:
        stamp = ref.at if ref.at is not None else time.time()
        link["at"] = datetime.fromtimestamp(stamp, timezone.utc).isoformat().replace("+00:00", "Z")
    return link


class ResumeError(sdk.BobSDKError):
    """Bob cannot continue the session's stored conversation."""


def resume_problem(error: Exception) -> Optional[str]:
    """`unknown` when Bob does not know the conversation, `busy` when Bob reports it as still
    running (see BUSY_WAIT_SECONDS), None for any other error."""
    if not isinstance(error, sdk.ACPError):
        return None
    if error.code == -32002:  # Resource not found: no such session in Bob's database.
        return "unknown"
    text = str(error)
    if "is currently running" in text or "is running in another window" in text:
        return "busy"
    return None


def _is_work(message: Any) -> bool:
    """Whether Bob has started on the prompt: text, a plan or a tool call. Bob sends session
    updates such as its command list before it reads the prompt; they do not count."""
    if isinstance(message, sdk.StreamEvent):
        return message.event.get("sessionUpdate") in ("agent_message_chunk", "agent_thought_chunk", "tool_call")
    return isinstance(message, (sdk.AssistantMessage, sdk.ToolResultMessage, sdk.PlanMessage, sdk.ResultMessage))


def _note(text: str) -> sdk.StreamEvent:
    """A line from Bob OS in the turn's answer, so that it is in the session's event log."""
    return sdk.StreamEvent(session_id="", event={
        "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text + "\n\n"}})


def _number(value: Any) -> Any:
    """A count from session data, 0 when it is not a number of 0 or more."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not value >= 0:
        return 0
    return value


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
        memory: Optional[List[Dict[str, Any]]] = None,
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
        self.memory = Memory(memory or [])
        self.output: Dict[str, Any] = empty_output()
        self.warnings: List[str] = []
        self._names: Dict[str, str] = {}  # Tool call id to Bob's tool name.
        self._spawns: List[str] = []  # The agent's spawn_subagent calls in this turn.
        self._summarized: set[str] = set()  # Spawns whose subagent result Bob reported.
        # Subagent messages that Bob reported while a failed turn stopped (`_settle`).
        self._late: List[Any] = []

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
        cwd = data.get(CWD_KEY) if earlier and data.get(CWD_KEY) else str(path)
        guard = self.memory.edit_guard(cwd)
        if guard is not None:
            # Built in, before the agent's own PreToolUse hooks.
            hooks.setdefault("PreToolUse", []).insert(
                0, sdk.HookMatcher(matcher="^(" + "|".join(EDIT_TOOLS) + ")$", hooks=[guard], timeout=None))
        options: Dict[str, Any] = {
            "cwd": cwd,
            "mode": layout.mode,
            "auto_approve": definition.approval == "auto",
            # What the session's limits leave for this turn.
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
        if os.path.exists(NODUMP_LIBRARY):
            options["env"] = {"LD_PRELOAD": NODUMP_LIBRARY}
        if earlier:
            options["resume"] = earlier
        if definition.approval == "ask" and self.approve is not None:
            approve = self.approve

            async def can_use_tool(tool: sdk.ToolUseBlock, context: sdk.ToolPermissionContext) -> sdk.PermissionResult:
                allowed = await approve(tool_name(tool), tool.input, tool.id, subagent_link(context.subagent))
                return sdk.PermissionResultAllow() if allowed else sdk.PermissionResultDeny()

            options["can_use_tool"] = can_use_tool
        return sdk.BobAgentOptions(**options)

    @property
    def server_budget(self) -> Optional[Dict[str, Any]]:
        """`bobos.budget` of the run metadata: what the Bob OS server says the session has left."""
        budget = self.request.get("budget")
        return budget if isinstance(budget, dict) else None

    def remaining(self) -> tuple[Optional[int], Optional[float]]:
        """What the session's `max_turns` (model requests) and `max_cost` leave for this turn.

        With the server's budget, that budget. Without it, the definition's limits less the
        session's totals in session data (`bobos_usage`)."""
        budget = self.server_budget
        if budget is not None:
            return budget.get("max_turns"), budget.get("max_cost")
        used = self.session_data.get(USAGE_KEY) or {}
        turns = None if self.definition.max_turns is None else max(
            0, self.definition.max_turns - _number(used.get("num_turns")))
        cost = None if self.definition.max_cost is None else max(
            0.0, self.definition.max_cost - _number(used.get("cost")))
        return turns, cost

    def exhausted(self) -> Optional[str]:
        """The stop reason when the session has used up a limit, else None."""
        turns, cost = self.remaining()
        if turns is not None and turns <= 0:
            return "max_turns"
        if cost is not None and cost <= 0:
            return "max_cost"
        return None

    def _record(self, message: Any) -> None:
        """The stop reason and the usage of Bob's result."""
        # A limit or a refusal ends the turn normally: raising would make the sandbox
        # discard the turn's work. The stop reason says why the turn ended.
        self.output["stop_reason"] = _STOP_REASONS.get(message.stop_reason, message.stop_reason)
        self.output["usage"] = {
            "cost": message.cost or 0.0,
            "total_cost": message.total_cost or 0.0,
            "num_turns": message.num_turns or 0,
            "duration_ms": message.duration_ms,
            "num_tool_calls": message.num_tool_calls,
        }
        if self.server_budget is None:
            # No server counts this session: keep its totals in session data.
            used = self.session_data.get(USAGE_KEY)
            used = used if isinstance(used, dict) else {}
            self.session_data[USAGE_KEY] = {
                "num_turns": _number(used.get("num_turns")) + (message.num_turns or 0),
                "cost": _number(used.get("cost")) + (message.cost or 0.0),
            }

    async def _query(self, *, prompt: str, options: sdk.BobAgentOptions) -> AsyncIterator[Any]:
        """`bob_agent_sdk.query()` (or the fake's), which also reads Bob's usage when the turn is
        cancelled or fails: it interrupts Bob and records Bob's final result before it closes."""
        client_type = fake.Client if fake.enabled() else sdk.BobSDKClient
        async with client_type(options) as client:
            await client.query(prompt)
            try:
                async for message in client.receive_response():
                    yield message
            except (Exception, asyncio.CancelledError):
                await self._settle(client)
                raise

    async def _settle(self, client: Any) -> None:
        async def drain() -> None:
            await client.interrupt()
            async for message in client.receive_response():
                if isinstance(message, sdk.ResultMessage):
                    self._record(message)
                    return
                if isinstance(message, sdk.SubagentResultMessage) or getattr(message, "subagent", None):
                    self._late.append(message)

        try:
            await asyncio.wait_for(drain(), SETTLE_SECONDS)
        except (Exception, asyncio.CancelledError) as error:  # Bob may be gone; the turn's own outcome stands.
            self.warnings.append(f"Bob's usage for this turn could not be read: {type(error).__name__}")

    async def events(self) -> AsyncIterator[Dict[str, Any]]:
        started = time.monotonic()
        output = self.output
        try:
            # In a thread: a long clone must not block the event loop (signals, interrupts).
            await asyncio.to_thread(self.workspace.prepare, self.request.get("repository"))
            # Every turn, also a push: it reports what an earlier turn left in the stores.
            self.memory.prepare(self.workspace)
            if self.is_push:
                message = await asyncio.to_thread(self.workspace.push)
                output["stop_reason"] = "end_turn"
                output["pushed"] = True
                yield {"type": "text", "text": message}
                return
            limit = self.exhausted()
            if limit is not None:
                # Bob does not start: the session has nothing left of this limit.
                output["stop_reason"] = limit
                yield {"type": "text", "text": f"This session reached its limit ({limit}). Bob was not started. "
                                               "Start a new session to continue."}
                return
            layout = materialize(self.definition, home=self.home, workspace=self.workspace)
            self.warnings += layout.warnings
            if self.memory.attachments:
                # After materialize, which clears $HOME/.bob.
                _write(self.home / ".bob" / "rules" / MEMORY_RULE, self.memory.rule())
            query = self._query
            try:
                async for message in self.bob(query, layout):
                    for event in self._events_of(message):
                        yield event
            except Exception:
                # The subagents' work that Bob could still report while the turn stopped.
                for message in self._late:
                    for event in self._events_of(message):
                        yield event
                raise
        finally:
            self._late.clear()
            missing = [c for c in self._spawns if c not in self._summarized]
            if missing:
                self.warnings.append(
                    f"Bob OS could not read the full work of {len(missing)} subagent(s) of this turn "
                    "from Bob; only what Bob reported while they ran is in the log")
            self.finish(started)

    def _events_of(self, message: Any) -> List[Dict[str, Any]]:
        """The turn events (see the module docstring) of one bob-agent-sdk message."""
        names = self._names
        if isinstance(message, sdk.StreamEvent):
            update = message.event
            content = update.get("content") or {}
            if update.get("sessionUpdate") == "agent_message_chunk" and content.get("text"):
                return [{"type": "text", "text": content["text"]}]
        elif isinstance(message, sdk.SystemMessage):
            if message.subtype == "init":
                self.session_data[SESSION_KEY] = message.data["session_id"]
                self.session_data[CWD_KEY] = message.data["cwd"]
        elif isinstance(message, sdk.PlanMessage):
            return [{"type": "plan", "entries": [{"content": e.content, "status": e.status} for e in message.entries]}]
        elif isinstance(message, sdk.AssistantMessage):
            link = subagent_link(message.subagent, at=True)
            events: List[Dict[str, Any]] = []
            for block in message.content:
                if isinstance(block, sdk.ToolUseBlock):
                    names[block.id] = tool_name(block)
                    if link is None and names[block.id] == SPAWN_TOOL:
                        self._spawns.append(block.id)
                    call = {"type": "tool_call", "tool_call_id": block.id, "tool": names[block.id], "input": block.input}
                    events.append({**call, "subagent": link} if link else call)
                elif link and isinstance(block, sdk.TextBlock) and block.text.strip():
                    # The agent's own text already arrived in chunks; a subagent's comes whole.
                    events.append({"type": "message", "text": block.text, "subagent": link})
            return events
        elif isinstance(message, sdk.ToolResultMessage):
            link = subagent_link(message.subagent, at=True)
            result = {
                "type": "tool_result",
                "tool_call_id": message.tool_use_id,
                "tool": names.get(message.tool_use_id, "tool"),
                "output": message.output or "",
                "is_error": message.is_error,
            }
            return [{**result, "subagent": link} if link else result]
        elif isinstance(message, sdk.SubagentResultMessage):
            self._summarized.add(message.tool_use_id)
            return [{
                "type": "subagent",
                "subagent": {"name": message.name, "call_id": message.tool_use_id},
                "subagent_id": message.subagent_id,
                "stop_reason": message.stop_reason,
                "is_error": message.is_error,
                "duration_ms": message.duration_ms,
                "num_turns": message.num_turns,
                "num_tool_calls": message.num_tool_calls,
                "cost": message.cost,
            }]
        elif isinstance(message, sdk.ResultMessage):
            self._record(message)
            if message.cost is not None:
                return [{"type": "usage", "cost": message.cost}]
        return []

    async def bob(self, query: Any, layout: Any) -> AsyncIterator[Any]:
        """Bob's messages for this turn, with the stored conversation resumed when Bob can.

        - Bob reports the conversation as still running (a killed earlier turn): wait for
          Bob's lease to expire and start Bob once more.
        - Bob cannot resume it (unknown, or still running after the wait): the turn fails
          with an error that says so, and the next turn starts a new conversation in the
          same workspace, with a note at the start of its answer. Bob's memory of the
          earlier turns is lost; the workspace is not.
        """
        options = self.options(layout)
        lost = self.session_data.get(LOST_KEY)
        if options.resume and options.resume == lost:
            options = dataclasses.replace(options, resume=None, cwd=str(self.workspace.path))
            note = (f"Bob OS: Bob could not resume this session's conversation ({lost}) in the previous turn, "
                    "so this turn starts a new Bob conversation in the same workspace. Bob does not remember "
                    "the earlier turns; the files and the session branch are unchanged.")
            self.warnings.append(note)
            yield _note(note)
        for attempt in (1, 2):
            produced = False
            try:
                async for message in query(prompt=self.text, options=options):
                    if _is_work(message):
                        produced = True
                    elif isinstance(message, sdk.SystemMessage) and message.subtype == "init" and lost \
                            and message.data.get("session_id") != lost:
                        # None, not removed: the native host merges only the keys it receives.
                        self.session_data[LOST_KEY] = None
                    yield message
                return
            except sdk.ACPError as error:
                problem = resume_problem(error) if options.resume and not produced else None
                if problem is None:
                    raise
                if problem == "busy" and attempt == 1:
                    self.warnings.append(
                        f"Bob reported this session's conversation as still running ({error}); "
                        f"Bob OS waited {BUSY_WAIT_SECONDS:.0f} s and started Bob again")
                    await asyncio.sleep(BUSY_WAIT_SECONDS)
                    continue
                self.session_data[LOST_KEY] = options.resume
                raise ResumeError(
                    f"Bob could not resume this session's conversation ({options.resume}): {error}. "
                    "Send the next message to continue in a new Bob conversation in the same workspace; "
                    "Bob will not remember the earlier turns.") from error

    def finish(self, started: float) -> None:
        """Commit Bob's changes and complete the run output. Runs after every turn, also a failed one."""
        output = self.output
        try:
            self.workspace.commit(f"Bob OS: run {self.run_id}" if self.run_id else "Bob OS: run")
            output["workspace"] = self.workspace.report()
        except Exception as error:  # Reporting must not hide the turn's own outcome.
            self.warnings.append(f"Could not record the workspace: {error}")
        if self.memory.attachments:
            try:
                output["memory"] = self.memory.report(self.workspace.path)
            except Exception as error:
                self.warnings.append(f"Could not read the memory stores: {error}")
                output["memory"] = {"changes": [], "conflicts": list(self.memory.conflicts), "refused": [],
                                    "skipped": [{"store_id": s.store_id, "reason": "the store folder could not be read"}
                                                for s in self.memory.stores]}
            self.warnings += self.memory.warnings
        if not output["usage"]["duration_ms"]:
            output["usage"]["duration_ms"] = int((time.monotonic() - started) * 1000)
        warnings = self.warnings + self.workspace.warnings
        if warnings:
            output["warnings"] = warnings


def default_home() -> Path:
    return Path(os.environ.get("HOME") or Path.home())
