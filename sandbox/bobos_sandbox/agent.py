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
5. With `memory` (the session's memory stores and their files), the turn request names the
   stores and one `memory_file` message per file follows it. The runner's `memory_change`
   messages and the result's notes become `bobos.memory`: `{"changes": [{"store_id", "path",
   "content"}], "conflicts", "refused", "skipped"}` (content null for a deleted file).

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
from typing import Any, Callable, ClassVar, Dict, List, Optional, Tuple

from agno.agents.base import ExternalRunMetricsEvent
from agno.metrics import RunMetrics
from agno.models.response import ToolExecution
from agno.run.agent import CustomEvent, RunContentEvent, RunOutputEvent, ToolCallCompletedEvent, ToolCallStartedEvent

from bobos_agent.agent import METADATA_KEY, BobAgent, BobPlanEvent, subagent_event
from bobos_sandbox import protocol
from bobos_sandbox.manager import SandboxManager, TurnProcess

__all__ = ["NativeBobAgent", "SandboxTurnError", "GitEvent", "shared_manager", "DEFAULT_IMAGE", "NATIVE_KEY"]

DEFAULT_IMAGE = "bobos-sandbox-native:0.1.0"
# The host's own record in the Agno session data: {"turns": n}.
NATIVE_KEY = "bobos_native"
# Seconds the host waits for the runner's result after it asked the runner to stop.
STOP_GRACE_SECONDS = 60.0
# At most this many warnings about messages the host shortened, for one turn.
MAX_HOST_WARNINGS = 20
# Seconds without a message from the host after which the runner stops the turn. Pings come every
# 5 s; 30 s was too short when the host is slow (memory pressure) and stopped healthy turns.
HEARTBEAT_TIMEOUT_SECONDS = 120.0
# Seconds past the runner's own limit (`max_turn_seconds`) after which the host gives up on the
# turn: it stops waiting, asks the runner to stop and removes the container.
DEADLINE_GRACE_SECONDS = 120.0

# New or changed files of one store in one turn (CONTRACTS section 6: a store holds at most 2,000).
MEMORY_FILES_LIMIT = 2000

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


# The fields of each git proxy event that reach Agno (CONTRACTS section 3, Events).
_GIT_FIELDS = {
    "repository.pushed": ("refs", "repository", "turn"),
    "repository.push_refused": ("refs", "reason", "repository", "turn"),
    "repository.pull_request": ("number", "url", "title", "head", "base", "repository", "turn"),
}


class MemoryChanges:
    """The `memory_change` messages of one turn, checked against the stores the host sent.

    A change must name an attached store, a path at most once, at most 2,000 new or changed
    files per store, and a deleted path only if the host sent that file."""

    def __init__(self, attachments: List[Dict[str, Any]]) -> None:
        self.sent = {a["store_id"]: set(a["files"]) for a in attachments}
        self.changes: List[Dict[str, Any]] = []
        self.paths: Dict[str, set] = {store_id: set() for store_id in self.sent}
        self.written: Dict[str, int] = {store_id: 0 for store_id in self.sent}

    def add(self, message: Dict[str, Any]) -> None:
        store_id, path, content = message["store_id"], message["path"], message["content"]
        if store_id not in self.sent:
            raise protocol.ProtocolError(f"memory_change for a store this turn does not have: {store_id!r}")
        if path in self.paths[store_id]:
            raise protocol.ProtocolError(f"memory_change for {path} came twice")
        if content is None and path not in self.sent[store_id]:
            raise protocol.ProtocolError(f"memory_change deletes {path}, which the store did not have")
        if content is not None:
            self.written[store_id] += 1
            if self.written[store_id] > MEMORY_FILES_LIMIT:
                raise protocol.ProtocolError(f"More than {MEMORY_FILES_LIMIT} changed files in one store")
        self.paths[store_id].add(path)
        self.changes.append({"store_id": store_id, "path": path, "content": content})

    def output(self, notes: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        notes = notes or {}
        return {"changes": self.changes, "conflicts": notes.get("conflicts") or [],
                "refused": notes.get("refused") or [], "skipped": notes.get("skipped") or []}


@dataclass
class GitEvent(CustomEvent):
    """What the turn's git proxy did: `metadata` is `{"name": "bobos_git", "type", "data"}`."""

    name: str = "bobos_git"
    metadata: Optional[Dict[str, Any]] = None


@dataclass
class NativeBobAgent(BobAgent):
    """A `BobAgent` whose turns run in Bob OS's native sandbox.

    Args (besides the definition fields of `BobAgent` and Agno's `id`, `db`, `hitl_timeout`):
        image: The sandbox image (`bobos-sandbox-native:<version>` or an environment's image built on it).
        env: The sandbox's environment: `BOB_API_KEY`, secrets, environment variables,
            `BOBOS_FAKE_BOB=1` for tests. Values reach the container through an env file, not
            the command line.
        git: The session's repository for the git proxy: `{"url", "ref"?, "push", "token"?,
            "username"?}`. The token goes to the proxy container only, never into `env`.
        prefix: First part of the names of the session's containers, volumes and networks.
        network: `isolated` (the internet only; the default), `{"mode": "restricted", "allow": [...]}`,
            `none`, or an existing network name (no firewall). See `bobos_sandbox.manager`.
        engine: Engine CLI (`podman`, `podman-remote`, `docker`); default detected.
        manager: A `SandboxManager` to use; default `shared_manager(prefix, engine=, network=)`.
        heartbeat_interval: Seconds between pings to the runner.
        heartbeat_timeout: The runner stops the turn when the host is silent this long.
        max_turn_seconds: The runner stops a turn after this long, approvals included.
        redact: `str -> str`, applied to every text before Agno gets it: content (chunks are
            released at whitespace, so a value split across two chunks is still caught), tool
            names, inputs and outputs, plan entries, approval requests, the `bobos` output and
            error messages. Session data and the run input are not passed through it.
        project: The Bob OS project of the session: its containers and volumes get the label
            `io.bobos.project`. None: no such label.
        memory: The session's memory stores for this turn (CONTRACTS section 6): `[{"store_id",
            "name", "access", "description", "instructions", "files": {path: content}}]`. With
            stores, the run metadata `bobos` gets `memory` beside `workspace`.
    """

    image: str = field(default_factory=lambda: os.environ.get("BOBOS_SANDBOX_IMAGE") or DEFAULT_IMAGE)
    env: Dict[str, str] = field(default_factory=dict, repr=False)
    prefix: str = "bobos-sbx"
    network: Any = "isolated"
    engine: Optional[str] = None
    manager: Optional[SandboxManager] = field(default=None, repr=False)
    heartbeat_interval: float = 5.0
    heartbeat_timeout: float = HEARTBEAT_TIMEOUT_SECONDS
    max_turn_seconds: float = 7200.0
    redact: Optional[Callable[[str], str]] = field(default=None, repr=False)
    git: Optional[Dict[str, Any]] = field(default=None, repr=False)
    project: Optional[str] = None
    memory: Optional[List[Dict[str, Any]]] = field(default=None, repr=False)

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
        # Raises ProtocolError (a ValueError) for bad attachments or files.
        protocol.memory_entries(self.memory or [])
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

    def _clean(self, value: Any) -> Any:
        """`redact` applied to every string in the value (dicts and lists included)."""
        if self.redact is None:
            return value
        if isinstance(value, str):
            return self.redact(value)
        if isinstance(value, dict):
            return {k: self._clean(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self._clean(v) for v in value]
        return value

    @staticmethod
    def _merge(data: Dict[str, Any], update: Any) -> None:
        if isinstance(update, dict):
            for key in protocol.SESSION_KEYS:
                if key in update:
                    data[key] = update[key]

    async def _drain(self, handle: TurnProcess, timeout: float,
                     memory: Optional["MemoryChanges"] = None) -> Optional[Dict[str, Any]]:
        """Read until the runner's result, answering approval requests with a denial and
        keeping memory changes."""

        async def read() -> Optional[Dict[str, Any]]:
            while True:
                message = await handle.receive()
                if message is None or message["type"] == protocol.RESULT:
                    return message
                if message["type"] == protocol.APPROVAL_REQUEST:
                    await handle.send(protocol.approval(message["id"], False))
                elif message["type"] == protocol.MEMORY_CHANGE and memory is not None:
                    with suppress(protocol.ProtocolError):
                        memory.add(protocol.check_report(message))

        try:
            return await asyncio.wait_for(read(), timeout)
        except (asyncio.TimeoutError, protocol.ProtocolError, ValueError):
            return None

    @staticmethod
    async def _receive(handle: TurnProcess, deadline: float, warnings: List[str]) -> Optional[Dict[str, Any]]:
        """The runner's next message, checked (`protocol.check_report`), before the turn's deadline.

        A log-only message that fails the check is shortened (`protocol.salvage_report`) or skipped,
        with a warning in `warnings`, and the turn goes on. Any other invalid message ends the turn."""
        while True:
            try:
                async with asyncio.timeout_at(deadline):
                    message = await handle.receive()
            except TimeoutError:
                raise SandboxTurnError("The sandbox gave no result before the turn's deadline; it was stopped") from None
            except ValueError as error:  # a line over the stream's limit
                raise SandboxTurnError(f"The sandbox sent a line that is too long: {error}") from None
            if message is None:
                return None
            try:
                return protocol.check_report(message)
            except protocol.ProtocolError as error:
                kind = message.get("type")
                if kind not in protocol.LOG_KINDS:
                    raise SandboxTurnError(f"The sandbox sent an invalid {kind} message: {error}") from None
                salvaged = protocol.salvage_report(message)
                if len(warnings) < MAX_HOST_WARNINGS:
                    done = "shortened" if salvaged is not None else "left out"
                    warnings.append(f"Bob OS {done} a {kind} message from the sandbox: {error}")
                if salvaged is not None:
                    return salvaged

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

        # Starts the container behind its firewall; raises before Bob can start if that fails.
        try:
            handle = await self.manager.start_turn(
                session_id, turn, self.image, self.env, network=self.network,
                max_seconds=self.max_turn_seconds + STOP_GRACE_SECONDS + 60, git=self.git, project=self.project,
            )
        except Exception as error:
            raise SandboxTurnError(self._clean(f"The sandbox could not start: {error}")) from None
        self._set_run_handle(run_id, handle)
        heartbeat: Optional[asyncio.Task] = None
        result: Optional[Dict[str, Any]] = None
        tools: Dict[str, ToolExecution] = {}
        # What the host changed in the runner's messages; added to the turn's warnings.
        host_warnings: List[str] = []
        # Text not yet released: with redaction, chunks are released up to the last whitespace.
        pending: List[str] = [""]
        memory = MemoryChanges(self.memory or [])

        def release(final: bool = False) -> Optional[str]:
            text = pending[0]
            if self.redact is None or final or len(text) > 65536:
                cut = len(text)
            else:
                cut = max(text.rfind(c) for c in " \n\t\r") + 1
            pending[0] = text[cut:]
            return self.redact(text[:cut]) if self.redact and cut else (text[:cut] or None)

        deadline = asyncio.get_running_loop().time() + self.max_turn_seconds + DEADLINE_GRACE_SECONDS
        try:
            ready = handle.ready or {}
            if ready.get("protocol") != protocol.PROTOCOL_VERSION:
                raise SandboxTurnError(f"The sandbox speaks protocol {ready.get('protocol')}, not {protocol.PROTOCOL_VERSION}")
            heartbeat = asyncio.create_task(self._heartbeat(handle))
            request = protocol.turn(
                session_id=session_id, run_id=run_id, agent_id=self.get_id(), input=str(input),
                definition=self.definition(), metadata=metadata, session_data=data,
                heartbeat_timeout=self.heartbeat_timeout, max_seconds=self.max_turn_seconds,
                egress=handle.egress_check, memory=protocol.memory_entries(self.memory or []),
            )
            if not await handle.send(request):
                raise SandboxTurnError(f"The sandbox closed before the turn started: {self._tail(handle)}")
            sending = True
            for store in self.memory or []:
                for path, content in store["files"].items():
                    # False: the runner stopped early (a bad request, the firewall check); its result says why.
                    sending = sending and await handle.send(protocol.memory_file(store["store_id"], path, content))
            while result is None:
                message = await self._receive(handle, deadline, host_warnings)
                if message is None:
                    raise SandboxTurnError(f"The sandbox ended without a result: {self._tail(handle)}")
                kind = message["type"]
                # What the git proxy did; at the result, everything it still has.
                for event in (await handle.stop_git() if kind == protocol.RESULT else handle.take_git_events()):
                    yield self._git_event(event, identity)
                if kind == protocol.TEXT:
                    pending[0] += message["text"]
                    chunk = release()
                    if chunk:
                        yield RunContentEvent(content=chunk, **identity)
                    continue
                if kind in (protocol.PLAN, protocol.TOOL_CALL, protocol.TOOL_RESULT, protocol.APPROVAL_REQUEST, protocol.RESULT,
                            protocol.MESSAGE, protocol.SUBAGENT):
                    chunk = release(final=True)
                    if chunk:
                        yield RunContentEvent(content=chunk, **identity)
                    message = {**message, **{k: self._clean(message[k]) for k in ("entries", "tool", "input", "output", "text")
                                             if k in message}}
                sub = subagent_event(message, identity) if kind in protocol.LOG_KINDS else None
                if sub is not None:
                    # A subagent's work: shown in the log, not a tool call of this run.
                    yield sub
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
                elif kind == protocol.MEMORY_CHANGE:
                    try:
                        memory.add(message)
                    except protocol.ProtocolError as error:
                        raise SandboxTurnError(f"The sandbox sent an invalid memory_change message: {error}") from None
                elif kind == protocol.APPROVAL_REQUEST:
                    # Without a person to ask (approval ask but no database), the request is refused.
                    allowed = False
                    if approve is not None:
                        try:
                            # No new task: the approval bridge runs in this run's own task.
                            async with asyncio.timeout_at(deadline):
                                allowed = bool(await approve(message["tool"], message["input"], message["id"],
                                                             message.get("subagent")))
                        except TimeoutError:
                            raise SandboxTurnError("The approval was not answered before the turn's deadline") from None
                    await handle.send(protocol.approval(message["id"], allowed))
                elif kind == protocol.RESULT:
                    result = message
        finally:
            if result is None:
                # Cancelled, failed, or the consumer stopped: let the runner stop Bob and commit.
                await handle.send(protocol.interrupt())
                result = await self._drain(handle, STOP_GRACE_SECONDS, memory)
            if heartbeat is not None:
                heartbeat.cancel()
                with suppress(asyncio.CancelledError):
                    await heartbeat
            if result is not None:
                try:
                    result = protocol.check_report(result)
                except protocol.ProtocolError:
                    result = None
            if result is not None:
                self._merge(data, result.get("session_data"))
                if isinstance(result.get("output"), dict):
                    if host_warnings:
                        warnings = list(result["output"].get("warnings") or []) + host_warnings
                        result["output"]["warnings"] = warnings[: protocol.WARNINGS_LIMIT]
                    if self.memory:
                        # Beside `workspace`, also when the turn failed: the runner counts every change
                        # it sent as saved. Redacted below with the rest of the output.
                        result["output"]["memory"] = memory.output(result.get("memory"))
                    run_state[METADATA_KEY] = self._clean(result["output"])
            # Removes the container by force when the runner does not exit in time.
            await handle.finish()
            self.manager.forget(handle)
        if result is None:
            raise SandboxTurnError("The sandbox gave no result")
        if result.get("status") == "error":
            raise SandboxTurnError(self._clean(result.get("error") or "The turn failed in the sandbox"))

    def _git_event(self, event: Dict[str, Any], identity: Dict[str, Any]) -> GitEvent:
        kind = event["type"]
        data = self._clean({k: event.get(k) for k in _GIT_FIELDS[kind]})
        return GitEvent(metadata={"name": "bobos_git", "type": kind, "data": data}, **identity)

    def _tail(self, handle: TurnProcess) -> str:
        return self._clean(" | ".join(handle.stderr_tail[-8:]) or "no output")
