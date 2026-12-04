/**
 * Translate Bob OS session events into ACP `session/update` notifications (SPEC.md, "The ACP
 * surface"). Only the update forms of ACP v1 that every client knows are used: message chunks,
 * `plan`, `tool_call` and `tool_call_update`. An event that has no ACP form comes back as
 * `extension`, for the `_bobos/event` notification.
 */
import type { SessionUpdate, ToolCall, ToolKind } from "@agentclientprotocol/sdk";
import type { SessionEvent } from "./events.js";
import { toolSummary } from "./render.js";

export type Translated = { update: SessionUpdate } | { extension: SessionEvent };

/** What the translation remembers between the events of one session. */
export interface TranslateState {
  /** Text sent from `agent.message_delta` since the last stored `agent.message`. */
  streamed: string;
  /** Tool calls already announced with `tool_call`. */
  tools: Set<string>;
}

export function newTranslateState(): TranslateState {
  return { streamed: "", tools: new Set() };
}

const KINDS: Record<string, ToolKind> = {
  read_file: "read",
  write_file: "edit",
  write_to_file: "edit",
  apply_diff: "edit",
  insert_content: "edit",
  search_and_replace: "edit",
  execute_command: "execute",
  list_files: "search",
  search_files: "search",
  codebase_search: "search",
};

export function toolCall(id: string, tool: string, input: unknown, status: "pending" | "in_progress"): ToolCall & { sessionUpdate: "tool_call" } {
  return {
    sessionUpdate: "tool_call",
    toolCallId: id,
    title: `${tool} ${toolSummary(tool, input)}`.trim(),
    kind: KINDS[tool] ?? "other",
    status,
    rawInput: input,
  };
}

function text(t: unknown): { type: "text"; text: string } {
  return { type: "text", text: String(t ?? "") };
}

/**
 * The ACP form of one event. `replay` is true for a stored log (session/load): it has no
 * deltas, and its user messages are sent back. In a live turn the client knows its own prompt,
 * so `user.message` is not sent, and the stored `agent.message` that repeats the streamed
 * deltas is left out.
 */
export function translate(ev: SessionEvent, state: TranslateState, replay: boolean): Translated[] {
  const d = ev.data ?? {};
  switch (ev.type) {
    case "agent.message_delta": {
      const t = String(d.text ?? "");
      if (!t) return [];
      state.streamed += t;
      return [{ update: { sessionUpdate: "agent_message_chunk", content: text(t) } }];
    }
    case "agent.message": {
      const streamed = state.streamed;
      state.streamed = "";
      if (streamed && String(d.text ?? "").trim() === streamed.trim()) return [];
      return [{ update: { sessionUpdate: "agent_message_chunk", content: text(d.text) } }];
    }
    case "user.message":
      return replay ? [{ update: { sessionUpdate: "user_message_chunk", content: text(d.text) } }] : [];
    case "agent.plan": {
      const entries = (Array.isArray(d.entries) ? d.entries : []) as { content?: string; status?: string }[];
      return [
        {
          update: {
            sessionUpdate: "plan",
            entries: entries.map((e) => ({
              content: String(e.content ?? ""),
              priority: "medium",
              status: e.status === "completed" || e.status === "in_progress" ? e.status : "pending",
            })),
          },
        },
      ];
    }
    case "approval.requested":
    case "agent.tool_call": {
      const id = String(d.tool_call_id ?? d.approval_id ?? "");
      const status = ev.type === "approval.requested" ? "pending" : "in_progress";
      const out: Translated[] = [];
      if (state.tools.has(id)) {
        out.push({ update: { sessionUpdate: "tool_call_update", toolCallId: id, status } });
      } else {
        state.tools.add(id);
        out.push({ update: toolCall(id, String(d.tool ?? "tool"), d.input, status) });
      }
      // The approval itself (its id, for a client that answers it elsewhere) has no ACP form.
      if (ev.type === "approval.requested") out.push({ extension: ev });
      return out;
    }
    case "agent.tool_result": {
      const output = typeof d.output === "string" ? d.output : JSON.stringify(d.output ?? "");
      return [
        {
          update: {
            sessionUpdate: "tool_call_update",
            toolCallId: String(d.tool_call_id ?? ""),
            status: d.is_error ? "failed" : "completed",
            rawOutput: d.output,
            content: output ? [{ type: "content", content: text(output) }] : [],
          },
        },
      ];
    }
    case "user.approval":
      // A denied tool call does not run; nothing else would end it.
      if (d.decision === "deny" && d.tool_call_id && state.tools.has(String(d.tool_call_id))) {
        return [{ update: { sessionUpdate: "tool_call_update", toolCallId: String(d.tool_call_id), status: "failed" } }, { extension: ev }];
      }
      return [{ extension: ev }];
    case "session.state":
      // A new turn starts a new message.
      if (d.state === "running") state.streamed = "";
      return [{ extension: ev }];
    case "stream.joined": // stream only: says whether the stream opened in the middle of a message
      return [];
    default:
      return [{ extension: ev }];
  }
}
