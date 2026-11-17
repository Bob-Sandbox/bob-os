"""`BobAgent`: IBM Bob Shell as an Agno external agent that runs in a per-session sandbox.

Its settings are the compiled agent definition of `docs/CONTRACTS.md` section 2,
one field per key, all plain JSON. The host (the Bob OS server) stores them as
an Agno component config and sends them to the sandbox, where Agno's sandbox
runtime rebuilds the adapter with `cwd="/workspace"` and runs one turn.

The turn itself is `bobos_agent.turn.Turn`; this class only connects it to Agno:
session data, run events, human-in-the-loop approvals and run metadata.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Dict, List, Optional

from agno.agents.base import BaseExternalAgent, ExternalRunMetricsEvent, ExternalRunResult
from agno.metrics import RunMetrics
from agno.models.response import ToolExecution
from agno.run.agent import (
    CustomEvent,
    RunContentEvent,
    RunOutputEvent,
    ToolCallCompletedEvent,
    ToolCallStartedEvent,
)

from bobos_agent.turn import CWD_KEY, DEFINITION_KEYS, SESSION_KEY, Definition, Turn, default_home

__all__ = ["BobAgent", "BobPlanEvent", "BobSubagentEvent", "METADATA_KEY", "run_result", "subagent_event"]

METADATA_KEY = "bobos"


@dataclass
class BobPlanEvent(CustomEvent):
    """Bob's current plan. Each event replaces the previous plan.

    `name` is `bob_plan` and `entries` is `[{"content", "status"}]`. The same data is in
    `metadata`, because Agno keeps only `metadata` when it stores a custom event it
    rebuilt from JSON (on the host, after the sandbox).
    """

    name: str = "bob_plan"
    entries: Optional[List[Dict[str, Any]]] = None
    metadata: Optional[Dict[str, Any]] = None


@dataclass
class BobSubagentEvent(CustomEvent):
    """The work of one of Bob's subagents: `metadata` is `{"name": "bob_subagent", "event": {...}}`,
    where `event` is the turn event (`bobos_agent.turn`): `tool_call` or `tool_result` with a
    `subagent` key, `message` or `subagent`. It is not an Agno tool call of the run."""

    name: str = "bob_subagent"
    metadata: Optional[Dict[str, Any]] = None


def subagent_event(event: Dict[str, Any], identity: Dict[str, Any]) -> Optional[BobSubagentEvent]:
    """A `BobSubagentEvent` for a turn event about a subagent, else None."""
    if event.get("type") in ("message", "subagent") or event.get("subagent"):
        return BobSubagentEvent(metadata={"name": "bob_subagent", "event": event}, **identity)
    return None


def run_result(run: Any) -> Optional[Dict[str, Any]]:
    """The per-run output (`stop_reason`, `usage`, `workspace`) of a finished run.

    In a sandbox, Agno keeps the caller's metadata at the top of `run.metadata` and puts
    the runtime's under `metadata.sandbox.native_metadata`, so the output is
    `run.metadata["sandbox"]["native_metadata"]["bobos"]`. Without a sandbox it is
    `run.metadata["bobos"]`. Takes a `RunOutput` or its dict.
    """
    metadata = run.get("metadata") if isinstance(run, dict) else getattr(run, "metadata", None)
    metadata = metadata or {}
    sandbox = metadata.get("sandbox")
    if isinstance(sandbox, dict) and isinstance(sandbox.get("native_metadata"), dict):
        value = sandbox["native_metadata"].get(METADATA_KEY)
        return value if isinstance(value, dict) else None
    value = metadata.get(METADATA_KEY)
    return value if isinstance(value, dict) and "stop_reason" in value else None


@dataclass
class BobAgent(BaseExternalAgent):
    """Bob Shell as an Agno external agent, configured by a compiled Bob OS agent definition.

    Args (besides Agno's `id`, `name`, `description`, `db`, `sandbox`):
        instructions: The role of the agent's own Bob mode. Empty with `mode` set.
        groups: Tool groups of the own mode. None means all of Bob's groups.
        mode: Start in this mode (built-in or a slug from `modes.yaml`) instead of the own mode.
        skills: Skill names; each needs `skills/<name>/SKILL.md` in `files`.
        subagents: Subagent names; each needs `agents/<name>.md` in `files`.
        mcp_servers: Bob `mcp.json` entries; `${NAME}` is replaced from the sandbox environment.
        hooks: `{event: [{"matcher", "command"}]}`; `./` commands are relative to the agent folder.
        approval: `ask` (a person decides through Agno's human-in-the-loop) or `auto` (Bob decides).
        max_turns: Stop a turn after this number of model requests.
        max_cost: Stop when the Bob session has spent this many Bobcoins.
        secrets: Vault secret names the sandbox needs. Recorded only; the server supplies them.
        files: The agent folder as text, keyed by relative path.
        cwd: Working directory. The sandbox sets it; not allowed with `sandbox=`.
    """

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
    cwd: Optional[str] = None

    _sdk_name: ClassVar[str] = "bob-agent-sdk"
    _sandbox_runtime: ClassVar[Optional[str]] = "bob"
    _storable: ClassVar[bool] = True
    # Must equal agno.sandbox.protocol.NATIVE_SESSION_KEYS["bob"].
    _SESSION_KEY: ClassVar[str] = SESSION_KEY
    _CWD_KEY: ClassVar[str] = CWD_KEY

    # Used only without a database: Agno session id -> session data.
    _memory: Dict[str, Dict[str, Any]] = field(default_factory=dict, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.approval not in ("ask", "auto"):
            raise ValueError("approval must be 'ask' or 'auto'")
        for name in ("skills", "subagents", "secrets"):
            value = getattr(self, name)
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise ValueError(f"{name} must be a list of names")
        if self.groups is not None and not (
            isinstance(self.groups, list) and all(isinstance(g, str) for g in self.groups)
        ):
            raise ValueError("groups must be a list of tool group names")
        if not isinstance(self.files, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in self.files.items()
        ):
            raise ValueError("files must map relative paths to text")
        super().__post_init__()

    @classmethod
    def from_definition(cls, definition: Dict[str, Any], **agno: Any) -> "BobAgent":
        """Build the agent from a compiled definition (CONTRACTS section 2) plus Agno settings such as id, db, sandbox."""
        values = Definition.from_dict(definition).to_dict()
        return cls(**{k: v for k, v in values.items() if v is not None}, **agno)

    def definition(self) -> Dict[str, Any]:
        """The compiled definition (CONTRACTS section 2) this agent carries."""
        return {key: getattr(self, key) for key in DEFINITION_KEYS}

    # ----------------------------------------------------------- approvals

    @property
    def _uses_native_hitl(self) -> bool:
        """Approval `ask` with a database: Bob's approval requests pause the run for a person."""
        return self.db is not None and self.approval == "ask"

    def acontinue_run(self, run_response: Any = None, **kwargs: Any) -> Any:
        """Deliver a person's decision to the run that waits for it (by run_response or run_id/session_id)."""
        from agno.agents._hitl import continue_run

        if not self._uses_native_hitl:
            raise ValueError("Only a run that is paused on an approval request can be continued")
        return continue_run(self, run_response, **kwargs)

    def continue_run(self, run_response: Any = None, **kwargs: Any) -> Any:
        from agno.agents._hitl import sync_events
        from agno.agents.base import run_coroutine_sync

        continuation = self.acontinue_run(run_response, **kwargs)
        return sync_events(continuation) if kwargs.get("stream") else run_coroutine_sync(continuation)

    @staticmethod
    def _approver() -> Any:
        """An approval callback that pauses the Agno run until a person decides, or None."""
        from agno.agents._hitl import active_bridge

        # The bridge belongs to the current run. Take it now: Bob's request arrives in another task.
        bridge = active_bridge()
        if bridge is None:
            return None

        async def approve(tool: str, arguments: Dict[str, Any], tool_call_id: str,
                          subagent: Optional[Dict[str, Any]] = None) -> bool:
            native: Dict[str, Any] = {"sdk": "bob", "tool_call_id": tool_call_id}
            if subagent:
                native["subagent"] = subagent
            return await bridge.request(tool, arguments, native)

        return approve

    # ----------------------------------------------------------------- run

    def _annotate_run_output(self, run: Any, run_state: Dict[str, Any]) -> None:
        output = run_state.get(METADATA_KEY)
        if output is not None:
            run.metadata = {**(run.metadata or {}), METADATA_KEY: output}

    async def _arun_adapter(self, input: Any, *, history: Any = None, **kwargs: Any) -> ExternalRunResult:
        content: List[str] = []
        tools: Dict[str, ToolExecution] = {}
        async for event in self._arun_adapter_stream(input, history=history, **kwargs):
            if isinstance(event, RunContentEvent):
                content.append(str(event.content or ""))
            elif isinstance(event, (ToolCallStartedEvent, ToolCallCompletedEvent)) and event.tool:
                tools[event.tool.tool_call_id or str(len(tools))] = event.tool
        return ExternalRunResult(content="".join(content), tools=list(tools.values()) or None)

    async def _arun_adapter_stream(
        self, input: Any, *, history: Any = None, **kwargs: Any
    ) -> AsyncIterator[RunOutputEvent]:
        session = kwargs.get("session")
        session_id = kwargs.get("session_id") or ""
        run_state = kwargs.get("run_state")
        if not isinstance(run_state, dict):
            run_state = {}
        identity = {"run_id": kwargs.get("run_id") or "", "agent_id": self.get_id(), "agent_name": self.name or ""}
        if session is None:
            data = self._memory.setdefault(session_id, {})
        else:
            if session.session_data is None:
                session.session_data = {}
            # Updated in place; the base class saves the session after the run.
            data = session.session_data
        turn = Turn(
            Definition.from_dict(self.definition()),
            str(input),
            session_id=session_id,
            run_id=identity["run_id"],
            session_data=data,
            request=(kwargs.get("metadata") or {}).get(METADATA_KEY),
            cwd=Path(self.cwd) if self.cwd else Path.cwd(),
            home=default_home(),
            approve=self._approver() if self.approval == "ask" else None,
            check_resume=lambda earlier: self._check_native_resume(earlier, session),
        )
        run_state[METADATA_KEY] = turn.output
        tools: Dict[str, ToolExecution] = {}
        async for event in turn.events():
            kind = event["type"]
            sub = subagent_event(event, identity)
            if sub is not None:
                yield sub
            elif kind == "text":
                yield RunContentEvent(content=event["text"], **identity)
            elif kind == "plan":
                entries = event["entries"]
                yield BobPlanEvent(entries=entries, metadata={"name": "bob_plan", "entries": entries}, **identity)
            elif kind == "tool_call":
                tool = ToolExecution(tool_call_id=event["tool_call_id"], tool_name=event["tool"], tool_args=event["input"])
                tools[event["tool_call_id"]] = tool
                yield ToolCallStartedEvent(tool=tool, **identity)
            elif kind == "tool_result":
                tool = tools.get(event["tool_call_id"]) or ToolExecution(
                    tool_call_id=event["tool_call_id"], tool_name=event["tool"]
                )
                tool.result = event["output"]
                tool.tool_call_error = event["is_error"]
                yield ToolCallCompletedEvent(tool=tool, content=tool.result, **identity)
            elif kind == "usage":
                yield ExternalRunMetricsEvent(metrics=RunMetrics(cost=event["cost"]), **identity)
