"""`NativeBobAgent`: Bob OS turns in Bob OS's own sandbox containers, with unpatched Agno.

The agent is an Agno external agent (`BaseExternalAgent`, through `bobos_agent.BobAgent`,
whose definition fields, validation, human-in-the-loop continuation and run output it
keeps). Agno stores the session and the runs and pauses a run for approval; nothing of
`agno.sandbox` is used. Each turn:

1. `SandboxManager.start_turn` starts the container `<prefix>-<session>-<n>` with the
   session's two volumes, on a network of its own.
2. The turn request goes to the runner on stdin; its events come back on stdout and are
   yielded as Agno run events (content, tool call started and completed, `bob_plan`).
3. An approval request pauses the Agno run through the native human-in-the-loop bridge
   (`bridge.request`). The continuation's decision goes back to the same container,
   which is still waiting.
4. The result's section 2 output is the run's metadata `bobos`; the Bob session id and
   directory and the workspace record go to the Agno session data.

    agent = NativeBobAgent.from_definition(
        definition, id="pr-reviewer", db=db,
        image="bobos-sandbox-native:0.1.0", env={"BOB_API_KEY": ...}, prefix="bobos-sbx",
    )
    async for event in agent.arun(text, session_id=..., stream=True, metadata={"bobos": {...}}):
        ...

If the server process dies during a turn, the runner sees stdin close or misses the
heartbeat, stops Bob, commits the work so far and exits, so the container is gone after
`heartbeat_timeout` seconds at most. The volumes keep the workspace and Bob's state, and
the runner keeps the session data on the home volume as well, so the next turn resumes
Bob's conversation even though the host never saw the cut-off turn's result. The run
row Agno left behind (running or paused) keeps the session busy until it is cancelled:
call `agent.acancel_run(run_id)` for it after a restart, and `SandboxManager.sweep()`.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, ClassVar, Dict, Optional, Tuple

from agno.agents.base import ExternalRunMetricsEvent
from agno.metrics import RunMetrics
from agno.models.response import ToolExecution
from agno.run.agent import RunContentEvent, RunOutputEvent, ToolCallCompletedEvent, ToolCallStartedEvent

from bobos_agent.agent import METADATA_KEY, BobAgent, BobPlanEvent
from bobos_sandbox import protocol
from bobos_sandbox.manager import SandboxManager, TurnProcess

__all__ = ["NativeBobAgent", "SandboxTurnError", "shared_manager", "DEFAULT_IMAGE", "NATIVE_KEY"]

DEFAULT_IMAGE = "bobos-sandbox-native:0.1.0"
# The host's own record in the Agno session data: {"turns": n}.
NATIVE_KEY = "bobos_native"
# Seconds the host waits for the runner's result after it asked the runner to stop.
STOP_GRACE_SECONDS = 60.0

_MANAGERS: Dict[Tuple[Any, ...], SandboxManager] = {}


def shared_manager(prefix: str, *, engine: Optional[str] = None, network: str = "isolated", **limits: Any) -> SandboxManager:
    """One manager per process and setting, so that its volume cache and live turns are shared."""
    # One manager per prefix: its live turns and sweep must see each other. `network` is
    # the default only; every NativeBobAgent passes its own network for each turn.
    key = (prefix, engine, tuple(sorted(limits.items())))
    if key not in _MANAGERS:
        _MANAGERS[key] = SandboxManager(prefix, engine=engine, network=network, **limits)
    return _MANAGERS[key]


class SandboxTurnError(RuntimeError):
    """The turn failed in the sandbox, or the sandbox failed."""


@dataclass
class NativeBobAgent(BobAgent):
    """A `BobAgent` whose turns run in Bob OS's native sandbox.

    Args (besides the definition fields of `BobAgent` and Agno's `id`, `db`, `hitl_timeout`):
        image: The sandbox image (`bobos-sandbox-native:<version>` or an environment's image built on it).
        env: The sandbox's environment: `BOB_API_KEY`, secrets, `GIT_TOKEN`, environment
            variables, `BOBOS_FAKE_BOB=1` for tests. Values reach the container through the
            engine CLI's own environment, not its command line.
        prefix: First part of the names of the session's containers, volumes and networks.
        network: `isolated` (the internet only; the default), `{"mode": "restricted", "allow": [...]}`,
            `none`, or an existing network name (no firewall). See `bobos_sandbox.manager`.
        engine: Engine CLI (`podman`, `podman-remote`, `docker`); default detected.
        manager: A `SandboxManager` to use; default `shared_manager(prefix, engine=, network=)`.
        heartbeat_interval: Seconds between pings to the runner.
        heartbeat_timeout: The runner stops the turn when the host is silent this long.
        max_turn_seconds: The runner stops a turn after this long, approvals included.
    """

    image: str = field(default_factory=lambda: os.environ.get("BOBOS_SANDBOX_IMAGE") or DEFAULT_IMAGE)
    env: Dict[str, str] = field(default_factory=dict, repr=False)
    prefix: str = "bobos-sbx"
    network: Any = "isolated"
    engine: Optional[str] = None
    manager: Optional[SandboxManager] = field(default=None, repr=False)
    heartbeat_interval: float = 5.0
    heartbeat_timeout: float = 30.0
    max_turn_seconds: float = 7200.0

    _sandbox_runtime: ClassVar[Optional[str]] = None
    # The settings include secret values (env) and a live manager.
    _storable: ClassVar[bool] = False

    def __post_init__(self) -> None:
        if self.sandbox is not None:
            raise ValueError("NativeBobAgent runs its own sandbox; do not pass sandbox=")
        if not isinstance(self.env, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in self.env.items()):
            raise ValueError("env must map names to text")
        from bobos_sandbox.manager import parse_network

        parse_network(self.network)  # Raises ValueError for a bad setting.
        if not 0 < self.heartbeat_interval < self.heartbeat_timeout or self.heartbeat_timeout <= 0:
            raise ValueError("heartbeat_interval must be positive and shorter than heartbeat_timeout")
        super().__post_init__()
        if self.manager is None:
            self.manager = shared_manager(self.prefix, engine=self.engine, network=self.network)

    # ----------------------------------------------------------- lifecycle

    async def aarchive_session(self, session_id: str) -> Dict[str, Any]:
        """Remove the session's sandbox resources (containers, networks, both volumes)."""
        assert self.manager is not None
        return await self.manager.archive(session_id)

    async def _ainterrupt_run(self, handle: Any) -> None:
        # Agno's cancellation watcher calls this; the runner stops Bob and still reports the turn.
        await handle.send(protocol.interrupt())

    async def _heartbeat(self, handle: TurnProcess) -> None:
        while await handle.send(protocol.ping()):
            await asyncio.sleep(self.heartbeat_interval)

    @staticmethod
    def _merge(data: Dict[str, Any], update: Any) -> None:
        if isinstance(update, dict):
            for key in protocol.SESSION_KEYS:
                if key in update:
                    data[key] = update[key]

    async def _drain(self, handle: TurnProcess, timeout: float) -> Optional[Dict[str, Any]]:
        """Read until the runner's result, answering approval requests with a denial."""

        async def read() -> Optional[Dict[str, Any]]:
            while True:
                message = await handle.receive()
                if message is None or message["type"] == protocol.RESULT:
                    return message
                if message["type"] == protocol.APPROVAL_REQUEST:
                    await handle.send(protocol.approval(message["id"], False))

        try:
            return await asyncio.wait_for(read(), timeout)
        except asyncio.TimeoutError:
            return None

    # ----------------------------------------------------------------- run

    async def _arun_adapter_stream(
        self, input: Any, *, history: Any = None, **kwargs: Any
    ) -> AsyncIterator[RunOutputEvent]:
        assert self.manager is not None
        session = kwargs.get("session")
        session_id = kwargs.get("session_id") or ""
        run_id = kwargs.get("run_id") or ""
        run_state = kwargs.get("run_state")
        if not isinstance(run_state, dict):
            run_state = {}
        metadata = kwargs.get("metadata") or {}
        identity = {"run_id": run_id, "agent_id": self.get_id(), "agent_name": self.name or ""}
        if session is None:
            data = self._memory.setdefault(session_id, {})
        else:
            if session.session_data is None:
                session.session_data = {}
            data = session.session_data  # Updated in place; Agno saves the session after the run.
        if not session_id:
            raise SandboxTurnError("A native sandbox turn needs a session id")
        self._check_native_resume(data.get(self._SESSION_KEY), session)
        native = data.setdefault(NATIVE_KEY, {})
        turn = int(native.get("turns") or 0) + 1
        native["turns"] = turn
        approve = self._approver() if self.approval == "ask" else None

        # Starts the container and sets its firewall; raises before Bob can start if that fails.
        handle = await self.manager.start_turn(session_id, turn, self.image, self.env, network=self.network)
        self._set_run_handle(run_id, handle)
        heartbeat: Optional[asyncio.Task] = None
        result: Optional[Dict[str, Any]] = None
        tools: Dict[str, ToolExecution] = {}
        try:
            ready = handle.ready or {}
            if ready.get("protocol") != protocol.PROTOCOL_VERSION:
                raise SandboxTurnError(f"The sandbox speaks protocol {ready.get('protocol')}, not {protocol.PROTOCOL_VERSION}")
            heartbeat = asyncio.create_task(self._heartbeat(handle))
            request = protocol.turn(
                session_id=session_id, run_id=run_id, agent_id=self.get_id(), input=str(input),
                definition=self.definition(), metadata=metadata, session_data=data,
                heartbeat_timeout=self.heartbeat_timeout, max_seconds=self.max_turn_seconds,
                egress=handle.egress_check,
            )
            if not await handle.send(request):
                raise SandboxTurnError(f"The sandbox closed before the turn started: {self._tail(handle)}")
            while result is None:
                message = await handle.receive()
                if message is None:
                    raise SandboxTurnError(f"The sandbox ended without a result: {self._tail(handle)}")
                kind = message["type"]
                if kind == protocol.TEXT:
                    yield RunContentEvent(content=message["text"], **identity)
                elif kind == protocol.PLAN:
                    entries = message["entries"]
                    yield BobPlanEvent(entries=entries, metadata={"name": "bob_plan", "entries": entries}, **identity)
                elif kind == protocol.TOOL_CALL:
                    tool = ToolExecution(tool_call_id=message["tool_call_id"], tool_name=message["tool"], tool_args=message["input"])
                    tools[message["tool_call_id"]] = tool
                    yield ToolCallStartedEvent(tool=tool, **identity)
                elif kind == protocol.TOOL_RESULT:
                    tool = tools.get(message["tool_call_id"]) or ToolExecution(
                        tool_call_id=message["tool_call_id"], tool_name=message["tool"]
                    )
                    tool.result = message["output"]
                    tool.tool_call_error = message["is_error"]
                    yield ToolCallCompletedEvent(tool=tool, content=tool.result, **identity)
                elif kind == protocol.USAGE:
                    yield ExternalRunMetricsEvent(metrics=RunMetrics(cost=message["cost"]), **identity)
                elif kind == protocol.SESSION_DATA:
                    self._merge(data, message.get("data"))
                elif kind == protocol.APPROVAL_REQUEST:
                    # Without a person to ask (approval ask but no database), the request is refused.
                    allowed = bool(approve and await approve(message["tool"], message["input"], message["id"]))
                    await handle.send(protocol.approval(message["id"], allowed))
                elif kind == protocol.RESULT:
                    result = message
        finally:
            if result is None:
                # Cancelled, failed, or the consumer stopped: let the runner stop Bob and commit.
                await handle.send(protocol.interrupt())
                result = await self._drain(handle, STOP_GRACE_SECONDS)
            if heartbeat is not None:
                heartbeat.cancel()
                with suppress(asyncio.CancelledError):
                    await heartbeat
            if result is not None:
                self._merge(data, result.get("session_data"))
                if isinstance(result.get("output"), dict):
                    run_state[METADATA_KEY] = result["output"]
            await handle.finish()
            self.manager.forget(handle)
        if result is None:
            raise SandboxTurnError("The sandbox gave no result")
        if result.get("status") == "error":
            raise SandboxTurnError(result.get("error") or "The turn failed in the sandbox")

    @staticmethod
    def _tail(handle: TurnProcess) -> str:
        return " | ".join(handle.stderr_tail[-8:]) or "no output"
