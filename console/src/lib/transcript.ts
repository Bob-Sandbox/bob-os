/**
 * Turn the session event log into a transcript: messages, tool calls joined with their results,
 * plans, approval requests with their answers, state changes, turn summaries and errors.
 * `agent.message_delta` events (stream only) build the live text of the message that Bob is
 * writing; the stored `agent.message` that follows replaces it.
 *
 * Deltas are not stored, so a stream that opens (or reopens) while Bob writes a message misses
 * its start. The stream code sends a `stream.connect` event (not from the server) at each
 * connection; when the first delta after it follows only stored events from before the
 * connection, the live text is marked as partial.
 */

import type { ChangedFile, SessionEvent, Usage } from "./api";

export interface PlanEntry {
  content: string;
  status: string;
}

export type Item =
  | { kind: "user"; key: string; text: string; at: string }
  | { kind: "agent"; key: string; text: string; at: string }
  | { kind: "tool"; key: string; callId: string; tool: string; input: unknown; output?: string; isError?: boolean; done: boolean; at: string }
  | { kind: "plan"; key: string; entries: PlanEntry[]; at: string }
  | { kind: "approval"; key: string; approvalId: string; tool: string; input: unknown; decision?: string; at: string }
  | { kind: "state"; key: string; state: string; reason: string | null; at: string }
  | { kind: "turn"; key: string; stopReason: string; usage: Usage; changedFiles: ChangedFile[]; branch?: string; at: string }
  | { kind: "error"; key: string; message: string; at: string }
  | { kind: "interrupt"; key: string; at: string };

export interface Transcript {
  items: Item[];
  /** The text of the message Bob is writing now, from deltas. */
  live: string;
  /** The start of the live message may be missing: it was written before the stream opened. */
  livePartial: boolean;
  /** When the stream opened, until the first delta after it. */
  connectedAt?: string;
  /** The time of the newest stored event. */
  lastStoredAt?: string;
  plan: PlanEntry[] | null;
  lastSeq: number;
}

export const emptyTranscript: Transcript = { items: [], live: "", livePartial: false, plan: null, lastSeq: 0 };

const str = (v: unknown): string => (typeof v === "string" ? v : v == null ? "" : String(v));

function replaceLast<T extends Item>(items: Item[], match: (i: Item) => i is T, update: (i: T) => T): Item[] | undefined {
  for (let n = items.length - 1; n >= 0; n--) {
    const item = items[n];
    if (match(item)) {
      const copy = items.slice();
      copy[n] = update(item);
      return copy;
    }
  }
  return undefined;
}

export function applyEvent(t: Transcript, e: SessionEvent): Transcript {
  const next = applyOne(t, e);
  if (e.seq != null && e.created_at) next.lastStoredAt = e.created_at;
  if (next.live === "") next.livePartial = false;
  return next;
}

const time = (iso: string | undefined) => (iso ? Date.parse(iso) : NaN);

function applyOne(t: Transcript, e: SessionEvent): Transcript {
  const d = e.data ?? {};
  const at = e.created_at;
  const key = e.seq != null ? `e${e.seq}` : `x${t.items.length}`;
  const lastSeq = typeof e.seq === "number" ? Math.max(t.lastSeq, e.seq) : t.lastSeq;
  const push = (item: Item, extra: Partial<Transcript> = {}): Transcript => ({ ...t, items: [...t.items, item], lastSeq, ...extra });

  switch (e.type) {
    case "stream.connect":
      return { ...t, connectedAt: at };
    case "agent.message_delta": {
      if (t.connectedAt === undefined) return { ...t, live: t.live + str(d.text) };
      // The first delta since the stream opened: did the message start before that?
      const before = !(time(t.lastStoredAt) >= time(t.connectedAt));
      const live = before ? `${t.live ? `${t.live} ` : ""}… ${str(d.text)}` : t.live + str(d.text);
      return { ...t, live, livePartial: t.livePartial || before, connectedAt: undefined };
    }
    case "agent.message":
      return push({ kind: "agent", key, text: str(d.text), at }, { live: "" });
    case "user.message":
      return push({ kind: "user", key, text: str(d.text), at });
    case "user.interrupt":
      return push({ kind: "interrupt", key, at });
    case "agent.tool_call":
      return push({ kind: "tool", key, callId: str(d.tool_call_id), tool: str(d.tool) || "tool", input: d.input, done: false, at }, { live: "" });
    case "agent.tool_result": {
      const callId = str(d.tool_call_id);
      const items = replaceLast(
        t.items,
        (i): i is Extract<Item, { kind: "tool" }> => i.kind === "tool" && i.callId === callId && !i.done,
        (i) => ({ ...i, output: str(d.output), isError: Boolean(d.is_error), done: true }),
      );
      if (items) return { ...t, items, lastSeq, live: "" };
      return push({ kind: "tool", key, callId, tool: str(d.tool) || "tool", input: undefined, output: str(d.output), isError: Boolean(d.is_error), done: true, at }, { live: "" });
    }
    case "agent.plan": {
      const entries = Array.isArray(d.entries) ? (d.entries as PlanEntry[]).map((x) => ({ content: str(x?.content), status: str(x?.status) || "pending" })) : [];
      return push({ kind: "plan", key, entries, at }, { plan: entries, live: "" });
    }
    case "approval.requested":
      return push({ kind: "approval", key, approvalId: str(d.approval_id), tool: str(d.tool) || "tool", input: d.input, at }, { live: "" });
    case "user.approval": {
      const id = str(d.approval_id);
      const items = replaceLast(
        t.items,
        (i): i is Extract<Item, { kind: "approval" }> => i.kind === "approval" && i.approvalId === id,
        (i) => ({ ...i, decision: str(d.decision) }),
      );
      return { ...t, items: items ?? t.items, lastSeq };
    }
    case "session.state":
      return push({ kind: "state", key, state: str(d.state), reason: (d.reason as string | null) ?? null, at },
        d.state === "running" ? {} : { live: "" });
    case "turn.completed": {
      const ws = (d.workspace ?? {}) as { branch?: string; changed_files?: ChangedFile[] };
      return push({ kind: "turn", key, stopReason: str(d.stop_reason), usage: (d.usage ?? {}) as Usage, changedFiles: ws.changed_files ?? [], branch: ws.branch, at }, { live: "" });
    }
    case "session.error":
      return push({ kind: "error", key, message: str(d.message) || "The turn failed.", at }, { live: "" });
    default:
      return { ...t, lastSeq };
  }
}

export function buildTranscript(events: SessionEvent[]): Transcript {
  return events.reduce(applyEvent, emptyTranscript);
}

/** A one-line summary of a tool call's input, such as the command or the path. */
export function toolSummary(input: unknown): string {
  if (input == null) return "";
  if (typeof input === "string") return input;
  if (typeof input !== "object") return String(input);
  const o = input as Record<string, unknown>;
  for (const k of ["command", "path", "file_path", "pattern", "query", "url", "message", "description"]) {
    if (typeof o[k] === "string" && o[k]) return o[k] as string;
  }
  const s = JSON.stringify(input);
  return s === "{}" ? "" : s;
}

const REASONS: Record<string, string> = {
  end_turn: "Bob completed its turn",
  awaiting_approval: "Waiting for an approval",
  limit: "A limit of the agent was reached",
  interrupted: "The turn was interrupted",
  error: "The turn failed",
  archived: "The session is archived",
};

export function reasonText(reason: string | null | undefined): string {
  return reason ? REASONS[reason] ?? reason : "";
}
