"""The JSON-lines protocol between the host (`NativeBobAgent`) and the runner in the container.

One JSON object per line, UTF-8, on the runner's stdin (host to runner) and stdout
(runner to host). Every object has a `type`. `PROTOCOL.md` is the full description;
this module is the one place that builds and checks the messages.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List, Optional

from bobos_agent import memory as _memory
from bobos_agent.turn import SESSION_DATA_KEYS

PROTOCOL_VERSION = 1
MAX_LINE_BYTES = 16 * 1024 * 1024

# Host to runner.
TURN = "turn"
APPROVAL = "approval"
INTERRUPT = "interrupt"
PING = "ping"
MEMORY_FILE = "memory_file"
HOST_TYPES = (TURN, APPROVAL, INTERRUPT, PING, MEMORY_FILE)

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
MEMORY_CHANGE = "memory_change"
MESSAGE = "message"  # A whole message of a subagent.
SUBAGENT = "subagent"  # How a subagent ended.
RUNNER_TYPES = (READY, TEXT, PLAN, TOOL_CALL, TOOL_RESULT, USAGE, SESSION_DATA, APPROVAL_REQUEST, RESULT, MEMORY_CHANGE,
                MESSAGE, SUBAGENT)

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
    heartbeat_timeout: float = 120.0,
    max_seconds: float = 7200.0,
    egress: Optional[Dict[str, Any]] = None,
    memory: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """The turn request. `memory` is the `memory_entries` of the attachments (absent without stores)."""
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
    if memory:
        message["memory"] = memory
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
    if message.get("memory") is not None:
        message["memory"] = check_memory_entries(message["memory"])
    return message


# ------------------------------------------------------------- memory stores (CONTRACTS section 6)


def memory_entries(attachments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The turn's `memory`: each attachment with the count of its files instead of the files.
    Checks the attachments and their files; raises ProtocolError."""
    try:
        checked = _memory.check_attachments(attachments)
    except ValueError as error:
        raise ProtocolError(str(error)) from None
    return [{**{k: v for k, v in a.items() if k != "files"}, "files": len(a["files"])} for a in checked]


def check_memory_entries(value: Any) -> List[Dict[str, Any]]:
    """`turn.memory`: at most 8 stores, each with a valid name, access and a file count."""
    if not isinstance(value, list) or len(value) > _memory.MAX_STORES:
        raise ProtocolError(f"turn.memory must be a list of at most {_memory.MAX_STORES} stores")
    out, names, ids = [], set(), set()
    for entry in value:
        try:
            store = _memory.check_store(entry)
        except ValueError as error:
            raise ProtocolError(f"turn.memory: {error}") from None
        count = entry.get("files")
        if isinstance(count, bool) or not isinstance(count, int) or not 0 <= count <= _memory.MAX_FILES:
            raise ProtocolError(f"turn.memory files must be a count from 0 to {_memory.MAX_FILES}")
        if store["name"] in names or store["store_id"] in ids:
            raise ProtocolError(f"turn.memory has the store {store['name']!r} twice")
        names.add(store["name"])
        ids.add(store["store_id"])
        out.append({**store, "files": count})
    return out


def memory_file(store_id: str, path: str, content: str) -> Dict[str, Any]:
    return {"type": MEMORY_FILE, "store_id": store_id, "path": path, "content": content}


def check_memory_file(message: Dict[str, Any]) -> Dict[str, Any]:
    """A `memory_file` message: a valid path and UTF-8 text of at most 100 KB."""
    if message.get("type") != MEMORY_FILE:
        raise ProtocolError(f"Expected a memory_file message, not {message.get('type')!r}")
    problem = _memory.path_problem(message.get("path"))
    if problem:
        raise ProtocolError(f"memory_file: {problem}")
    if not isinstance(message.get("store_id"), str):
        raise ProtocolError("memory_file.store_id must be text")
    try:
        _memory.check_content(message.get("content"))
    except ValueError as error:
        raise ProtocolError(f"memory_file: {error}") from None
    return {"type": MEMORY_FILE, "store_id": message["store_id"], "path": message["path"], "content": message["content"]}


def memory_change(store_id: str, path: str, content: Optional[str]) -> Dict[str, Any]:
    return {"type": MEMORY_CHANGE, "store_id": store_id, "path": path, "content": content}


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
TURN_EVENTS = (TEXT, PLAN, TOOL_CALL, TOOL_RESULT, USAGE, MESSAGE, SUBAGENT)


