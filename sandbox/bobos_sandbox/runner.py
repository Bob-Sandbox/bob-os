"""The process in a native sandbox container: `python -m bobos_sandbox.runner`.

It performs one turn with `bobos_agent`'s logic and exits:

1. Write `ready`, then read the `turn` request from stdin.
2. Run the turn with `bobos_agent.turn.Turn` in `/workspace`: materialize the agent's
   files, prepare or clone the workspace, run Bob or the fake, commit, and build the
   CONTRACTS section 2 output. `/bobos:push` pushes instead. This module adds no turn
   logic of its own.
3. Relay the turn's events, approval requests and the result as JSON lines on stdout.

Control while the turn runs: `approval` answers an `approval_request`, `interrupt`
stops Bob (the work so far is still committed and reported), and `ping` keeps the
host alive. If stdin closes, or no message arrives for `heartbeat_timeout` seconds,
the host is gone: the runner interrupts the turn, commits, and exits, so the
container never outlives its host by more than that timeout. `max_seconds` bounds
the whole turn the same way.

The session data (Bob session id and directory, the workspace record) is also kept
on the home volume, in `$HOME/.bobos/native-session.json`, after every change. A
turn that was cut off can therefore be resumed by the next turn even if the host
never received its result.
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

from bobos_sandbox import protocol

VERSION = "0.1.0"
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
    """The session data for this turn: the host's record, overridden by the volume's.

    The runner writes the volume copy during a turn, so it is never older than the
    host's copy; it is newer when the host lost the previous turn's result.
    """
    data = {k: v for k, v in host.items() if k in protocol.SESSION_KEYS}
    data.update({k: v for k, v in volume.items() if k in protocol.SESSION_KEYS})
    return data


class Runner:
    def __init__(self, out: Any) -> None:
        self.out = out
        self.reader: Optional[asyncio.StreamReader] = None
        self.last_input = time.monotonic()
        self.decisions: Dict[str, asyncio.Future] = {}
        self.turn_task: Optional[asyncio.Task] = None
        self.stop_reason_override: Optional[str] = None
        self.warnings: List[str] = []
        self.host_gone = False

    # ------------------------------------------------------------- output

    def send(self, message: Dict[str, Any]) -> None:
        if self.host_gone:
            return
        try:
            self.out.write(protocol.encode(message))
            self.out.flush()
        except (BrokenPipeError, OSError):
            self.host_gone = True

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
        if self.turn_task is None and why == "host_gone":
            os._exit(0)  # No turn has started, so there is nothing to commit.
        if self.turn_task is None or self.turn_task.done():
            return
        if warning:
            self.warnings.append(warning)
        self.stop_reason_override = "cancelled"
        self.turn_task.cancel()

    # ---------------------------------------------------------- approvals

    async def approve(self, tool: str, arguments: Dict[str, Any], tool_call_id: str) -> bool:
        """Ask the host and wait for its decision. `Turn` awaits this for `approval: ask`."""
        approval_id = str(tool_call_id or f"approval-{len(self.decisions) + 1}")
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self.decisions[approval_id] = future
        self.send(protocol.approval_request(approval_id, tool, arguments, {"sdk": "bob", "tool_call_id": tool_call_id}))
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
                    self.send(event)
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

        from bobos_agent.turn import Definition, Turn, default_home

        if request.get("egress"):
            # Fail closed: a sandbox whose firewall is not in place must not run Bob.
            from bobos_sandbox import egress

            problems = await asyncio.to_thread(egress.verify, request["egress"])
            if problems:
                message = "The sandbox network isolation could not be verified: " + "; ".join(problems)
                self.send(protocol.result(status="error", output=None, data=request["session_data"], error=message))
                return 2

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
        if status == "cancelled" or (self.stop_reason_override and not output.get("stop_reason")):
            output["stop_reason"] = self.stop_reason_override or "cancelled"
        if self.warnings:
            output["warnings"] = [*output.get("warnings", []), *self.warnings]
        try:
            save_volume_state(data)
        except OSError as failure:
            print(f"bobos runner: could not save the session data: {failure}", file=sys.stderr)
        self.send(protocol.result(status=status, output=output, data=data, error=error))
        control.cancel()
        return 0


def main() -> int:
    # Only protocol lines may reach the host on stdout. Everything else written to
    # stdout (Bob, git, libraries) goes to stderr instead.
    protocol_fd = os.dup(1)
    os.dup2(2, 1)
    out = os.fdopen(protocol_fd, "wb", buffering=0)
    return asyncio.run(Runner(out).main())


if __name__ == "__main__":
    sys.exit(main())
