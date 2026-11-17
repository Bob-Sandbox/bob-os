"""How a turn runs. The session manager talks only to the `TurnRunner` interface.

- `NativeRunner` (default, `BOBOS_SANDBOX_BACKEND=native`) builds a `NativeBobAgent` for every
  turn: one container per turn with per-session volumes, on unpatched Agno.
- `SandboxRunner` (`BOBOS_SANDBOX_BACKEND=agno`) builds a `BobAgent` and runs it through Agno's
  sandbox coordinator and checkpoints; it needs the Agno patches.
- `FakeRunner` is an in-process script that yields the same Agno event objects. It is for
  API tests that must not start containers.
"""

from __future__ import annotations

import asyncio
import logging
import re
from contextlib import aclosing
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Protocol
from uuid import uuid4

from agno.exceptions import SessionBusyError
from agno.models.response import ToolExecution
from agno.run.agent import (
    CustomEvent,
    RunContentEvent,
    RunContinuedEvent,
    RunOutput,
    RunPausedEvent,
    RunStartedEvent,
    ToolCallCompletedEvent,
    ToolCallStartedEvent,
)
from agno.run.base import RunStatus

from bobos_server import engine as eng
from bobos_server.config import Settings
from bobos_server.errors import ApiError

log = logging.getLogger("bobos.runner")


@dataclass
class TurnRequest:
    session_id: str
    run_id: str
    agent_id: str
    agent_version: int
    definition: dict[str, Any]
    image: str
    env: dict[str, str]
    input: str
    metadata: dict[str, Any]
    reattach: bool = False
    # The native sandbox's network: "isolated" or {"mode": "restricted", "allow": [...]}.
    network: Any = "isolated"
    # Removes vault values from text (`str -> str`); the native agent applies it to everything it
    # hands to Agno's run records.
    redact: Any = None
    # The session's repository for the turn's git proxy: {"url", "ref"?, "push", "token", "username",
    # "insecure"}. The token is here and never in `env`. None without a repository.
    git: dict[str, Any] | None = field(default=None, repr=False)
    # The session's project: sandbox containers and volumes carry it as the label io.bobos.project.
    project: str = "default"
    # The attached memory stores with their files (CONTRACTS section 6):
    # [{"store_id", "name", "access", "description", "instructions", "files": {path: content}}].
    memory: list[dict[str, Any]] = field(default_factory=list, repr=False)
    # What the turn was given of each store, {store_id: {path: sha256}}; the server's own record.
    memory_given: dict[str, dict[str, str]] = field(default_factory=dict, repr=False)


class TurnRunner(Protocol):
    name: str

    def stream(self, request: TurnRequest) -> AsyncIterator[Any]:
        """Agno run events of the turn, then its terminal `RunOutput`."""

    async def decide(self, request: TurnRequest, tool_call_id: str, allow: bool) -> None:
        """Deliver a person's decision to the live turn that is waiting for it (by the model's tool call id)."""

    async def cancel(self, request: TurnRequest) -> None:
        """Cancel the live turn; its stream then ends with a cancelled RunOutput."""

    async def health(self) -> str:
        """`ok` or `error`: whether the runner can start sandboxes."""

    def can_reattach(self) -> bool:
        """Whether a turn that was live before a restart can be continued."""

    async def startup(self) -> None:
        """Called once when the server starts, before restart recovery."""

    async def abandon(self, request: TurnRequest) -> None:
        """Settle a turn that a previous server process left live and that cannot be reattached."""

    async def clear(self, request: TurnRequest) -> list[str]:
        """Settle every run of the request's session that is still in flight, and remove the
        session's leftover turn containers (not its volumes). Only for a session none of whose runs
        is live: a run a failed turn left behind keeps the session busy (SessionBusyError) until
        then. Returns the ids of the runs it settled."""

    async def archive_session(self, request: TurnRequest) -> None:
        """Remove the session's sandbox resources when the session is archived."""

    async def delete_session(self, request: TurnRequest) -> None:
        """Remove the session's sandbox resources for good, before the session is deleted.
        Raises when a resource is left, so the delete stops and can be tried again."""

    async def fork_session(self, source: TurnRequest, target: TurnRequest, conversation: bool) -> None:
        """Copy the source session's workspace and Bob's state to the new session `target`
        (without Bob's conversation when `conversation` is False). Raises ApiError 409
        `no_volumes` when the source's volumes are gone."""


