/**
 * Read the session event stream with fetch. EventSource cannot send an Authorization header,
 * so the console reads the server-sent events itself, and resumes with `?after=<seq>` after
 * a drop.
 */

import { ApiError, enc, errorFromResponse, type Api, type SessionEvent } from "./api";

export interface SseMessage {
  id?: string;
  event: string;
  data: string;
}

/** An incremental parser for the text/event-stream format. Feed it chunks; it returns whole messages. */
export class SseParser {
  private buffer = "";
  private data: string[] = [];
  private event = "";
  private id: string | undefined;

  feed(chunk: string): SseMessage[] {
    this.buffer += chunk;
    const out: SseMessage[] = [];
    for (;;) {
      const match = /\r\n|\r|\n/.exec(this.buffer);
      if (!match) break;
      // A lone \r at the end may be the first half of \r\n: wait for more.
      if (match[0] === "\r" && match.index === this.buffer.length - 1) break;
      const line = this.buffer.slice(0, match.index);
      this.buffer = this.buffer.slice(match.index + match[0].length);
      const message = this.line(line);
      if (message) out.push(message);
    }
    return out;
  }

  /** The end of the stream: a message without its blank line is dropped, as the standard says. */
  end(): SseMessage[] {
    this.buffer = "";
    this.data = [];
    this.event = "";
    return [];
  }

  private line(line: string): SseMessage | undefined {
    if (line === "") {
      if (this.data.length === 0) {
        this.event = "";
        return undefined;
      }
      const message: SseMessage = { event: this.event || "message", data: this.data.join("\n") };
      if (this.id !== undefined) message.id = this.id;
      this.data = [];
      this.event = "";
      return message;
    }
    if (line.startsWith(":")) return undefined; // a comment, such as the keepalive
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "data") this.data.push(value);
    else if (field === "event") this.event = value;
    else if (field === "id" && !value.includes("\0")) this.id = value;
    return undefined;
  }
}

export type StreamStatus = "connecting" | "live" | "reconnecting" | "closed" | "failed";

export interface FollowOptions {
  /** Start after this seq (0 replays the whole log). */
  after?: number;
  onEvent: (event: SessionEvent) => void;
  onStatus?: (status: StreamStatus, error?: ApiError) => void;
  signal: AbortSignal;
  /** Wait before a reconnect, by attempt number. */
  backoffMs?: (attempt: number) => number;
  sleep?: (ms: number, signal: AbortSignal) => Promise<void>;
}

function defaultSleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener("abort", () => {
      clearTimeout(timer);
      resolve();
    }, { once: true });
  });
}

/**
 * Follow a session's events until the session ends or the signal aborts. Stored events carry
 * `seq`; after a drop the stream resumes after the last seq seen, so no event is shown twice.
 * Returns the last seq seen.
 */
export async function followEvents(api: Api, sessionId: string, opts: FollowOptions): Promise<number> {
  const sleep = opts.sleep ?? defaultSleep;
  const backoff = opts.backoffMs ?? ((n: number) => Math.min(1000 * 2 ** n, 15000));
  let last = opts.after ?? 0;
  let ended = false;
  let attempt = 0;
  const decoder = new TextDecoder();

  while (!opts.signal.aborted && !ended) {
    opts.onStatus?.(attempt === 0 ? "connecting" : "reconnecting");
    let res: Response;
    try {
      res = await api.raw(`/v1/sessions/${enc(sessionId)}/events/stream`, { after: last }, {
        signal: opts.signal,
        headers: { Accept: "text/event-stream" },
      });
    } catch (err) {
      if (opts.signal.aborted) break;
      opts.onStatus?.("reconnecting", err instanceof ApiError ? err : undefined);
      await sleep(backoff(attempt++), opts.signal);
      continue;
    }
    if (!res.ok) {
      const text = await res.text().catch(() => "");
      let data: unknown;
      try {
        data = JSON.parse(text);
      } catch {
        data = undefined;
      }
      const error = errorFromResponse(res.status, data, text);
      if (res.status >= 400 && res.status < 500 && res.status !== 408 && res.status !== 429) {
        opts.onStatus?.("failed", error);
        return last;
      }
      opts.onStatus?.("reconnecting", error);
      await sleep(backoff(attempt++), opts.signal);
      continue;
    }
    if (!res.body) {
      opts.onStatus?.("failed", new ApiError("The browser cannot read the event stream.", 0, "no_stream"));
      return last;
    }
    opts.onStatus?.("live");
    const parser = new SseParser();
    const reader = res.body.getReader();
    let gotData = false;
    try {
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        for (const message of parser.feed(decoder.decode(value, { stream: true }))) {
          let event: SessionEvent;
          try {
            event = JSON.parse(message.data) as SessionEvent;
          } catch {
            continue;
          }
          gotData = true;
          if (typeof event.seq === "number") {
            if (event.seq <= last) continue; // seen before a reconnect
            last = event.seq;
          }
          opts.onEvent(event);
          if (event.type === "session.state" && (event.data as { state?: string }).state === "ended") ended = true;
        }
      }
    } catch (err) {
      if (opts.signal.aborted) break;
      void err; // a dropped connection: reconnect below
    } finally {
      parser.end();
      reader.releaseLock?.();
    }
    if (ended || opts.signal.aborted) break;
    // The server closes the stream of an ended session after its backlog. Ask the session
    // whether it ended before an endless reconnect.
    try {
      const session = await api.session(sessionId);
      if (session.state === "ended" && last >= session.last_seq) {
        ended = true;
        break;
      }
    } catch {
      // unknown: try the stream again
    }
    opts.onStatus?.("reconnecting");
    await sleep(backoff(gotData ? 0 : attempt), opts.signal);
    attempt = gotData ? 1 : attempt + 1;
  }
  opts.onStatus?.("closed");
  return last;
}
