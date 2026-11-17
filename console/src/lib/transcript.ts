/**
 * Turn the session event log into a transcript: messages, tool calls joined with their results,
 * plans, approval requests with their answers, state changes, turn summaries and errors.
 * `agent.message_delta` events (stream only) build the live text of the message that Bob is
 * writing; the stored `agent.message` that follows replaces it.
 *
 * Deltas are not stored, so a stream that opens (or reopens) while Bob writes a message misses
 * its start. The server says so: after the stored events, each stream sends `stream.joined`
 * with `mid_message`. Only then is the live text marked as partial.
 */

import type { ChangedFile, SessionEvent, Usage } from "./api";

export interface PlanEntry {
  content: string;
  status: string;
}

export type Item =
  | { kind: "user"; key: string; text: string; at: string }
  | { kind: "agent"; key: string; text: string; at: string }
  | { kind: "tool"; key: string; callId: string; tool: string; input: unknown; output?: string; isError?: boolean; done: boolean; at: string;
      /** A `spawn_subagent` call: the subagent's own work. */
      sub?: SubagentGroup; doneAt?: string }
  | { kind: "plan"; key: string; entries: PlanEntry[]; at: string }
  | { kind: "approval"; key: string; approvalId: string; tool: string; input: unknown; decision?: string; at: string;
      /** A subagent's tool call asks; `name` or `callId` is empty when Bob OS cannot tell. */
      subagent?: { name: string; callId: string } }
  | { kind: "state"; key: string; state: string; reason: string | null; at: string }
  | { kind: "turn"; key: string; stopReason: string; usage: Usage; changedFiles: ChangedFile[]; branch?: string; at: string }
  | { kind: "error"; key: string; message: string; at: string }
  | { kind: "pushed"; key: string; refs: PushedRef[]; at: string }
  | { kind: "push_refused"; key: string; refs: string[]; reason: string; at: string }
  | { kind: "pull_request"; key: string; number: number | null; title: string; url: string; head: string; base: string; at: string }
  | { kind: "interrupt"; key: string; at: string }
  | { kind: "memory_updated"; key: string; store: string; created: string[]; updated: string[]; deleted: string[]; at: string }
  | { kind: "memory_refused"; key: string; store: string; path?: string; reason: string; at: string }
  | { kind: "memory_conflict"; key: string; store: string; path: string; at: string }
  | { kind: "fork"; key: string; direction: "from" | "to"; session: string; seq: number | null; at: string }
  | { kind: "agent_version"; key: string; from: number | null; to: number | null; at: string };

/**
 * The work of one of Bob's subagents, shown under its `spawn_subagent` call. Events carry
 * `data.subagent: {name, call_id, at}`. Bob reports some of them only when the turn ends, so
 * they are stored late; `items` are in the order Bob recorded them (`at`).
 */
export interface SubagentGroup {
  name: string;
  items: Item[];
  summary?: { stopReason: string; isError: boolean; durationMs: number | null; numTurns: number | null; numToolCalls: number | null; cost: number | null };
}

/** One ref of a push: `name` is `main` or `tag v1`; `compare` is GitHub's compare page of a new branch. */
export interface PushedRef {
  name: string;
  sha: string;
  created: boolean;
  deleted: boolean;
  compare?: string;
}

/** `main` for refs/heads/main, `tag v1` for refs/tags/v1, else the ref as it is. */
export function refName(ref: unknown): string {
  const r = typeof ref === "string" ? ref : "?";
  if (r.startsWith("refs/heads/")) return r.slice("refs/heads/".length);
  if (r.startsWith("refs/tags/")) return `tag ${r.slice("refs/tags/".length)}`;
  return r;
}

/** The GitHub compare page of a branch, or undefined for another host or a tag. */
export function compareLink(repository: unknown, ref: unknown): string | undefined {
  if (typeof repository !== "string" || typeof ref !== "string" || !ref.startsWith("refs/heads/")) return undefined;
  const m = /^https:\/\/github\.com\/([^/]+)\/([^/]+?)(?:\.git)?\/?$/.exec(repository);
  return m ? `https://github.com/${m[1]}/${m[2]}/compare/${ref.slice("refs/heads/".length)}` : undefined;
}

function pushedRefs(d: Record<string, unknown>): PushedRef[] {
  const refs = Array.isArray(d.refs) ? (d.refs as Record<string, unknown>[]) : [];
  return refs.map((r) => {
    const sha = typeof r?.new === "string" ? r.new : "";
    const deleted = /^0+$/.test(sha);
    const created = r?.created === true && !deleted;
    return { name: refName(r?.ref), sha: deleted ? "" : sha.slice(0, 7), created, deleted,
      compare: created ? compareLink(d.repository, r?.ref) : undefined };
  });
}