def is_run_output(item: Any) -> bool:
    return isinstance(item, RunOutput)


# ---------------------------------------------------------------------------
# The production runner
# ---------------------------------------------------------------------------


class SandboxRunner:
    name = "sandbox"

    def __init__(self, settings: Settings, agno_db: Any, engine_binary: str) -> None:
        self.settings = settings
        self.db = agno_db
        self.binary = engine_binary
        self._agents: dict[str, Any] = {}

    def _agent(self, request: TurnRequest) -> Any:
        from agno.sandbox._harness import coordinator
        from bobos_agent import BobAgent  # type: ignore
        from bobos_agent.sandbox import build_sandbox  # type: ignore

        sandbox = build_sandbox(
            image=request.image,
            env=request.env,
            name_prefix=self.settings.sandbox_prefix,
            network=None,
            checkpoint_dir=self.settings.checkpoint_dir,
            docker_binary=self.binary,
            namespace=self.settings.project,
        )
        agent = BobAgent.from_definition(request.definition, id=request.agent_id, db=self.db, sandbox=sandbox)
        # Every turn ends with a checkpoint and the container is removed; the next turn restores.
        coordinator(agent).warm_computer_seconds = 0
        return agent

    async def stream(self, request: TurnRequest) -> AsyncIterator[Any]:
        agent = await asyncio.to_thread(self._agent, request)
        self._agents[request.run_id] = agent
        try:
            # Closed with this stream, in this task: Agno's run then ends and frees the session.
            async with aclosing(agent.arun(
                request.input,
                session_id=request.session_id,
                run_id=request.run_id,
                stream=True,
                stream_events=True,
                yield_run_output=True,
                metadata=request.metadata,
            )) as items:
                async for item in items:
                    yield item
        finally:
            self._agents.pop(request.run_id, None)

    def _live(self, request: TurnRequest) -> Any:
        agent = self._agents.get(request.run_id)
        return agent if agent is not None else self._agent(request)

    async def decide(self, request: TurnRequest, approval_id: str, allow: bool) -> None:
        from agno.agents._hitl import read_run, submit_decisions

        agent = self._live(request)
        run = await read_run(agent, request.run_id, request.session_id, None)
        if run is None:
            raise LookupError("The paused run was not found")
        tools = []
        for requirement in run.requirements or []:
            tool = requirement.tool_execution
            if tool is not None and tool.tool_call_id == approval_id:
                tool.confirmed = allow
                tools.append(tool)
        if not tools:
            raise LookupError(f"Approval {approval_id} is not pending")
        await submit_decisions(agent, request.run_id, request.session_id, None, tools)

    async def cancel(self, request: TurnRequest) -> None:
        await self._live(request).acancel_run(request.run_id)

    async def health(self) -> str:
        return "ok" if await eng.ok(self.binary) else "error"

    def can_reattach(self) -> bool:
        return True

    async def startup(self) -> None:
        if not agno_patched():
            raise RuntimeError(
                "BOBOS_SANDBOX_BACKEND=agno needs Agno with the Bob OS patches "
                "(runtime/agno-patches/apply.sh); use the native backend on an unpatched Agno")

    async def abandon(self, request: TurnRequest) -> None:
        await self.cancel(request)

    async def clear(self, request: TurnRequest) -> list[str]:
        agent = self._agent(request)
        session = await agent.aget_session(request.session_id)
        unfinished = (RunStatus.pending.value, RunStatus.running.value, RunStatus.paused.value)
        stale = [run.run_id for run in (getattr(session, "runs", None) or [])
                 if getattr(run.status, "value", run.status) in unfinished]
        # This process's claim on the session, held by a run whose stream nobody reads any more.
        held = agent._sessions_in_flight.get(request.session_id)
        if held is not None and held not in stale:
            stale.append(held)
        for run_id in stale:
            await agent.acancel_run(run_id)  # no live handle: Agno stores the run as cancelled
            agent._release_session(request.session_id, run_id)
        return stale

    async def archive_session(self, request: TurnRequest) -> None:
        return None  # checkpoints are kept, as Agno keeps them

    async def delete_session(self, request: TurnRequest) -> None:
        return None  # Agno's coordinator owns the checkpoints; this backend does not remove them

    async def fork_session(self, source: TurnRequest, target: TurnRequest, conversation: bool) -> None:
        raise ApiError(422, "fork_unsupported", "Forking a session needs the native sandbox backend "
                                                "(BOBOS_SANDBOX_BACKEND=native)")


