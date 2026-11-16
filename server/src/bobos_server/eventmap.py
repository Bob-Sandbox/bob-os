"""Map Agno run events of one turn to Bob OS events (CONTRACTS section 3, Events)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

MAX_TOOL_OUTPUT = 16 * 1024
# The git proxy's events (CONTRACTS section 3, Events).
GIT_EVENTS = ("repository.pushed", "repository.push_refused", "repository.pull_request")
# The fields of `subagent.completed` besides `subagent` (CONTRACTS section 3, Events).
SUBAGENT_RESULT_FIELDS = ("subagent_id", "stop_reason", "is_error", "duration_ms", "num_turns", "num_tool_calls", "cost")


@dataclass
class Out:
    """One translated item. `stored` items go to the event log; others go to live streams only."""

    type: str
    data: dict[str, Any]
    stored: bool = True


@dataclass
class Outcome:
    """How a turn ended, from its terminal RunOutput."""

    status: str  # completed | cancelled | error | paused
    stop_reason: str | None
    content: str
    error: str | None = None
    result: dict[str, Any] | None = None


def _get(event: Any, name: str, default: Any = None) -> Any:
    if isinstance(event, dict):
        return event.get(name, default)
    return getattr(event, name, default)


def _plain(value: Any) -> Any:
    try:
        return json.loads(json.dumps(value, default=str))
    except (TypeError, ValueError):
        return str(value)


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, default=str, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)


def _cut(text: str, limit: int = MAX_TOOL_OUTPUT) -> str:
    raw = text.encode()
    if len(raw) <= limit:
        return text
    return raw[:limit].decode(errors="ignore") + "\n[output cut at 16 KB]"


def run_result(run: Any) -> dict[str, Any] | None:
    """The runtime's per-run output (CONTRACTS section 2, Per-run output)."""
    try:
        from bobos_agent import run_result as helper  # type: ignore

        return helper(run)
    except ImportError:
        pass
    metadata = _get(run, "metadata") or {}
    native = ((metadata.get("sandbox") or {}).get("native_metadata") or {}).get("bobos")
    if isinstance(native, dict):
        return native
    top = metadata.get("bobos")
    if isinstance(top, dict) and ("stop_reason" in top or "workspace" in top):
        return top
    return None


