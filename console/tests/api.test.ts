import { describe, expect, it } from "vitest";
import { Api, ApiError } from "../src/lib/api";
import { tokenFromHash } from "../src/lib/auth";

type Call = { url: string; init?: RequestInit };

function fake(status: number, body: unknown, calls: Call[] = []) {
  return async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    return new Response(body === undefined ? null : typeof body === "string" ? body : JSON.stringify(body), { status });
  };
}

describe("Api", () => {
  it("sends the bearer token and JSON, and encodes ids and queries", async () => {
    const calls: Call[] = [];
    const api = new Api("tok", "", fake(200, { id: "s" }, calls));
    await api.decide("sesn 1", "apr_/+=", "allow");
    await api.sessions({ agent: "a b", state: undefined, limit: 5 });
    expect(calls[0].url).toBe("/v1/sessions/sesn%201/approvals/apr_%2F%2B%3D");
    expect(calls[0].init?.method).toBe("POST");
    expect((calls[0].init?.headers as Record<string, string>).Authorization).toBe("Bearer tok");
    expect((calls[0].init?.headers as Record<string, string>)["Content-Type"]).toBe("application/json");
    expect(calls[0].init?.body).toBe('{"decision":"allow"}');
    expect(calls[1].url).toBe("/v1/sessions?agent=a+b&limit=5");
  });

  it("puts dry_run in the query of apply", async () => {
    const calls: Call[] = [];
    await new Api("t", "", fake(200, { id: "a" }, calls)).applyAgent({ manifest: { name: "a" }, instructions: "x", files: {} }, true);
    expect(calls[0].url).toBe("/v1/agents/apply?dry_run=true");
  });

  it("turns the API error shape into an ApiError with code and message", async () => {
    const api = new Api("t", "", fake(409, { error: { code: "session_busy", message: "The session is running" } }));
    const err = await api.sendMessage("s", "hi").catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 409, code: "session_busy", message: "The session is running" });
  });

  it("reads FastAPI detail errors and plain text errors", async () => {
    const a = await new Api("t", "", fake(422, { detail: [{ msg: "bad" }] })).agents().catch((e) => e);
    expect(a.message).toBe('[{"msg":"bad"}]');
    const b = await new Api("t", "", fake(502, "Bad gateway")).agents().catch((e) => e);
    expect(b).toMatchObject({ status: 502, code: "http_502", message: "Bad gateway" });
  });

  it("calls onUnauthorized on 401", async () => {
    const api = new Api("wrong", "", fake(401, { error: { code: "unauthorized", message: "Missing or wrong bearer token" } }));
    let called = 0;
    api.onUnauthorized = () => called++;
    await expect(api.agents()).rejects.toMatchObject({ code: "unauthorized" });
    expect(called).toBe(1);
  });

  it("reports an unreachable server as an ApiError", async () => {
    const api = new Api("t", "", async () => {
      throw new TypeError("Failed to fetch");
    });
    await expect(api.health()).rejects.toMatchObject({ code: "unreachable" });
  });

  it("sends X-Bobos-Project only when a project is chosen, also on the event stream", async () => {
    const calls: Call[] = [];
    const api = new Api("t", "", fake(200, { sessions: [] }, calls));
    await api.sessions({ mine: true });
    api.project = "payments";
    await api.sessions();
    await api.raw("/v1/sessions/s/events/stream");
    const h = (i: number) => calls[i].init?.headers as Record<string, string>;
    expect(calls[0].url).toBe("/v1/sessions?mine=true");
    expect(h(0)["X-Bobos-Project"]).toBeUndefined();
    expect(h(1)["X-Bobos-Project"]).toBe("payments");
    expect(h(2)["X-Bobos-Project"]).toBe("payments");
  });

  it("shows a 403 as an error and does not sign out", async () => {
    const api = new Api("t", "", fake(403, { error: { code: "forbidden", message: "Only an admin can set project secrets." } }));
    let called = 0;
    api.onUnauthorized = () => called++;
    await expect(api.setSecret("X", "v")).rejects.toMatchObject({ status: 403, code: "forbidden", message: "Only an admin can set project secrets." });
    expect(called).toBe(0);
  });

  it("calls the member secrets and keys routes", async () => {
    const calls: Call[] = [];
    const api = new Api("t", "", fake(200, { secrets: [], keys: [] }, calls));
    await api.setMySecret("BOB_API_KEY", "v");
    await api.keys();
    await api.createKey("dana", "member");
    expect(calls.map((c) => `${c.init?.method} ${c.url}`)).toEqual(["PUT /v1/me/secrets/BOB_API_KEY", "GET /v1/keys", "POST /v1/keys"]);
    expect(calls[2].init?.body).toBe('{"name":"dana","role":"member"}');
  });

  it("joins project and member secrets, and reads an older server without member secrets", async () => {
    const both = new Api("t", "", async (url) => new Response(JSON.stringify({ secrets: [{ name: url.includes("/me/") ? "MINE" : "PROJ", updated_at: "" }] }), { status: 200 }));
    expect((await both.usableSecrets()).map((s) => s.name)).toEqual(["PROJ", "MINE"]);
    const old = new Api("t", "", async (url) => (url.includes("/me/") ? new Response('{"detail":"Not Found"}', { status: 404 }) : new Response('{"secrets":[{"name":"PROJ","updated_at":""}]}', { status: 200 })));
    expect((await old.usableSecrets()).map((s) => s.name)).toEqual(["PROJ"]);
  });

  it("returns undefined for 204", async () => {
    await expect(new Api("t", "", fake(204, undefined)).deleteSecret("X")).resolves.toBeUndefined();
  });

  it("deletes a session with DELETE and accepts a 204 with no body", async () => {
    const calls: Call[] = [];
    await expect(new Api("t", "", fake(204, undefined, calls)).deleteSession("sesn 1")).resolves.toBeUndefined();
    expect(calls[0].url).toBe("/v1/sessions/sesn%201");
    expect(calls[0].init?.method).toBe("DELETE");
    expect(calls[0].init?.body).toBeUndefined();
  });

  it("turns a failed session delete into an ApiError", async () => {
    const api = new Api("t", "", fake(409, { error: { code: "session_busy", message: "The turn is still stopping" } }));
    await expect(api.deleteSession("s")).rejects.toMatchObject({ status: 409, code: "session_busy", message: "The turn is still stopping" });
  });
});

describe("tokenFromHash", () => {
  it("reads the token from the fragment", () => {
    expect(tokenFromHash("#token=bobos_abc-DEF_1")).toBe("bobos_abc-DEF_1");
    expect(tokenFromHash("#token=a%2Bb")).toBe("a+b");
    expect(tokenFromHash("#other=1")).toBeUndefined();
    expect(tokenFromHash("")).toBeUndefined();
  });
});
