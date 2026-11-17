"""The process in a native sandbox container: `python -m bobos_sandbox.runner`.

It performs one turn with `bobos_agent`'s logic and exits:

1. Write `ready`, then read the `turn` request from stdin, and the `memory_file` messages
   of its memory stores (pings may come between them).
2. Run the turn with `bobos_agent.turn.Turn` in `/workspace`: materialize the agent's
   files, prepare or clone the workspace, run Bob or the fake, commit, and build the
   CONTRACTS section 2 output. `/bobos:push` pushes instead. This module adds no turn
   logic of its own.
3. Relay the turn's events, approval requests and the result as JSON lines on stdout. At
   the end, one `memory_change` for each change in a memory store, then the result.

Control while the turn runs: `approval` answers an `approval_request`, `interrupt`
stops Bob (the work so far is still committed and reported), and `ping` keeps the
host alive. If stdin closes, or no message arrives for `heartbeat_timeout` seconds,
the host is gone: the runner interrupts the turn, commits, and exits, so the
container never outlives its host by more than that timeout. `max_seconds` bounds
the whole turn the same way.

The session data (Bob session id and directory, the workspace record) is also kept
on the home volume, in `$HOME/.bobos/native-session.json`, after every change. A
turn that was cut off can therefore be resumed by the next turn even if the host
never received its result. The agent can write to that file, so it only fills in
what the host's record lacks; it never overrides the host, and it holds no limits.

The runner makes itself non-dumpable at start (`prctl(PR_SET_DUMPABLE, 0)`): the
commands Bob runs have the same uid, and must not ptrace the runner or reach its
`/proc` entries, such as its stdin, where the host delivers approval decisions.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from bobos_sandbox import __version__ as VERSION, protocol

WORKSPACE = os.environ.get("BOBOS_WORKSPACE", "/workspace")
STATE_FILE = ".bobos/native-session.json"


def _state_path() -> Path:
    return Path(os.environ.get("HOME") or "/tmp") / STATE_FILE


def load_volume_state() -> Dict[str, Any]:
    path = _state_path()
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def save_volume_state(data: Dict[str, Any]) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps({k: v for k, v in data.items() if k in protocol.SESSION_KEYS}))
    os.replace(temporary, path)


def merge_session_data(host: Dict[str, Any], volume: Dict[str, Any]) -> Dict[str, Any]:
    """The session data for this turn: the host's record, with the volume's copy for keys it lacks.

    The volume copy matters when the host lost the first turn's result (no Bob session id
    yet). The agent can write to it, so it never replaces what the host sent.
    """
    data = {k: v for k, v in volume.items() if k in protocol.SESSION_KEYS}
    data.update({k: v for k, v in host.items() if k in protocol.SESSION_KEYS and v not in (None, "", {})})
    return data


PR_SET_DUMPABLE = 4


def make_undumpable() -> bool:
    """`prctl(PR_SET_DUMPABLE, 0)`: no ptrace and no /proc/<pid> access from other uid-1000 processes."""
    import ctypes

    try:
        libc = ctypes.CDLL(None, use_errno=True)
        return libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False  # Not Linux (unit tests on a Mac).


# Limits for what one message carries. The event log keeps 16 KB of a tool result anyway.
TOOL_TEXT_LIMIT = 64 * 1024
TOOL_INPUT_LIMIT = 64 * 1024
CHANGED_FILES_LIMIT = 2000


def shrink(value: Any, limit: int) -> Any:
    """A copy with every string longer than `limit` cut, marked with how much was cut."""
    if isinstance(value, str):
        if len(value) > limit:
            return value[:limit] + f"... [{len(value) - limit} characters cut]"
        return value
    if isinstance(value, dict):
        return {k: shrink(v, limit) for k, v in value.items()}
    if isinstance(value, list):
        return [shrink(v, limit) for v in value]
    return value


def cap_event(event: Dict[str, Any]) -> Dict[str, Any]:
    if event.get("type") == protocol.MESSAGE:
        return {**event, "text": shrink(event.get("text"), TOOL_TEXT_LIMIT)}
    if event.get("type") == protocol.TOOL_RESULT:
        output = event.get("output")
        if not isinstance(output, str):
            output = json.dumps(output, default=str)
        return {**event, "output": shrink(output, TOOL_TEXT_LIMIT)}
    if event.get("type") == protocol.TOOL_CALL:
        try:
            size = len(json.dumps(event.get("input"), default=str))
        except (TypeError, ValueError):
            size = TOOL_INPUT_LIMIT + 1
        if size > TOOL_INPUT_LIMIT:
            return {**event, "input": shrink(event.get("input"), 4096)}
    return event


def cap_output(output: Dict[str, Any]) -> None:
    """Bound the per-run output: `changed_files` at CHANGED_FILES_LIMIT entries (the patch is already bounded)."""
    workspace = output.get("workspace")
    if isinstance(workspace, dict) and isinstance(workspace.get("changed_files"), list):
        files = workspace["changed_files"]
        if len(files) > CHANGED_FILES_LIMIT:
            workspace["changed_files"] = files[:CHANGED_FILES_LIMIT]
            workspace["changed_files_truncated"] = True
            workspace["changed_files_total"] = len(files)


def fallback_result(message: Dict[str, Any], reason: str) -> Dict[str, Any]:
    """The smallest useful result when the real one cannot be sent: status error, workspace ids only."""
    output = message.get("output") if isinstance(message.get("output"), dict) else {}
    workspace = output.get("workspace") if isinstance(output.get("workspace"), dict) else {}
    small = {
        "stop_reason": output.get("stop_reason"),
        "usage": output.get("usage") if isinstance(output.get("usage"), dict) else {},
        "workspace": {k: workspace.get(k) for k in ("branch", "base_commit", "head_commit") if k in workspace},
    }
    data = message.get("session_data") if isinstance(message.get("session_data"), dict) else {}
    try:
        protocol.encode(protocol.result(status="error", output=small, data=data))
    except (protocol.ProtocolError, ValueError, TypeError):
        data = {}
    memory = message.get("memory") if isinstance(message.get("memory"), dict) else None
    try:
        protocol.encode(protocol.result(status="error", output=small, data=data, memory=memory))
    except (protocol.ProtocolError, ValueError, TypeError):
        memory = None
    return protocol.result(
        status="error", output=small, data=data, memory=memory,
        error=f"The turn's result could not be sent in full ({reason[:300]}); the work is committed on the session branch",
    )


class TurnEnded(Exception):
    """The turn ended before it started: `code` is the runner's exit code."""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