export interface Transcript {
  items: Item[];
  /** The text of the message Bob is writing now, from deltas. */
  live: string;
  /** The start of the live message is missing: it was written before the stream opened. */
  livePartial: boolean;
  /** The stream opened in the middle of a message, and no delta has come since. */
  joinedMidMessage?: boolean;
  plan: PlanEntry[] | null;
  lastSeq: number;
}

export const emptyTranscript: Transcript = { items: [], live: "", livePartial: false, plan: null, lastSeq: 0 };

const str = (v: unknown): string => (typeof v === "string" ? v : v == null ? "" : String(v));
const strings = (v: unknown): string[] => (Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : []);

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

type ToolItem = Extract<Item, { kind: "tool" }>;

const num = (v: unknown): number | null => (typeof v === "number" ? v : null);

function linkOf(d: Record<string, unknown>): { name: string; callId: string; at: string } | undefined {
  const s = d.subagent;
  if (!s || typeof s !== "object") return undefined;
  const o = s as Record<string, unknown>;
  return { name: str(o.name), callId: str(o.call_id), at: str(o.at) };
}

const time = (at: string): number => Date.parse(at) || 0;

/** One event of a subagent, applied to its group. */
function applySub(g: SubagentGroup, e: SessionEvent, key: string, at: string): SubagentGroup {
  const d = e.data ?? {};
  if (e.type === "subagent.completed") {
    return { ...g, summary: { stopReason: str(d.stop_reason), isError: d.is_error === true, durationMs: num(d.duration_ms),
      numTurns: num(d.num_turns), numToolCalls: num(d.num_tool_calls), cost: num(d.cost) } };
  }
  if (e.type === "agent.tool_result") {
    const callId = str(d.tool_call_id);
    const items = replaceLast(g.items, (i): i is ToolItem => i.kind === "tool" && i.callId === callId && !i.done,
      (i) => ({ ...i, output: str(d.output), isError: Boolean(d.is_error), done: true }));
    if (items) return { ...g, items };
  }
  const inner = applyOne({ ...emptyTranscript, items: [] }, { ...e, created_at: at, data: { ...d, subagent: undefined } }).items[0];
  if (!inner) return g;
  // In the order Bob recorded them: some come only when the turn ends.
  const items = [...g.items, { ...inner, key }].map((item, n) => ({ item, n }))
    .sort((a, b) => time(a.item.at) - time(b.item.at) || a.n - b.n).map((x) => x.item);
  return { ...g, items };
}

export function applyEvent(t: Transcript, e: SessionEvent): Transcript {
  const next = applyOne(t, e);
  if (next.live === "") next.livePartial = false;
  return next;
}