def session_data(data: Dict[str, Any]) -> Dict[str, Any]:
    return {"type": SESSION_DATA, "data": {k: v for k, v in data.items() if k in SESSION_KEYS}}


def approval_request(approval_id: str, tool: str, input: Any, native: Dict[str, Any],
                     subagent: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """`subagent` (`{"name", "call_id"}`, either may be null) when a subagent's tool call asks."""
    message = {"type": APPROVAL_REQUEST, "id": approval_id, "tool": tool, "input": input, "native": native}
    if subagent is not None:
        message["subagent"] = subagent
    return message


# ------------------------------------------------- the host's check of what the runner sends
#
# The runner shares the sandbox with the agent, so the host treats every runner message as
# untrusted: `check_report` keeps only known fields of the right type, within these limits
# (near what the runner itself applies), and raises ProtocolError for anything else.

TEXT_LIMIT = 1024 * 1024             # one text chunk, an error, an answer
NAME_LIMIT = 256                     # a tool name, a stop reason, a status
ID_LIMIT = 256 * 1024                # Bob's tool call ids carry the model's thought signature (seen: 13 KB)
JSON_LIMIT = 512 * 1024              # a tool input (the runner cuts it at 64 KB)
TOOL_OUTPUT_LIMIT = 128 * 1024       # the runner cuts tool output at 64 KB
PATCH_LIMIT = 3 * 256 * 1024 + 1024  # 256 KB of diff; U+FFFD for bad bytes takes 3 bytes
PATCH_BASE64_LIMIT = 4 * (256 * 1024 // 3 + 1) + 16
CHANGED_FILES_LIMIT = 2000
PATH_LIMIT = 4096
PLAN_LIMIT = 500
WARNINGS_LIMIT = 100


def _text(value: Any, name: str, limit: int, optional: bool = False) -> Optional[str]:
    if value is None and optional:
        return None
    if not isinstance(value, str):
        raise ProtocolError(f"{name} must be text")
    if len(value) > limit:
        raise ProtocolError(f"{name} is {len(value)} characters; the limit is {limit}")
    return value


USAGE_FIELDS = ("cost", "total_cost", "num_turns", "duration_ms", "num_tool_calls")
USAGE_COUNTS = ("num_turns", "num_tool_calls")


def _count(value: Any, name: str, optional: bool = True) -> Any:
    """A finite number of 0 or more."""
    import math

    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ProtocolError(f"{name} must be a finite number of 0 or more")
    return value


def _json(value: Any, name: str, limit: int) -> Any:
    try:
        size = len(json.dumps(value, allow_nan=False))
    except (TypeError, ValueError) as error:
        raise ProtocolError(f"{name} is not plain JSON") from error
    if size > limit:
        raise ProtocolError(f"{name} is {size} bytes; the limit is {limit}")
    return value


def _flag(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ProtocolError(f"{name} must be true or false")
    return value


def _object(value: Any, name: str) -> Dict[str, Any]:
    if not isinstance(value, dict):
        raise ProtocolError(f"{name} must be an object")
    return value


def _workspace_record(value: Any) -> Dict[str, Any]:
    record = _object(value, "session_data.bobos")
    out: Dict[str, Any] = {}
    for key in ("branch", "base_commit", "path"):
        if record.get(key) is not None:
            out[key] = _text(record[key], f"session_data.bobos.{key}", PATH_LIMIT)
    repository = record.get("repository")
    if repository is not None:
        repository = _object(repository, "session_data.bobos.repository")
        out["repository"] = {"url": _text(repository.get("url"), "repository.url", PATH_LIMIT),
                             "ref": _text(repository.get("ref"), "repository.ref", NAME_LIMIT, optional=True)}
    elif "repository" in record:
        out["repository"] = None
    return out


def check_session_data(value: Any) -> Dict[str, Any]:
    data = _object(value, "session_data")
    out: Dict[str, Any] = {}
    # Every session key but the workspace record is text or None (None clears it on the host).
    # The sandbox's own usage totals are not kept: the server counts the limits.
    for key in SESSION_KEYS:
        if key in ("bobos", "bobos_usage") or key not in data:
            continue
        out[key] = None if data[key] is None else _text(data[key], f"session_data.{key}", PATH_LIMIT)
    if data.get("bobos") is not None:
        out["bobos"] = _workspace_record(data["bobos"])
    return out


def check_output(value: Any) -> Optional[Dict[str, Any]]:
    """The per-run output (CONTRACTS section 2), checked and with unknown fields dropped."""
    if value is None:
        return None
    output = _object(value, "output")
    out: Dict[str, Any] = {"stop_reason": _text(output.get("stop_reason"), "stop_reason", NAME_LIMIT, optional=True)}
    usage = _object(output.get("usage") or {}, "usage")
    # PROTOCOL.md: every usage field is a finite number of 0 or more (never null); the counts are integers.
    out["usage"] = {}
    for key in USAGE_FIELDS:
        if key in usage:
            value = _count(usage[key], f"usage.{key}", optional=False)
            if key in USAGE_COUNTS and not isinstance(value, int):
                raise ProtocolError(f"usage.{key} must be a whole number")
            out["usage"][key] = value
    workspace = _object(output.get("workspace") or {}, "workspace")
    checked: Dict[str, Any] = {}
    for key in ("branch", "base_commit", "head_commit"):
        if workspace.get(key) is not None:
            checked[key] = _text(workspace[key], f"workspace.{key}", PATH_LIMIT)
    if "changed_files" in workspace:
        files = workspace["changed_files"]
        if not isinstance(files, list) or len(files) > CHANGED_FILES_LIMIT:
            raise ProtocolError(f"workspace.changed_files must be a list of at most {CHANGED_FILES_LIMIT}")
        checked["changed_files"] = [
            {"path": _text(_object(f, "changed file").get("path"), "changed file path", PATH_LIMIT),
             "status": _text(f.get("status"), "changed file status", 2)} for f in files]
    if "patch" in workspace:
        checked["patch"] = _text(workspace["patch"], "workspace.patch", PATCH_LIMIT)
    if "patch_base64" in workspace:
        checked["patch_base64"] = _text(workspace["patch_base64"], "workspace.patch_base64", PATCH_BASE64_LIMIT)
    for key in ("patch_truncated", "changed_files_truncated"):
        if key in workspace:
            checked[key] = _flag(workspace[key], f"workspace.{key}")
    if "changed_files_total" in workspace:
        checked["changed_files_total"] = _count(workspace["changed_files_total"], "workspace.changed_files_total")
    out["workspace"] = checked
    if "warnings" in output:
        warnings = output["warnings"]
        if not isinstance(warnings, list) or len(warnings) > WARNINGS_LIMIT:
            raise ProtocolError(f"warnings must be a list of at most {WARNINGS_LIMIT}")
        out["warnings"] = [_text(w, "warning", 8192) for w in warnings]
    if "pushed" in output:
        out["pushed"] = _flag(output["pushed"], "pushed")
    return out


# Messages that only feed the session log. When one fails `check_report`, the host keeps a
# shortened copy (`salvage_report`) and the turn goes on. Every other message controls the turn
# (the result, approvals, usage, session data) and must pass the check as it is.
LOG_KINDS = (TEXT, PLAN, TOOL_CALL, TOOL_RESULT, MESSAGE, SUBAGENT)
CUT_MARK = " [cut by Bob OS]"


def _cut(value: Any, limit: int) -> Optional[str]:
    """Text within `limit`, shortened and marked if it was longer; None for anything but text."""
    if not isinstance(value, str):
        return None
    return value if len(value) <= limit else value[: limit - len(CUT_MARK)] + CUT_MARK


def _short_id(value: Any) -> str:
    """A tool call id within ID_LIMIT. A longer one becomes the same short digest in the call and
    in its result, so the two still pair in the log."""
    if isinstance(value, str) and len(value) <= ID_LIMIT:
        return value
    return "bobos-cut-" + hashlib.sha256(str(value).encode("utf-8", "replace")).hexdigest()[:32]


def salvage_report(message: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A log-only message (LOG_KINDS) that failed `check_report`, made to pass it: text cut at its
    limit, an id over the limit replaced by a digest, an input that cannot be shown replaced by a
    note. None when nothing usable is left (a plan, or text that is not text)."""
    kind = message.get("type")
    out: Dict[str, Any]
    try:
        link = _subagent(message.get("subagent"), at=kind != SUBAGENT)
    except ProtocolError:
        return None  # Without a valid link the event cannot be shown under its subagent.
    if kind in (TEXT, MESSAGE):
        text = _cut(message.get("text"), TEXT_LIMIT)
        if text is None:
            return None
        out = {"type": kind, "text": text}
        if kind == MESSAGE:
            out["subagent"] = link
    elif kind in (TOOL_CALL, TOOL_RESULT):
        out = {"type": kind, "tool_call_id": _short_id(message.get("tool_call_id")),
               "tool": _cut(message.get("tool"), NAME_LIMIT) or "unknown"}
        if kind == TOOL_CALL:
            try:
                out["input"] = _json(message.get("input"), "tool input", JSON_LIMIT)
            except ProtocolError as error:
                out["input"] = {"bobos_note": f"The input is not shown: {error}"}
        else:
            out["output"] = _cut(message.get("output"), TOOL_OUTPUT_LIMIT) or ""
            out["is_error"] = message.get("is_error") is True
        if link is not None:
            out["subagent"] = link
    else:
        return None
    try:
        return check_report(out)
    except ProtocolError:
        return None


MEMORY_REFUSED_LIMIT = _memory.MAX_STORES * _memory.REFUSED_PER_STORE
MEMORY_REASON_LIMIT = 1024


def check_memory_change(message: Dict[str, Any]) -> Dict[str, Any]:
    """A `memory_change`: a valid path and UTF-8 text of at most 100 KB, or null for a deleted file."""
    store_id = _text(message.get("store_id"), "memory_change.store_id", _memory.MAX_STORE_ID)
    problem = _memory.path_problem(message.get("path"))
    if problem:
        raise ProtocolError(f"memory_change: {problem}")
    content = message.get("content")
    if content is not None:
        try:
            _memory.check_content(content)
        except ValueError as error:
            raise ProtocolError(f"memory_change: {error}") from None
    return {"type": MEMORY_CHANGE, "store_id": store_id, "path": message["path"], "content": content}


def check_memory_notes(value: Any) -> Dict[str, List[Dict[str, Any]]]:
    """`result.memory`: `conflicts`, `refused` and `skipped`, each a bounded list."""
    notes = _object(value, "result.memory")

    def items(key: str, limit: int) -> List[Dict[str, Any]]:
        listed = notes.get(key, [])
        if not isinstance(listed, list) or len(listed) > limit:
            raise ProtocolError(f"memory.{key} must be a list of at most {limit}")
        return [_object(item, f"memory.{key} entry") for item in listed]

    conflicts = []
    for item in items("conflicts", _memory.CONFLICTS_LIMIT):
        problem = _memory.path_problem(item.get("path"))
        if problem:
            raise ProtocolError(f"memory.conflicts: {problem}")
        conflicts.append({"store_id": _text(item.get("store_id"), "memory store_id", _memory.MAX_STORE_ID),
                          "path": item["path"]})
    refused = []
    for item in items("refused", MEMORY_REFUSED_LIMIT):
        if item.get("reason") not in _memory.REASONS:
            raise ProtocolError(f"Unknown memory.refused reason {item.get('reason')!r}")
        # The path of a refused file can be anything Bob named it; it is only shown.
        refused.append({"store_id": _text(item.get("store_id"), "memory store_id", _memory.MAX_STORE_ID),
                        "path": _text(item.get("path"), "memory.refused path", PATH_LIMIT),
                        "reason": item["reason"]})
    skipped = [{"store_id": _text(item.get("store_id"), "memory store_id", _memory.MAX_STORE_ID),
                "reason": _text(item.get("reason"), "memory.skipped reason", MEMORY_REASON_LIMIT)}
               for item in items("skipped", _memory.MAX_STORES)]
    return {"conflicts": conflicts, "refused": refused, "skipped": skipped}


def _subagent(value: Any, *, at: bool) -> Optional[Dict[str, Any]]:
    """The `subagent` field: null, or `{"name", "call_id"}` (each text or null), and with `at`
    also `"at"` (ISO 8601 text or null)."""
    if value is None:
        return None
    link = _object(value, "subagent")
    checked = {"name": _text(link.get("name"), "subagent.name", NAME_LIMIT, optional=True),
               "call_id": _text(link.get("call_id"), "subagent.call_id", ID_LIMIT, optional=True)}
    if at:
        checked["at"] = _text(link.get("at"), "subagent.at", 64, optional=True)
    return checked


def _linked(message: Dict[str, Any], checked: Dict[str, Any]) -> Dict[str, Any]:
    """A tool call or result, with its `subagent` when a subagent made it."""
    link = _subagent(message.get("subagent"), at=True)
    if link is not None:
        checked["subagent"] = link
    return checked


def check_report(message: Dict[str, Any]) -> Dict[str, Any]:
    """A runner message as the host may use it: known fields only, checked. Raises ProtocolError."""
    kind = message.get("type")
    if kind == TEXT:
        return {"type": kind, "text": _text(message.get("text"), "text", TEXT_LIMIT)}
    if kind == PLAN:
        entries = message.get("entries")
        if not isinstance(entries, list) or len(entries) > PLAN_LIMIT:
            raise ProtocolError(f"plan.entries must be a list of at most {PLAN_LIMIT}")
        return {"type": kind, "entries": [
            {"content": _text(_object(e, "plan entry").get("content"), "plan entry", TEXT_LIMIT // 64),
             "status": _text(e.get("status"), "plan status", NAME_LIMIT)} for e in entries]}
    if kind == TOOL_CALL:
        return _linked(message, {"type": kind, "tool_call_id": _text(message.get("tool_call_id"), "tool_call_id", ID_LIMIT),
                                 "tool": _text(message.get("tool"), "tool", NAME_LIMIT),
                                 "input": _json(message.get("input"), "tool input", JSON_LIMIT)})
    if kind == TOOL_RESULT:
        return _linked(message, {"type": kind, "tool_call_id": _text(message.get("tool_call_id"), "tool_call_id", ID_LIMIT),
                                 "tool": _text(message.get("tool"), "tool", NAME_LIMIT),
                                 "output": _text(message.get("output"), "tool output", TOOL_OUTPUT_LIMIT),
                                 "is_error": _flag(message.get("is_error"), "is_error")})
    if kind == MESSAGE:
        link = _subagent(message.get("subagent"), at=True)
        if link is None:
            raise ProtocolError("message.subagent is missing")
        return {"type": kind, "text": _text(message.get("text"), "text", TEXT_LIMIT), "subagent": link}
    if kind == SUBAGENT:
        link = _subagent(message.get("subagent"), at=False)
        if link is None or link["call_id"] is None or link["name"] is None:
            raise ProtocolError("subagent.subagent needs a name and a call_id")
        stop = message.get("stop_reason")
        return {"type": kind, "subagent": link,
                "subagent_id": _text(message.get("subagent_id"), "subagent_id", NAME_LIMIT, optional=True),
                "stop_reason": _text(stop, "subagent stop_reason", NAME_LIMIT, optional=True),
                "is_error": _flag(message.get("is_error"), "subagent is_error"),
                "duration_ms": _count(message.get("duration_ms"), "subagent duration_ms"),
                "num_turns": _count(message.get("num_turns"), "subagent num_turns"),
                "num_tool_calls": _count(message.get("num_tool_calls"), "subagent num_tool_calls"),
                "cost": _count(message.get("cost"), "subagent cost")}
    if kind == USAGE:
        return {"type": kind, "cost": _count(message.get("cost"), "usage.cost", optional=False)}
    if kind == SESSION_DATA:
        return {"type": kind, "data": check_session_data(message.get("data"))}
    if kind == APPROVAL_REQUEST:
        checked = {"type": kind, "id": _text(message.get("id"), "approval id", ID_LIMIT),
                   "tool": _text(message.get("tool"), "tool", NAME_LIMIT),
                   "input": _json(message.get("input"), "approval input", JSON_LIMIT)}
        link = _subagent(message.get("subagent"), at=False)
        if link is not None:
            checked["subagent"] = link
        return checked
    if kind == RESULT:
        status = message.get("status")
        if status not in STATUSES:
            raise ProtocolError(f"Unknown result status {status!r}")
        checked = {"type": kind, "status": status,
                   "error": _text(message.get("error"), "result error", TEXT_LIMIT, optional=True),
                   "output": check_output(message.get("output")),
                   "session_data": check_session_data(message.get("session_data") or {})}
        if message.get("memory") is not None:
            checked["memory"] = check_memory_notes(message["memory"])
        return checked
    if kind == MEMORY_CHANGE:
        return check_memory_change(message)
    if kind == READY:
        return message
    raise ProtocolError(f"Unexpected message type {kind!r}")


def result(
    *, status: str, output: Optional[Dict[str, Any]], data: Dict[str, Any], error: Optional[str] = None,
    memory: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """The result. `memory` (`conflicts`, `refused`, `skipped`) only when the turn has memory stores."""
    if status not in STATUSES:
        raise ProtocolError(f"Unknown result status {status!r}")
    message = {
        "type": RESULT,
        "status": status,
        "error": error,
        "output": output,
        "session_data": {k: v for k, v in data.items() if k in SESSION_KEYS},
    }
    if memory is not None:
        message["memory"] = memory
    return message