def agno_patched() -> bool:
    """Whether the installed Agno carries the Bob OS patches (the agno backend needs them)."""
    from agno.sandbox.protocol import NATIVE_SESSION_KEYS

    return "bob" in NATIVE_SESSION_KEYS


class NativeRunner(SandboxRunner):
    """The native backend (CONTRACTS section 5): `NativeBobAgent`, one container per turn with
    per-session volumes, on unpatched Agno. No reattach after a restart."""

    name = "native"

    def _agent(self, request: TurnRequest) -> Any:
        from dataclasses import fields

        from bobos_sandbox import NativeBobAgent  # type: ignore

        extra: dict[str, Any] = {"git": request.git}
        if request.redact is not None and "redact" in {f.name for f in fields(NativeBobAgent)}:
            extra["redact"] = request.redact
        if request.memory:
            extra["memory"] = request.memory
        return NativeBobAgent.from_definition(
            request.definition,
            id=request.agent_id,
            db=self.db,
            image=request.image,
            env=request.env,
            prefix=self.settings.sandbox_prefix,
            network=request.network,
            engine=self.binary,
            manager=self._manager(),
            project=request.project,
            **extra,
        )

    def _manager(self) -> Any:
        """The one manager of this stack: helpers from the server's sandbox image, the operator's limits."""
        from bobos_sandbox import shared_manager  # type: ignore

        return shared_manager(
            self.settings.sandbox_prefix, engine=self.binary, network="isolated",
            helper_image=self.settings.sandbox_image, tmp_size=self.settings.sandbox_tmp_size,
            egress_block=tuple(self.settings.egress_block),
        )

    def can_reattach(self) -> bool:
        return False

    async def startup(self) -> None:
        removed = await self._manager().sweep()
        log.info("native sandbox sweep at start: %s", removed)

    async def abandon(self, request: TurnRequest) -> None:
        # No live handle exists in this process, so Agno marks the stored run cancelled.
        await self._agent(request).acancel_run(request.run_id)

    async def clear(self, request: TurnRequest) -> list[str]:
        stale = await super().clear(request)
        manager = self._manager()
        # Turn containers before the infra container whose namespaces they use; volumes stay.
        for name in sorted(await manager.containers(request.session_id), key=lambda n: n.endswith("-infra")):
            await manager.remove_container(name)
        return stale

    async def archive_session(self, request: TurnRequest) -> None:
        await self._agent(request).aarchive_session(request.session_id)

    async def delete_session(self, request: TurnRequest) -> None:
        await self._agent(request).aarchive_session(request.session_id)
        # `archive` removes volumes on a best-effort basis; a delete must not leave one behind.
        left = await self._manager().volumes(request.session_id)
        if left:
            raise RuntimeError(f"volumes still present: {', '.join(sorted(left))}")

    async def fork_session(self, source: TurnRequest, target: TurnRequest, conversation: bool) -> None:
        from bobos_sandbox.manager import VolumesMissing  # type: ignore

        try:
            copied = await self._manager().fork(source.session_id, target.session_id, project=target.project,
                                                conversation=conversation)
        except VolumesMissing as error:
            raise ApiError(409, "no_volumes", f"The session cannot be forked: {error}") from None
        log.info("forked %s to %s: %s", source.session_id, target.session_id, copied)


# ---------------------------------------------------------------------------
# The in-process fake (tests only)
# ---------------------------------------------------------------------------


@dataclass
class _FakeTurn:
    cancelled: asyncio.Event = field(default_factory=asyncio.Event)
    decisions: dict[str, asyncio.Future] = field(default_factory=dict)