@dataclass
class Translator:
    """Stateful per turn: text chunks are collected into one `agent.message` at each boundary."""

    buffer: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)
    tools: dict[str, str] = field(default_factory=dict)
    # Applied to tool output before it is cut to 16 KB, so a secret never straddles the cut.
    redact: Any = None
    # The turn's run id: approval ids are derived from it.
    run_id: str = ""

    def _flush(self) -> list[Out]:
        text = "".join(self.buffer)
        self.buffer.clear()
        if not text.strip():
            return []
        self.messages.append(text)
        return [Out("agent.message", {"text": text})]

    def feed(self, event: Any) -> list[Out]:
        name = _get(event, "event")
        if name == "RunContent":
            content = _get(event, "content")
            if isinstance(content, str) and content:
                self.buffer.append(content)
                return [Out("agent.message_delta", {"text": content}, stored=False)]
            return []
        if name == "ToolCallStarted":
            tool = _get(event, "tool")
            call_id = str(_get(tool, "tool_call_id") or "")
            tool_name = str(_get(tool, "tool_name") or "tool")
            self.tools[call_id] = tool_name
            return self._flush() + [Out("agent.tool_call", {
                "tool_call_id": call_id, "tool": tool_name, "input": _plain(_get(tool, "tool_args") or {}),
            })]
        if name == "ToolCallCompleted":
            tool = _get(event, "tool")
            call_id = str(_get(tool, "tool_call_id") or "")
            result = _get(tool, "result")
            if result is None:
                result = _get(event, "content")
            return self._flush() + [Out("agent.tool_result", {
                "tool_call_id": call_id,
                "tool": str(_get(tool, "tool_name") or self.tools.get(call_id) or "tool"),
                "output": _cut(_text(self.redact(result) if self.redact else result)),
                "is_error": bool(_get(tool, "tool_call_error")),
            })]
        if name == "CustomEvent":
            # Live events carry `.name`/`.entries`; after Agno re-serializes them only `.metadata` is left.
            meta = _get(event, "metadata") if isinstance(_get(event, "metadata"), dict) else {}
            custom = _get(event, "name") or meta.get("name")
            entries = _get(event, "entries") if _get(event, "entries") is not None else meta.get("entries")
            if custom == "bob_plan" or (custom is None and isinstance(entries, list)):
                plan = [{"content": str(_get(e, "content") or ""), "status": str(_get(e, "status") or "pending")}
                        for e in entries or []]
                return self._flush() + [Out("agent.plan", {"entries": plan})]
            # What the turn's git proxy did (bobos_sandbox.agent.GitEvent).
            if custom == "bobos_git" and meta.get("type") in GIT_EVENTS and isinstance(meta.get("data"), dict):
                return self._flush() + [Out(meta["type"], _plain(meta["data"]))]
            # The work of one of Bob's subagents (bobos_agent.agent.BobSubagentEvent).
            if custom == "bob_subagent" and isinstance(meta.get("event"), dict):
                return self._flush() + self._subagent(meta["event"])
            return []
        if name == "RunPaused":
            approval = approval_from_paused(event, self.run_id or str(_get(event, "run_id") or ""))
            if approval is None:
                return self._flush()
            data = {"approval_id": approval["id"], "tool_call_id": approval["tool_call_id"],
                    "tool": approval["tool"], "input": approval["input"]}
            if approval.get("subagent"):
                data["subagent"] = approval["subagent"]
            return self._flush() + [Out("approval.requested", data)]
        return []

    def _subagent(self, event: dict[str, Any]) -> list[Out]:
        """A subagent's turn event as Bob OS events with `data.subagent`. Never the session's answer."""
        link = event.get("subagent")
        if not isinstance(link, dict):
            return []
        link = {k: _plain(link.get(k)) for k in ("name", "call_id", "at") if k in link}
        kind = event.get("type")
        if kind == "message":
            text = _text(event.get("text"))
            return [Out("agent.message", {"text": text, "subagent": link})] if text.strip() else []
        if kind == "tool_call":
            call_id = str(event.get("tool_call_id") or "")
            tool = str(event.get("tool") or "tool")
            self.tools[call_id] = tool
            return [Out("agent.tool_call", {"tool_call_id": call_id, "tool": tool,
                                            "input": _plain(event.get("input") or {}), "subagent": link})]
        if kind == "tool_result":
            call_id = str(event.get("tool_call_id") or "")
            result = event.get("output")
            return [Out("agent.tool_result", {
                "tool_call_id": call_id,
                "tool": str(event.get("tool") or self.tools.get(call_id) or "tool"),
                "output": _cut(_text(self.redact(result) if self.redact else result)),
                "is_error": bool(event.get("is_error")),
                "subagent": link,
            })]
        if kind == "subagent":
            data = {"subagent": link, **{k: _plain(event.get(k)) for k in SUBAGENT_RESULT_FIELDS}}
            outs = [Out("subagent.completed", data)]
            if data.get("is_error"):
                why = f" ({data['stop_reason']})" if data.get("stop_reason") else ""
                outs.append(Out("session.error", {"message": f"The subagent {link.get('name')} failed{why}",
                                                  "subagent": link}))
            return outs
        return []

    def finish(self, run: Any) -> tuple[list[Out], Outcome]:
        outs = self._flush()
        status = str(getattr(_get(run, "status"), "value", _get(run, "status")) or "").upper()
        content = _text(_get(run, "content"))
        result = run_result(run)
        if status == "COMPLETED" and not self.messages and content.strip():
            self.messages.append(content)
            outs.append(Out("agent.message", {"text": content}))
        answer = self.messages[-1] if self.messages else content
        stop = (result or {}).get("stop_reason")
        if status == "COMPLETED":
            return outs, Outcome("completed", stop or "end_turn", answer, result=result)
        if status == "CANCELLED":
            return outs, Outcome("cancelled", stop or "cancelled", answer, result=result)
        return outs, Outcome("error", stop, answer, error=content or f"Run ended with status {status or 'unknown'}",
                             result=result)


def approval_id(run_id: str, tool_call_id: str) -> str:
    """A short id that the server makes for an approval request.

    A model's tool call id can be hundreds of characters of base64 with '/', '+' and '=', so it
    never goes into a URL. The id is derived from the run and the tool call, so it stays the same
    when a turn is reattached after a restart.
    """
    return "apr_" + hashlib.sha256(f"{run_id}\x00{tool_call_id}".encode()).hexdigest()[:16]


def approval_from_paused(event: Any, run_id: str = "") -> dict[str, Any] | None:
    """The approval request a RunPaused event carries: {id, tool_call_id, tool, input}."""
    request = _get(event, "external_agent_request") or {}
    call_id = _get(request, "tool_call_id")
    tools = list(_get(event, "tools") or [])
    for requirement in _get(event, "requirements") or []:
        execution = _get(requirement, "tool_execution")
        if execution is not None:
            tools.append(execution)
    chosen = None
    for tool in tools:
        if call_id is None or _get(tool, "tool_call_id") == call_id:
            if call_id is None and not _get(tool, "requires_confirmation"):
                continue
            chosen = tool
            break
    if chosen is None and call_id is None:
        return None
    tool_call_id = str(call_id or _get(chosen, "tool_call_id"))
    approval = {
        "id": approval_id(run_id, tool_call_id),
        "tool_call_id": tool_call_id,
        "tool": str(_get(chosen, "tool_name") or _get(request, "tool_name") or "tool"),
        "input": _plain(_get(chosen, "tool_args") if chosen is not None else _get(request, "tool_args")) or {},
    }
    # A subagent's tool call: the runtime names the subagent in the request (`{"name", "call_id"}`).
    native = _get(request, "native")
    link = _get(native, "subagent") if native is not None else None
    if isinstance(link, dict):
        approval["subagent"] = {"name": _plain(link.get("name")), "call_id": _plain(link.get("call_id"))}
    return approval