class Runner:
    def __init__(self, out: Any) -> None:
        self.out = out
        self.reader: Optional[asyncio.StreamReader] = None
        self.last_input = time.monotonic()
        self.decisions: Dict[str, asyncio.Future] = {}
        self.turn_task: Optional[asyncio.Task] = None
        self.stop_reason_override: Optional[str] = None
        self.stop_error: Optional[str] = None
        self.warnings: List[str] = []
        self.host_gone = False
        # The runner stopped the turn because the host closed its input or went silent: what it
        # writes may reach no one.
        self.host_lost = False

    # ------------------------------------------------------------- output

    def send(self, message: Dict[str, Any]) -> bool:
        """Write one message. A message that is too large is shortened; one that still cannot be
        encoded is dropped, except a result, which becomes a small error result. Returns whether the
        message itself went out."""
        if self.host_gone:
            return False
        try:
            line = protocol.encode(message)
        except (protocol.ProtocolError, ValueError, TypeError) as error:
            if message.get("type") == protocol.MEMORY_CHANGE:
                # Never cut memory content: a change that cannot be sent is not sent.
                print(f"bobos runner: dropped a memory_change message: {error}", file=sys.stderr)
                return False
            try:
                line = protocol.encode(shrink(message, 16 * 1024))
            except (protocol.ProtocolError, ValueError, TypeError) as error:
                print(f"bobos runner: dropped a {message.get('type')} message: {error}", file=sys.stderr)
                if message.get("type") != protocol.RESULT:
                    return False
                line = protocol.encode(fallback_result(message, str(error)))
        try:
            self.out.write(line)
            self.out.flush()
            return True
        except (BrokenPipeError, OSError):
            self.host_gone = True
            return False

    # -------------------------------------------------------------- input

    async def open_stdin(self) -> None:
        loop = asyncio.get_running_loop()
        self.reader = asyncio.StreamReader(limit=protocol.MAX_LINE_BYTES)
        await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(self.reader), sys.stdin)

    async def read_message(self) -> Optional[Dict[str, Any]]:
        assert self.reader is not None
        line = await self.reader.readline()
        if not line:
            return None
        self.last_input = time.monotonic()
        return protocol.decode(line, protocol.HOST_TYPES)

    async def control_loop(self) -> None:
        """Handle approvals, interrupts and pings until stdin closes."""
        while True:
            try:
                message = await self.read_message()
            except protocol.ProtocolError as error:
                print(f"bobos runner: ignoring a bad control message: {error}", file=sys.stderr)
                continue
            if message is None:
                self.stop("host_gone", "The host closed the connection; the turn was stopped")
                return
            kind = message["type"]
            if kind == protocol.APPROVAL:
                future = self.decisions.get(str(message.get("id")))
                if future is not None and not future.done():
                    future.set_result(message.get("allow") is True)
            elif kind == protocol.INTERRUPT:
                self.stop("cancelled", None)

    async def watchdog(self, heartbeat_timeout: float, max_seconds: float) -> None:
        started = time.monotonic()
        while True:
            await asyncio.sleep(1)
            now = time.monotonic()
            if heartbeat_timeout and now - self.last_input > heartbeat_timeout:
                self.stop("host_gone", f"No message from the host for {heartbeat_timeout:.0f} s; the turn was stopped")
                return
            if max_seconds and now - started > max_seconds:
                self.stop("cancelled", f"The turn ran longer than {max_seconds:.0f} s and was stopped")
                return

    def stop(self, why: str, warning: Optional[str]) -> None:
        if why == "host_gone":
            self.host_lost = True
        if self.turn_task is None and why == "host_gone":
            os._exit(0)  # No turn has started, so there is nothing to commit.
        if self.turn_task is None or self.turn_task.done():
            return
        if warning:
            self.warnings.append(warning)
            # The runner stopped the turn itself (silent host, time limit, SIGTERM, closed input):
            # an error that says why, not an interrupt.
            self.stop_error = self.stop_error or warning
        self.stop_reason_override = "cancelled"
        self.turn_task.cancel()

    async def read_memory(self, request: Dict[str, Any]) -> List[Dict[str, Any]]:
        """The turn's memory stores with their files, from the `memory_file` messages after `turn`.

        Pings and approvals may come between them. Raises TurnEnded when the host is gone or
        interrupts, or a message breaks the protocol (after the result is sent)."""
        entries = request.get("memory") or []
        files: Dict[str, Dict[str, str]] = {e["store_id"]: {} for e in entries}
        wanted = {e["store_id"]: e["files"] for e in entries}
        remaining = sum(wanted.values())
        timeout = float(request["heartbeat_timeout"]) or None
        while remaining:
            try:
                message = await asyncio.wait_for(self.read_message(), timeout)
                if message is None:
                    raise TurnEnded(0)  # The host is gone; nothing has started.
                if message["type"] == protocol.INTERRUPT:
                    self.send(protocol.result(status="cancelled", output=None, data=request["session_data"],
                                              error=None))
                    raise TurnEnded(0)
                if message["type"] != protocol.MEMORY_FILE:
                    continue  # ping, or an approval for nothing
                checked = protocol.check_memory_file(message)
                store = files.get(checked["store_id"])
                if store is None:
                    raise protocol.ProtocolError(f"memory_file for a store the turn does not have: {checked['store_id']!r}")
                if checked["path"] in store:
                    raise protocol.ProtocolError(f"memory_file {checked['path']} came twice")
                if len(store) >= wanted[checked["store_id"]]:
                    raise protocol.ProtocolError(f"More memory_file messages than the turn announced for {checked['store_id']!r}")
                store[checked["path"]] = checked["content"]
                remaining -= 1
            except asyncio.TimeoutError:
                raise TurnEnded(0) from None
            except (protocol.ProtocolError, ValueError) as error:
                self.send(protocol.result(status="error", output=None, data=request["session_data"],
                                          error=f"The memory stores could not be received: {error}"))
                raise TurnEnded(2) from None
        return [{**{k: v for k, v in e.items() if k != "files"}, "files": files[e["store_id"]]} for e in entries]

    # ---------------------------------------------------------- approvals

    async def approve(self, tool: str, arguments: Dict[str, Any], tool_call_id: str,
                      subagent: Optional[Dict[str, Any]] = None) -> bool:
        """Ask the host and wait for its decision. `Turn` awaits this for `approval: ask`."""
        approval_id = str(tool_call_id or f"approval-{len(self.decisions) + 1}")
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self.decisions[approval_id] = future
        self.send(protocol.approval_request(approval_id, tool, arguments, {"sdk": "bob", "tool_call_id": tool_call_id},
                                            subagent))
        try:
            return await future
        finally:
            self.decisions.pop(approval_id, None)

    # --------------------------------------------------------------- turn

    async def run_turn(self, turn: Any) -> None:
        data = turn.session_data
        last = {"value": None}

        def changed() -> None:
            value = json.dumps({k: data.get(k) for k in protocol.SESSION_KEYS}, sort_keys=True, default=str)
            if value != last["value"]:
                last["value"] = value
                save_volume_state(data)
                self.send(protocol.session_data(data))

        try:
            async for event in turn.events():
                # The workspace record is set before the first event, Bob's session id with its first message.
                changed()
                if event.get("type") in protocol.TURN_EVENTS:
                    self.send(cap_event(event))
        finally:
            changed()

    async def main(self) -> int:
        from bobos_agent import fake

        await self.open_stdin()
        # `rm -f` and `stop` send SIGTERM: stop the turn and commit, as when the host is gone.
        asyncio.get_running_loop().add_signal_handler(
            signal.SIGTERM, lambda: self.stop("host_gone", "The container was stopped; the turn was stopped")
        )
        self.send(protocol.ready(fake=fake.enabled(), version=VERSION))
        try:
            first = await self.read_message()
            if first is None:
                return 0
            request = protocol.check_turn(first)
        except protocol.ProtocolError as error:
            self.send(protocol.result(status="error", output=None, data={}, error=str(error)))
            return 2
        try:
            memory = await self.read_memory(request)
        except TurnEnded as ended:
            return ended.code

        from bobos_agent.turn import Definition, Turn, default_home

        if request.get("egress"):
            # Fail closed: a sandbox whose firewall is not in place must not run Bob.
            from bobos_sandbox import egress

            problems = await asyncio.to_thread(egress.verify, request["egress"])
            if problems:
                message = "The sandbox network isolation could not be verified: " + "; ".join(problems)
                self.send(protocol.result(status="error", output=None, data=request["session_data"], error=message))
                return 2
            # What the firewall helper found, for example an allowed host that did not resolve.
            self.warnings += [str(w) for w in request["egress"].get("warnings") or []]

        data = merge_session_data(request["session_data"], load_volume_state())
        try:
            turn = Turn(
                Definition.from_dict(request["definition"]),
                request["input"],
                session_id=request["session_id"],
                run_id=request["run_id"],
                session_data=data,
                request=(request["metadata"] or {}).get("bobos"),
                cwd=Path(WORKSPACE),
                home=default_home(),
                approve=self.approve,
                memory=memory,
            )
        except (TypeError, ValueError) as error:
            self.send(protocol.result(status="error", output=None, data=data, error=str(error)))
            return 2
        control = asyncio.create_task(self.control_loop())
        watchdog = asyncio.create_task(self.watchdog(float(request["heartbeat_timeout"]), float(request["max_seconds"])))
        self.turn_task = asyncio.create_task(self.run_turn(turn))
        status, error = "completed", None
        try:
            await self.turn_task
        except asyncio.CancelledError:
            status = "cancelled"
        except Exception as failure:  # The turn's own error; the output is still reported.
            status, error = "error", f"{type(failure).__name__}: {failure}"
        finally:
            watchdog.cancel()
        output = turn.output
        # Sent as memory_change messages, not in the result (whose line has a limit).
        notes = output.pop("memory", None)
        if status == "cancelled" or (self.stop_reason_override and not output.get("stop_reason")):
            output["stop_reason"] = self.stop_reason_override or "cancelled"
        if self.stop_error and status != "error":
            # Bob's usage so far is in the output (Turn reads it when it is cancelled).
            status, error = "error", self.stop_error
        if self.warnings:
            output["warnings"] = [*output.get("warnings", []), *self.warnings]
        cap_output(output)
        try:
            save_volume_state(data)
        except OSError as failure:
            print(f"bobos runner: could not save the session data: {failure}", file=sys.stderr)
        memory_notes = None
        if isinstance(notes, dict):
            sent = [change for change in notes.get("changes") or []
                    if self.send(protocol.memory_change(change["store_id"], change["path"], change["content"]))]
            try:
                # The markers' `given` now holds what the host has. Not when the host may be gone:
                # the changes then stay left changes, and the next turn reports them again.
                if not self.host_lost and not self.host_gone:
                    turn.memory.reported(turn.workspace.path, sent)
            except Exception as failure:
                print(f"bobos runner: could not update the memory markers: {failure}", file=sys.stderr)
            memory_notes = {key: notes.get(key) or [] for key in ("conflicts", "refused", "skipped")}
        self.send(protocol.result(status=status, output=output, data=data, error=error, memory=memory_notes))
        control.cancel()
        return 0


def main() -> int:
    if not make_undumpable() and sys.platform.startswith("linux"):
        print("bobos runner: could not make the runner non-dumpable", file=sys.stderr)
    # Only protocol lines may reach the host on stdout. Everything else written to
    # stdout (Bob, git, libraries) goes to stderr instead.
    protocol_fd = os.dup(1)
    os.dup2(2, 1)
    out = os.fdopen(protocol_fd, "wb", buffering=0)
    return asyncio.run(Runner(out).main())


if __name__ == "__main__":
    sys.exit(main())