class FakeRunner:
    """Scripted turns, the same script as the runtime's fake Bob mode.

    Every turn: text chunks, a plan, one `execute_command` call, a new file `fake-<n>.txt`.
    Input words: APPROVAL (ask first), SLOW (about 30 s, interruptible), FAIL (error),
    ECHO_ENV (prints the sandbox environment, to test redaction), SPLIT_SECRET (streams
    BOB_API_KEY split over several chunks), PAUSE_TEXT (waits like SLOW in the middle of a
    message, after its first chunk), NUL (NUL characters in the tool call, its result and the
    answer, as a command that prints binary output), RECALL (repeats every answer of the session's
    conversation, which a fork copies, as Bob's conversation store would hold them: not redacted),
    SUBAGENT (a `spawn_subagent` call whose subagent `helper` runs a command that prints
    BOB_API_KEY, then its message and summary at the end of the turn, as the runtime's
    `bob_subagent` events).

    Memory lines (with attached stores), as the runtime's fake Bob: `MEMORY-WRITE <store> <path>
    <text>` writes a memory, `MEMORY-DELETE <store> <path>` deletes one. `${NAME}` in the text is
    the sandbox variable NAME (to test redaction). A change to a read-only store is refused, as the
    runtime does; `MEMORY-FORCE <store> <path> <text>` reports the change anyway (a runtime that
    breaks the rule, to test the server's own check).

    As Agno, a session takes one run at a time: a run holds the session until its stream ends, and
    a stream that nobody reads to its end keeps holding it. A new run then raises SessionBusyError
    until `clear` settles the stale one.
    """

    name = "fake"

    def __init__(self, slow_seconds: float = 30.0, approval_call_id: str | None = None) -> None:
        self.slow_seconds = slow_seconds
        # The tool call id of every approval request, for tests (default: a new random one)
        self.approval_call_id = approval_call_id
        self.turns: dict[str, int] = {}
        # The answers of each session's conversation, as given (RECALL repeats them).
        self.said: dict[str, list[str]] = {}
        self._live: dict[str, _FakeTurn] = {}
        # The run that holds each session (Agno's run in flight), by session id.
        self.in_flight: dict[str, str] = {}

    async def stream(self, request: TurnRequest) -> AsyncIterator[Any]:
        if request.reattach:
            raise RuntimeError("The fake runner cannot reattach to a turn after a restart")
        held = self.in_flight.get(request.session_id)
        if held is not None and held != request.run_id:
            raise SessionBusyError(f"Session {request.session_id} already has run {held} in flight.",
                                   run_id=held, session_id=request.session_id)
        self.in_flight[request.session_id] = request.run_id
        async for item in self._script(request):
            yield item
        # Only a run that reached its end frees the session.
        if self.in_flight.get(request.session_id) == request.run_id:
            del self.in_flight[request.session_id]

    async def _script(self, request: TurnRequest) -> AsyncIterator[Any]:
        turn = _FakeTurn()
        self._live[request.run_id] = turn
        self.inputs = getattr(self, "inputs", []) + [request.input]
        self.requests = getattr(self, "requests", []) + [request]
        ids = {"run_id": request.run_id, "session_id": request.session_id, "agent_id": request.agent_id}
        text = request.input
        try:
            yield RunStartedEvent(**ids)
            if text.startswith("/bobos:push"):
                yield RunContentEvent(content="Pushed branch bobos/fake to origin.", **ids)
                yield self._output(request, RunStatus.completed, "Pushed branch bobos/fake to origin.", n=None)
                return
            n = self.turns.get(request.session_id, 0) + 1
            self.turns[request.session_id] = n
            if "FAIL" in text:
                yield self._output(request, RunStatus.error, "Fake Bob failed as asked", n=n)
                return
            if "APPROVAL" in text:
                approval_id = self.approval_call_id or "call_" + uuid4().hex[:8]
                if "LONG_ID" in text:  # a tool call id like a real model's: long base64 with / + =
                    approval_id = "call_12970940985302238883__thought__AY89a1/xP/7yp1H5S+" + "Qk9C/T1M+" * 40 + "=="
                tool = ToolExecution(tool_call_id=approval_id, tool_name="execute_command",
                                     tool_args={"command": f"touch approved-{n}.txt"}, requires_confirmation=True)
                future = asyncio.get_running_loop().create_future()
                turn.decisions[approval_id] = future
                yield RunPausedEvent(external_agent_request={"tool_call_id": approval_id}, tools=[tool], **ids)
                allowed = await self._wait(turn, future)
                if allowed is None:
                    yield self._output(request, RunStatus.cancelled, "Run cancelled", n=n)
                    return
                yield RunContinuedEvent(external_agent_request_id=approval_id, **ids)
                if not allowed:
                    yield RunContentEvent(content="The command was denied.", **ids)
                    yield self._output(request, RunStatus.completed, "The command was denied.", n=n)
                    return
            for i, chunk in enumerate((f"Fake turn {n}: ", "working on it.")):
                yield RunContentEvent(content=chunk, **ids)
                if i == 0 and "PAUSE_TEXT" in text and not await self._pause(turn):
                    yield self._output(request, RunStatus.cancelled, "Run cancelled", n=n)
                    return
            if "SPLIT_SECRET" in text:  # a secret that arrives split over several chunks
                key = request.env.get("BOB_API_KEY", "")
                for chunk in (" key=", key[:3], key[3:7], key[7:] + " end."):
                    yield RunContentEvent(content=chunk, **ids)
            if "SUBAGENT" in text:
                async for item in self._subagent(request, ids):
                    yield item
            yield CustomEvent(name="bob_plan", entries=[{"content": "Make a file", "status": "in_progress"}], **ids)
            args = {"command": f"echo turn {n} > fake-{n}.txt"}
            if "NUL" in text:
                args = {"command": "printf 'a\\0b'", "arg\x00": "x\x00"}
            call = ToolExecution(tool_call_id="call_" + uuid4().hex[:8], tool_name="execute_command", tool_args=args)
            yield ToolCallStartedEvent(tool=call, **ids)
            output = "ok"
            if "ECHO_ENV" in text:
                output = " ".join(f"{k}={v}" for k, v in sorted(request.env.items()))
            if "NUL" in text:
                output = "a\x00b"
            call.result = output
            yield ToolCallCompletedEvent(tool=call, content=output, **ids)
            if "SLOW" in text and not await self._pause(turn):
                yield self._output(request, RunStatus.cancelled, "Run cancelled", n=n)
                return
            answer = f"Done with turn {n}." + (f" {output}" if "ECHO_ENV" in text else "") + ("\x00" if "NUL" in text else "")
            if "RECALL" in text:
                answer += " Earlier: " + " | ".join(self.said.get(request.session_id, []))
            self.said.setdefault(request.session_id, []).append(answer)
            yield RunContentEvent(content=answer, **ids)
            yield self._output(request, RunStatus.completed, answer, n=n)
        finally:
            self._live.pop(request.run_id, None)

    async def _subagent(self, request: TurnRequest, ids: dict) -> AsyncIterator[Any]:
        spawn = ToolExecution(tool_call_id="spawn_" + uuid4().hex[:8], tool_name="spawn_subagent",
                              tool_args={"name": "helper", "description": "print the key"})
        yield ToolCallStartedEvent(tool=spawn, **ids)
        link = {"name": "helper", "call_id": spawn.tool_call_id, "at": "2026-11-16T10:00:01Z"}

        def sub(event: dict) -> CustomEvent:
            return CustomEvent(name="bob_subagent", metadata={"name": "bob_subagent", "event": event}, **ids)

        yield sub({"type": "tool_call", "tool_call_id": "sub_1", "tool": "execute_command",
                   "input": {"command": "echo $BOB_API_KEY"}, "subagent": link})
        yield sub({"type": "tool_result", "tool_call_id": "sub_1", "tool": "execute_command",
                   "output": request.env.get("BOB_API_KEY", ""), "is_error": False, "subagent": link})
        spawn.result = "<task_result>printed the key</task_result>"
        yield ToolCallCompletedEvent(tool=spawn, content=spawn.result, **ids)
        yield sub({"type": "message", "text": f"The key is {request.env.get('BOB_API_KEY', '')}.", "subagent": link})
        yield sub({"type": "subagent", "subagent": {"name": "helper", "call_id": spawn.tool_call_id},
                   "subagent_id": "sub-task", "stop_reason": "stop", "is_error": False, "duration_ms": 5,
                   "num_turns": 1, "num_tool_calls": 1, "cost": 0.0})

    async def _pause(self, turn: _FakeTurn) -> bool:
        """Wait about slow_seconds; False when the turn is cancelled meanwhile."""
        for _ in range(max(1, int(self.slow_seconds / 0.1))):
            if turn.cancelled.is_set():
                return False
            await asyncio.sleep(0.1)
        return True

    async def _wait(self, turn: _FakeTurn, future: asyncio.Future) -> bool | None:
        cancel = asyncio.ensure_future(turn.cancelled.wait())
        done, _ = await asyncio.wait({future, cancel}, return_when=asyncio.FIRST_COMPLETED)
        cancel.cancel()
        return future.result() if future in done else None

    def _output(self, request: TurnRequest, status: RunStatus, content: str, n: int | None) -> RunOutput:
        files = [{"path": f"fake-{n}.txt", "status": "A"}] if n is not None and status == RunStatus.completed else []
        result = {
            "stop_reason": "end_turn" if status == RunStatus.completed else "cancelled",
            "usage": {"cost": 0.01, "total_cost": 0.01 * (n or 0), "num_turns": 1, "duration_ms": 10, "num_tool_calls": 1},
            "workspace": {
                "branch": f"bobos/{request.session_id[5:13]}", "base_commit": "0" * 40, "head_commit": "1" * 40,
                "changed_files": files,
                "patch": "".join(f"diff --git a/{f['path']} b/{f['path']}\n+turn {n}\n" for f in files),
                "patch_truncated": False,
            },
        }
        if "ECHO_ENV" in request.input:
            result["workspace"]["patch"] += "".join(f"+{v}\n" for v in request.env.values())
        if request.memory:
            result["memory"] = self._memory(request)
        return RunOutput(run_id=request.run_id, session_id=request.session_id, agent_id=request.agent_id,
                         status=status, content=content,
                         metadata={**request.metadata, "sandbox": {"native_metadata": {"bobos": result}}})

    @staticmethod
    def _memory(request: TurnRequest) -> dict[str, Any]:
        """The run output's `memory` from the MEMORY-* lines of the input."""
        stores = {m["name"]: m for m in request.memory}
        out: dict[str, list] = {"changes": [], "conflicts": [], "refused": [], "skipped": []}
        for line in request.input.splitlines():
            parts = line.strip().split(" ", 3)
            if parts[0] not in ("MEMORY-WRITE", "MEMORY-DELETE", "MEMORY-FORCE") or len(parts) < 3:
                continue
            store = stores.get(parts[1])
            if store is None:
                continue
            content = None
            if parts[0] != "MEMORY-DELETE":
                content = re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", lambda m: request.env.get(m.group(1), ""),
                                 parts[3] if len(parts) > 3 else "")
            if store["access"] != "read_write" and parts[0] != "MEMORY-FORCE":
                out["refused"].append({"store_id": store["store_id"], "path": parts[2], "reason": "read_only"})
                continue
            out["changes"].append({"store_id": store["store_id"], "path": parts[2], "content": content})
        return out

    async def decide(self, request: TurnRequest, approval_id: str, allow: bool) -> None:
        turn = self._live.get(request.run_id)
        future = turn.decisions.get(approval_id) if turn else None
        if future is None or future.done():
            raise LookupError(f"Approval {approval_id} is not pending")
        future.set_result(allow)

    async def cancel(self, request: TurnRequest) -> None:
        turn = self._live.get(request.run_id)
        if turn is not None:
            turn.cancelled.set()

    async def health(self) -> str:
        return "ok"

    def can_reattach(self) -> bool:
        return False

    async def startup(self) -> None:
        return None

    async def abandon(self, request: TurnRequest) -> None:
        return None

    async def clear(self, request: TurnRequest) -> list[str]:
        held = self.in_flight.pop(request.session_id, None)
        return [held] if held is not None else []

    async def archive_session(self, request: TurnRequest) -> None:
        self.archived = getattr(self, "archived", []) + [request.session_id]

    async def delete_session(self, request: TurnRequest) -> None:
        if getattr(self, "fail_delete", False):
            raise RuntimeError("the engine is not reachable")
        self.deleted = getattr(self, "deleted", []) + [request.session_id]

    async def fork_session(self, source: TurnRequest, target: TurnRequest, conversation: bool) -> None:
        """Records the fork. `no_volumes` holds sessions whose volumes are gone; `fail_fork` fails
        the copy. With the conversation, the fake's turn count carries over, as Bob's would."""
        if source.session_id in getattr(self, "no_volumes", set()):
            raise ApiError(409, "no_volumes", "The session cannot be forked: its volumes are gone")
        if getattr(self, "fork_gate", None) is not None:  # tests: hold the copy until the gate opens
            await self.fork_gate.wait()
        if getattr(self, "fail_fork", False):
            raise RuntimeError("the volumes could not be copied")
        self.forks = getattr(self, "forks", []) + [(source.session_id, target.session_id, conversation)]
        if conversation and source.session_id in self.turns:
            self.turns[target.session_id] = self.turns[source.session_id]
            self.said[target.session_id] = list(self.said.get(source.session_id, []))
