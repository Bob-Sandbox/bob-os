import { describe, expect, it } from "vitest";
import { Api } from "../src/lib/api";
import { SseParser, followEvents, type StreamStatus } from "../src/lib/sse";

const frame = (e: Record<string, unknown>) =>
  `${e.seq != null ? `id: ${e.seq}\n` : ""}event: ${e.type}\ndata: ${JSON.stringify(e)}\n\n`;

const ev = (seq: number | undefined, type: string, data: Record<string, unknown> = {}) => ({
  ...(seq != null ? { seq } : {}), session_id: "sesn_1", type, created_at: "2026-11-14T10:00:00Z", data,
});

function streamOf(chunks: string[], fail = false): ReadableStream<Uint8Array> {
  const enc = new TextEncoder();
  let i = 0;
  return new ReadableStream({
    pull(controller) {
      if (i < chunks.length) controller.enqueue(enc.encode(chunks[i++]));
      else if (fail) controller.error(new TypeError("network error"));
      else controller.close();
    },
  });
}

describe("SseParser", () => {
  it("parses messages split across chunks, with ids, comments and CRLF", () => {
    const p = new SseParser();
    expect(p.feed(": keepalive\n\nid: 3\nevent: agent.message\nda")).toEqual([]);
    expect(p.feed('ta: {"a":1}\r\n\r')).toEqual([]);
    expect(p.feed("\nevent: x\ndata: one\ndata: two\n\n")).toEqual([
      { id: "3", event: "agent.message", data: '{"a":1}' },
      { id: "3", event: "x", data: "one\ntwo" },
    ]);
  });

  it("uses 'message' when there is no event field and drops an unfinished message at the end", () => {
    const p = new SseParser();
    expect(p.feed("data:x\n\ndata: y")).toEqual([{ event: "message", data: "x" }]);
    expect(p.end()).toEqual([]);
  });
});

describe("followEvents", () => {
  it("sends the token, resumes after the last seq when the stream drops, and stops when the session ends", async () => {
    const calls: { url: string; auth?: string }[] = [];
    const bodies = [
      // first connection: two stored events and a delta, then the connection drops
      { body: streamOf([frame(ev(1, "user.message", { text: "hi" })), frame(ev(undefined, "agent.message_delta", { text: "He" })) + frame(ev(2, "agent.message", { text: "Hello" }))], true) },
      // second connection: replays seq 2 (must be skipped), then ends the session
      { body: streamOf([frame(ev(2, "agent.message", { text: "Hello" })), frame(ev(3, "session.state", { state: "ended", reason: "archived" }))]) },
    ];
    const fetcher = async (url: string, init?: RequestInit) => {
      if (!url.includes("/events/stream")) {
        return new Response(JSON.stringify({ id: "sesn_1", state: "running", last_seq: 2 }), { status: 200 });
      }
      calls.push({ url, auth: (init?.headers as Record<string, string>)?.Authorization });
      const next = bodies.shift();
      if (!next) throw new Error("no more connections expected");
      return new Response(next.body, { status: 200, headers: { "Content-Type": "text/event-stream" } });
    };
    const api = new Api("tok", "", fetcher);
    const got: string[] = [];
    const statuses: StreamStatus[] = [];
    const last = await followEvents(api, "sesn_1", {
      onEvent: (e) => got.push(`${e.seq ?? "-"}:${e.type}`),
      onStatus: (s) => statuses.push(s),
      signal: new AbortController().signal,
      sleep: async () => {},
    });
    expect(got).toEqual(["1:user.message", "-:agent.message_delta", "2:agent.message", "3:session.state"]);
    expect(last).toBe(3);
    expect(calls.map((c) => c.url)).toEqual([
      "/v1/sessions/sesn_1/events/stream?after=0",
      "/v1/sessions/sesn_1/events/stream?after=2",
    ]);
    expect(calls.every((c) => c.auth === "Bearer tok")).toBe(true);
    expect(statuses[0]).toBe("connecting");
    expect(statuses).toContain("reconnecting");
    expect(statuses.at(-1)).toBe("closed");
  });

  it("stops after a closed stream when the session has ended", async () => {
    let streams = 0;
    const fetcher = async (url: string) => {
      if (url.includes("/events/stream")) {
        streams++;
        return new Response(streamOf([frame(ev(1, "user.message", { text: "a" }))]), { status: 200 });
      }
      return new Response(JSON.stringify({ id: "sesn_1", state: "ended", last_seq: 1 }), { status: 200 });
    };
    const last = await followEvents(new Api("t", "", fetcher), "sesn_1", { onEvent: () => {}, signal: new AbortController().signal, sleep: async () => {} });
    expect(last).toBe(1);
    expect(streams).toBe(1);
  });

  it("reports a 404 as failed and does not retry", async () => {
    let n = 0;
    const fetcher = async () => {
      n++;
      return new Response(JSON.stringify({ error: { code: "not_found", message: "Session 'x' not found" } }), { status: 404 });
    };
    const statuses: [StreamStatus, string | undefined][] = [];
    await followEvents(new Api("t", "", fetcher), "x", {
      onEvent: () => {},
      onStatus: (s, err) => statuses.push([s, err?.message]),
      signal: new AbortController().signal,
      sleep: async () => {},
    });
    expect(n).toBe(1);
    expect(statuses).toContainEqual(["failed", "Session 'x' not found"]);
  });

  it("stops when the signal aborts", async () => {
    const ctrl = new AbortController();
    const fetcher = async (_url: string, init?: RequestInit) =>
      new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener("abort", () => reject(Object.assign(new Error("aborted"), { name: "AbortError" })));
      });
    const done = followEvents(new Api("t", "", fetcher), "s", { onEvent: () => {}, signal: ctrl.signal, sleep: async () => {} });
    ctrl.abort();
    await expect(done).resolves.toBe(0);
  });
});