function applyOne(t: Transcript, e: SessionEvent): Transcript {
  const d = e.data ?? {};
  const at = e.created_at;
  const key = e.seq != null ? `e${e.seq}` : `x${t.items.length}`;
  const lastSeq = typeof e.seq === "number" ? Math.max(t.lastSeq, e.seq) : t.lastSeq;
  const push = (item: Item, extra: Partial<Transcript> = {}): Transcript => ({ ...t, items: [...t.items, item], lastSeq, ...extra });

  const link = linkOf(d);
  if (link && e.type !== "approval.requested") {
    // A subagent's work goes under its spawn_subagent call. Without that call in view, it is shown on its own.
    const items = replaceLast(t.items, (i): i is ToolItem => i.kind === "tool" && i.callId === link.callId && !!i.sub,
      (i) => ({ ...i, sub: applySub(i.sub!, e, key, link.at || at) }));
    if (items) return { ...t, items, lastSeq };
  }

  switch (e.type) {
    case "stream.joined":
      return { ...t, joinedMidMessage: d.mid_message === true };
    case "agent.message_delta": {
      if (!t.joinedMidMessage) return { ...t, live: t.live + str(d.text) };
      // The first delta after a stream joined mid-message: the text before it is missing.
      const live = `${t.live ? `${t.live} ` : ""}… ${str(d.text)}`;
      return { ...t, live, livePartial: true, joinedMidMessage: false };
    }
    case "agent.message":
      return push({ kind: "agent", key, text: str(d.text), at }, link ? {} : { live: "" });
    case "user.message":
      return push({ kind: "user", key, text: str(d.text), at });
    case "user.interrupt":
      return push({ kind: "interrupt", key, at });
    case "agent.tool_call": {
      const tool = str(d.tool) || "tool";
      const input = (d.input ?? {}) as Record<string, unknown>;
      const sub = tool === "spawn_subagent" && !link ? { name: str(input.name) || "general", items: [] } : undefined;
      return push({ kind: "tool", key, callId: str(d.tool_call_id), tool, input: d.input, done: false, at, ...(sub ? { sub } : {}) },
        link ? {} : { live: "" });
    }
    case "agent.tool_result": {
      const callId = str(d.tool_call_id);
      const items = replaceLast(
        t.items,
        (i): i is Extract<Item, { kind: "tool" }> => i.kind === "tool" && i.callId === callId && !i.done,
        (i) => ({ ...i, output: str(d.output), isError: Boolean(d.is_error), done: true, doneAt: at }),
      );
      if (items) return { ...t, items, lastSeq, live: "" };
      return push({ kind: "tool", key, callId, tool: str(d.tool) || "tool", input: undefined, output: str(d.output), isError: Boolean(d.is_error), done: true, at }, { live: "" });
    }
    case "agent.plan": {
      const entries = Array.isArray(d.entries) ? (d.entries as PlanEntry[]).map((x) => ({ content: str(x?.content), status: str(x?.status) || "pending" })) : [];
      return push({ kind: "plan", key, entries, at }, { plan: entries, live: "" });
    }
    case "approval.requested":
      return push({ kind: "approval", key, approvalId: str(d.approval_id), tool: str(d.tool) || "tool", input: d.input, at,
        ...(link ? { subagent: { name: link.name, callId: link.callId } } : {}) }, { live: "" });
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
      // A subagent whose spawn call has no result when the turn ends (an interrupt) is not running any more.
      t = { ...t, items: t.items.map((i) => (i.kind === "tool" && i.sub && !i.done
        ? { ...i, done: true, isError: true, doneAt: at, output: "The turn ended before the subagent did." } : i)) };
      return push({ kind: "turn", key, stopReason: str(d.stop_reason), usage: (d.usage ?? {}) as Usage, changedFiles: ws.changed_files ?? [], branch: ws.branch, at }, { live: "" });
    }
    case "session.error":
      return push({ kind: "error", key, message: str(d.message) || "The turn failed.", at }, { live: "" });
    case "repository.pushed":
      return push({ kind: "pushed", key, refs: pushedRefs(d), at });
    case "repository.push_refused":
      return push({ kind: "push_refused", key, refs: pushedRefs(d).map((r) => r.name), reason: str(d.reason), at });
    case "repository.pull_request":
      return push({ kind: "pull_request", key, number: typeof d.number === "number" ? d.number : null, title: str(d.title),
        url: str(d.url), head: str(d.head), base: str(d.base), at });
    case "memory.updated":
      return push({ kind: "memory_updated", key, store: str(d.store), created: strings(d.created), updated: strings(d.updated), deleted: strings(d.deleted), at });
    case "memory.refused":
      return push({ kind: "memory_refused", key, store: str(d.store), ...(typeof d.path === "string" ? { path: d.path } : {}), reason: str(d.reason), at });
    case "memory.conflict":
      return push({ kind: "memory_conflict", key, store: str(d.store), path: str(d.path), at });
    case "session.forked":
    case "session.forked_to": {
      const from = e.type === "session.forked";
      return push({ kind: "fork", key, direction: from ? "from" : "to", session: str(from ? d.from_session : d.to_session),
        seq: typeof d.from_seq === "number" ? d.from_seq : null, at });
    }
    case "session.agent_version":
      return push({ kind: "agent_version", key, from: typeof d.from === "number" ? d.from : null,
        to: typeof d.to === "number" ? d.to : null, at });
    default:
      return { ...t, lastSeq };
  }
}

const REFUSALS: Record<string, string> = {
  read_only: "the store is attached read only, or it is archived",
  store_full: "the store is full (2,000 memories or 20 MB)",
  "not a regular file": "it is not a regular file",
  "larger than 100 KB": "it is larger than 100 KB",
  "not UTF-8 text": "it is not UTF-8 text",
  "invalid path": "its path is not a valid memory path",
};

/** Why Bob OS did not save a memory change, in words. */
export function refusalText(reason: string): string {
  return REFUSALS[reason] ?? reason;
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
  restarted: "The session was restarted",
  archived: "The session is archived",
};

export function reasonText(reason: string | null | undefined): string {
  return reason ? REASONS[reason] ?? reason : "";
}
