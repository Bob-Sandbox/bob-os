"""The JSON-lines protocol between the host (`NativeBobAgent`) and the runner in the container.

One JSON object per line, UTF-8, on the runner's stdin (host to runner) and stdout
(runner to host). Every object has a `type`. `PROTOCOL.md` is the full description;
this module is the one place that builds and checks the messages.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from bobos_agent.turn import SESSION_DATA_KEYS

PROTOCOL_VERSION = 1
MAX_LINE_BYTES = 16 * 1024 * 1024

# Host to runner.
TURN = "turn"
APPROVAL = "approval"
INTERRUPT = "interrupt"
PING = "ping"
HOST_TYPES = (TURN, APPROVAL, INTERRUPT, PING)

# Runner to host.
READY = "ready"
TEXT = "text"
PLAN = "plan"
TOOL_CALL = "tool_call"
TOOL_RESULT = "tool_result"
USAGE = "usage"
SESSION_DATA = "session_data"
APPROVAL_REQUEST = "approval_request"
RESULT = "result"
RUNNER_TYPES = (READY, TEXT, PLAN, TOOL_CALL, TOOL_RESULT, USAGE, SESSION_DATA, APPROVAL_REQUEST, RESULT)

# The session data keys the runner reads and returns: all that the turn keeps, so that
# Bob's conversation, the workspace and the session's usage totals (its limits) carry over.
SESSION_KEYS = SESSION_DATA_KEYS

STATUSES = ("completed", "cancelled", "error")


class ProtocolError(ValueError):
    """A line is not a valid protocol message."""


def encode(message: Dict[str, Any]) -> bytes:
    """One message as a line. Refuses NaN and unknown types."""
    kind = message.get("type")
    if kind not in HOST_TYPES and kind not in RUNNER_TYPES:
        raise ProtocolError(f"Unknown message type {kind!r}")
    # A lone surrogate (from a bad file name, say) becomes "?" instead of failing the line.
    line = json.dumps(message, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8", "replace")
    if len(line) >= MAX_LINE_BYTES:
        raise ProtocolError(f"Message of type {kind} is {len(line)} bytes; the limit is {MAX_LINE_BYTES}")
    return line + b"\n"


def decode(line: bytes | str, allowed: tuple[str, ...]) -> Dict[str, Any]:
    """Parse one line and check its type against `allowed`."""
    if isinstance(line, bytes):
        line = line.decode("utf-8", errors="strict")
    try:
        message = json.loads(line)
    except ValueError as error:
        raise ProtocolError(f"Not JSON: {line[:200]!r}") from error
    if not isinstance(message, dict) or not isinstance(message.get("type"), str):
        raise ProtocolError(f"Not a message object: {line[:200]!r}")
    if message["type"] not in allowed:
        raise ProtocolError(f"Unexpected message type {message['type']!r}")
    return message


# ------------------------------------------------------------- host to runner


def turn(
    *,
    session_id: str,
    run_id: str,
    input: str,
    definition: Dict[str, Any],
    metadata: Optional[Dict[str, Any]] = None,
    session_data: Optional[Dict[str, Any]] = None,
    agent_id: Optional[str] = None,
    heartbeat_timeout: float = 30.0,
    max_seconds: float = 7200.0,
    egress: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    message = {
        "type": TURN,
        "protocol": PROTOCOL_VERSION,
        "session_id": session_id,
        "run_id": run_id,
        "agent_id": agent_id,
        "input": input,
        "definition": definition,
        "metadata": metadata or {},
        "session_data": {k: v for k, v in (session_data or {}).items() if k in SESSION_KEYS},
        "heartbeat_timeout": heartbeat_timeout,
        "max_seconds": max_seconds,
    }
    if egress is not None:
        # Optional: the runner checks this firewall from inside before Bob starts.
        message["egress"] = egress
    return message


def check_turn(message: Dict[str, Any]) -> Dict[str, Any]:
    """Validate a turn request; returns it."""
    if message.get("type") != TURN:
        raise ProtocolError("The first message must be a turn request")
    if message.get("protocol") != PROTOCOL_VERSION:
        raise ProtocolError(f"Protocol {message.get('protocol')!r} is not supported; this runner speaks {PROTOCOL_VERSION}")
    for key in ("session_id", "run_id", "input"):
        if not isinstance(message.get(key), str):
            raise ProtocolError(f"turn.{key} must be a string")
    if not message["session_id"]:
        raise ProtocolError("turn.session_id must not be empty")
    for key in ("definition", "metadata", "session_data"):
        if not isinstance(message.get(key), dict):
            raise ProtocolError(f"turn.{key} must be an object")
    if message.get("egress") is not None and not isinstance(message["egress"], dict):
        raise ProtocolError("turn.egress must be an object")
    for key in ("heartbeat_timeout", "max_seconds"):
        value = message.get(key)
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
            raise ProtocolError(f"turn.{key} must be a number of seconds, 0 or more")
    return message


def approval(approval_id: str, allow: bool) -> Dict[str, Any]:
    return {"type": APPROVAL, "id": approval_id, "allow": bool(allow)}


def interrupt() -> Dict[str, Any]:
    return {"type": INTERRUPT}


def ping() -> Dict[str, Any]:
    return {"type": PING}


# ------------------------------------------------------------- runner to host


def ready(*, fake: bool, version: str) -> Dict[str, Any]:
    return {"type": READY, "protocol": PROTOCOL_VERSION, "runner": version, "fake": fake}


# The turn events are the dicts that `bobos_agent.turn.Turn.events()` yields, unchanged:
# text, plan, tool_call, tool_result and usage.
TURN_EVENTS = (TEXT, PLAN, TOOL_CALL, TOOL_RESULT, USAGE)


def session_data(data: Dict[str, Any]) -> Dict[str, Any]:
    return {"type": SESSION_DATA, "data": {k: v for k, v in data.items() if k in SESSION_KEYS}}


def approval_request(approval_id: str, tool: str, input: Any, native: Dict[str, Any]) -> Dict[str, Any]:
    return {"type": APPROVAL_REQUEST, "id": approval_id, "tool": tool, "input": input, "native": native}


def result(
    *, status: str, output: Optional[Dict[str, Any]], data: Dict[str, Any], error: Optional[str] = None
) -> Dict[str, Any]:
    if status not in STATUSES:
        raise ProtocolError(f"Unknown result status {status!r}")
    return {
        "type": RESULT,
        "status": status,
        "error": error,
        "output": output,
        "session_data": {k: v for k, v in data.items() if k in SESSION_KEYS},
    }
