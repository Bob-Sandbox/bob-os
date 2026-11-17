import { ApiClient, ApiError, enc, errorFromResponse, unreachable } from "./api.js";

export interface SessionEvent {
  seq?: number | null;
  session_id?: string;
  type: string;
  created_at?: string;
  data: Record<string, any>;
}

export interface Session {
  id: string;
  title?: string | null;
  agent: string;
  agent_version?: number;
  environment?: string;
  repository?: { url: string; ref?: string | null; push?: string } | null;
  state: "running" | "idle" | "ended";
  reason?: string | null;
  pending_approvals?: { id: string; tool: string; input: unknown; subagent?: { name?: string | null; call_id?: string | null } | null }[];
  memory_stores?: { store: string; access: string; instructions?: string | null }[];
  /** The session this one was forked from, and the last event of that session at the fork. */
  forked_from?: { session: string; seq: number } | null;
  turns?: number;
  usage?: { total_cost?: number };
  created_at?: string;
  updated_at?: string;
  last_seq?: number;
}

/** Read stored events after `after`, page by page. */
export async function fetchEvents(
  client: ApiClient,
  id: string,
  after = 0,
  limit?: number,
): Promise<{ events: SessionEvent[]; last_seq: number }> {
  const all: SessionEvent[] = [];
  let cursor = after;
  let lastSeq = after;
  for (;;) {
    const page = await client.get<{ events: SessionEvent[]; last_seq: number }>(
      `/v1/sessions/${enc(id)}/events`,
      { after: cursor, limit: limit ?? 500 },
    );
    const events = page.events ?? [];
    all.push(...events);
    if (typeof page.last_seq === "number") lastSeq = Math.max(lastSeq, page.last_seq);
    const maxSeq = events.reduce((m, e) => Math.max(m, e.seq ?? 0), cursor);
    if (limit !== undefined || events.length === 0 || maxSeq <= cursor) break;
    cursor = maxSeq;
    if (cursor >= lastSeq) break;
  }
  return { events: all, last_seq: lastSeq };
}

export interface SseMessage {
  id?: string;
  event?: string;
  data: string;
}

/** Parse a text/event-stream body into messages. */
export async function* parseSse(
  body: AsyncIterable<Uint8Array>,
): AsyncGenerator<SseMessage> {
  const decoder = new TextDecoder();
  let buffer = "";
  let msg: { id?: string; event?: string; data: string[] } = { data: [] };
  for await (const chunk of body) {
    buffer += decoder.decode(chunk, { stream: true });
    let nl: number;
    while ((nl = buffer.search(/\r?\n/)) >= 0) {
      const line = buffer.slice(0, nl);
      buffer = buffer.slice(nl + (buffer[nl] === "\r" ? 2 : 1));
      if (line === "") {
        if (msg.data.length > 0) {
          yield { id: msg.id, event: msg.event, data: msg.data.join("\n") };
        }
        msg = { data: [] };
        continue;
      }
      if (line.startsWith(":")) continue;
      const colon = line.indexOf(":");
      const field = colon < 0 ? line : line.slice(0, colon);
      let value = colon < 0 ? "" : line.slice(colon + 1);
      if (value.startsWith(" ")) value = value.slice(1);
      if (field === "data") msg.data.push(value);
      else if (field === "id") msg.id = value;
      else if (field === "event") msg.event = value;
    }
  }
}

/** Turn an SSE message into an event. `id:` is the seq when the data has none. */
export function toEvent(m: SseMessage): SessionEvent | undefined {
  let data: any;
  try {
    data = JSON.parse(m.data);
  } catch {
    return undefined;
  }
  if (!data || typeof data !== "object") return undefined;
  const ev: SessionEvent =
    typeof data.type === "string" && "data" in data
      ? data
      : { type: m.event ?? "message", data };
  if ((ev.seq === undefined || ev.seq === null) && m.id && /^\d+$/.test(m.id)) {
    // Deltas are not stored; their id is not a new seq. Only stored types get one.
    if (ev.type !== "agent.message_delta") ev.seq = Number(m.id);
  }
  return ev;
}

export interface FollowOptions {
  after: number;
  onEvent: (ev: SessionEvent) => void | Promise<void>;
  signal?: AbortSignal;
  /** Called when the stream dropped and the CLI connects again. */
  onReconnect?: (after: number, err?: unknown) => void;
  /** Stop when this returns true (checked after each event). */
  until?: (ev: SessionEvent) => boolean;
  reconnectDelayMs?: number;
}

/**
 * Follow the live stream from `after`. If the stream drops while the session
 * is not ended, connect again from the last seq that was seen.
 * Returns the last seq.
 */
export async function followEvents(
  client: ApiClient,
  id: string,
  opts: FollowOptions,
): Promise<number> {
  let lastSeq = opts.after;
  let delay = opts.reconnectDelayMs ?? 500;
  for (;;) {
    if (opts.signal?.aborted) return lastSeq;
    let error: unknown;
    try {
      let res: Response;
      try {
        res = await fetch(client.url(`/v1/sessions/${enc(id)}/events/stream`, { after: lastSeq }), {
          headers: client.headers({ Accept: "text/event-stream" }),
          signal: opts.signal,
        });
      } catch (err) {
        if (opts.signal?.aborted) return lastSeq;
        throw unreachable(client.target.url, err);
      }
      if (!res.ok) {
        const text = await res.text();
        let data: unknown;
        try {
          data = JSON.parse(text);
        } catch {
          data = undefined;
        }
        const e = errorFromResponse(res.status, data, text);
        // A 4xx will not get better by trying again.
        if (res.status < 500) throw Object.assign(e, { fatal: true });
        throw e;
      }
      if (!res.body) throw new Error("The event stream has no body.");
      for await (const m of parseSse(res.body as unknown as AsyncIterable<Uint8Array>)) {
        const ev = toEvent(m);
        if (!ev) continue;
        if (typeof ev.seq === "number") {
          if (ev.seq <= lastSeq) continue;
          lastSeq = ev.seq;
        }
        delay = opts.reconnectDelayMs ?? 500;
        await opts.onEvent(ev);
        if (opts.until?.(ev)) return lastSeq;
      }
    } catch (err) {
      if (opts.signal?.aborted) return lastSeq;
      if ((err as { fatal?: boolean }).fatal) throw err;
      error = err;
    }
    if (opts.signal?.aborted) return lastSeq;
    // The stream ended. It stays open while the session is not ended, so check.
    try {
      const s = await client.get<Session>(`/v1/sessions/${enc(id)}`);
      if (s.state === "ended") {
        // Pick up anything stored after the last event we saw.
        const rest = await fetchEvents(client, id, lastSeq);
        for (const ev of rest.events) {
          if (typeof ev.seq === "number" && ev.seq <= lastSeq) continue;
          if (typeof ev.seq === "number") lastSeq = ev.seq;
          await opts.onEvent(ev);
        }
        return lastSeq;
      }
    } catch (err) {
      if (err instanceof ApiError && err.status >= 400 && err.status < 500) throw err;
      error = err;
    }
    opts.onReconnect?.(lastSeq, error);
    await sleep(delay, opts.signal);
    delay = Math.min(delay * 2, 5000);
  }
}

export function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((res) => {
    const t = setTimeout(res, ms);
    signal?.addEventListener("abort", () => {
      clearTimeout(t);
      res();
    });
  });
}
