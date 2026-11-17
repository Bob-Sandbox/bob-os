/**
 * Runs with input, keys and retries, and the wait for the end of a turn (docs/API.md 3.2 to 3.7
 * and 3.11). The loops with long pauses run in this process with a fake clock; the commands run
 * as a subprocess against the mock server.
 */
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { ApiClient, ApiError } from "../src/lib/api.js";
import { parseDuration, settleRun, startRun, type Clock, type Run } from "../src/lib/runs.js";
import { runCli, tempHome } from "./helpers.js";
import { startMockServer, type MockServer } from "./mock-server.js";

const EXAMPLES = resolve(import.meta.dirname, "..", "..", "examples");
const json = (s: string) => JSON.parse(s);

function fakeClock(): { clock: Clock; sleeps: number[] } {
  let t = 0;
  const sleeps: number[] = [];
  return { sleeps, clock: { now: () => t, sleep: async (ms) => void (sleeps.push(ms), (t += ms)) } };
}

/** A client of the mock whose automatic retries record their pauses instead of waiting. */
function client(mock: MockServer): { c: ApiClient; delays: number[] } {
  const c = new ApiClient({ url: mock.url, token: mock.token });
  const delays: number[] = [];
  c.sleep = async (ms) => void delays.push(ms);
  return { c, delays };
}

/** An agent and a deployment without a schedule, applied straight through the API. */
async function deploy(mock: MockServer, name: string, message = "Do it."): Promise<void> {
  const c = new ApiClient({ url: mock.url, token: mock.token });
  await c.post("/v1/agents/apply", { manifest: { name: "hello" }, instructions: "Hi", files: {} });
  await c.post("/v1/deployments/apply", { name, agent: "hello", schedule: null, message });
}

const posts = (mock: MockServer, name: string) => mock.requests.filter((q) => q.method === "POST" && q.path === `/v1/deployments/${name}/runs`);

describe("automatic retries", () => {
  let mock: MockServer;
  beforeAll(async () => {
    mock = await startMockServer();
    await deploy(mock, "auto");
  });
  afterAll(() => mock.close());

  const keyed = (c: ApiClient, key: string) =>
    c.request<Run>("POST", "/v1/deployments/auto/runs", { body: { input: { n: 1 } }, headers: { "Idempotency-Key": key }, retry: true });

  it("tries a keyed POST again after a 503 and a lost connection, with the same key and input", async () => {
    const { c, delays } = client(mock);
    mock.faults.push({ method: "POST", path: /\/runs$/, status: 503 }, { method: "POST", path: /\/runs$/, drop: true });
    const before = posts(mock, "auto").length;
    const run = await keyed(c, "k-retry");
    expect(run.status).toBe("started");
    const sent = posts(mock, "auto").slice(before);
    expect(sent).toHaveLength(3);
    expect(sent.map((q) => q.headers["idempotency-key"])).toEqual(["k-retry", "k-retry", "k-retry"]);
    expect(sent.map((q) => q.body)).toEqual([{ input: { n: 1 } }, { input: { n: 1 } }, { input: { n: 1 } }]);
    expect(delays).toEqual([1000, 2000]);
  });

  it("tries a GET again after a lost connection, and waits as Retry-After says", async () => {
    const { c, delays } = client(mock);
    const run = await keyed(c, "k-get");
    mock.faults.push({ method: "GET", path: /\/runs\/drun_/, drop: true }, { method: "GET", path: /\/runs\/drun_/, status: 429, retryAfter: "3" });
    const read = await c.request<Run>("GET", `/v1/deployments/auto/runs/${run.id}`, { retry: true });
    expect(read.id).toBe(run.id);
    expect(delays).toEqual([1000, 3000]);
  });

  it("waits at most 60 seconds, whatever Retry-After asks", async () => {
    const { c, delays } = client(mock);
    const run = await keyed(c, "k-cap");
    const inAnHour = new Date(Date.now() + 3_600_000).toUTCString();
    mock.faults.push(
      { method: "GET", path: /\/runs\/drun_/, status: 503, retryAfter: "3600" },
      { method: "GET", path: /\/runs\/drun_/, status: 429, retryAfter: inAnHour },
    );
    const read = await c.request<Run>("GET", `/v1/deployments/auto/runs/${run.id}`, { retry: true });
    expect(read.id).toBe(run.id);
    expect(delays).toEqual([60_000, 60_000]);
  });

  it("stops after 4 more tries", async () => {
    const { c, delays } = client(mock);
    for (let i = 0; i < 5; i++) mock.faults.push({ method: "GET", path: /\/runs\/drun_/, status: 502 });
    const before = mock.requests.length;
    const e = (await c.request("GET", "/v1/deployments/auto/runs/drun_1", { retry: true }).catch((x) => x)) as ApiError;
    expect(e).toBeInstanceOf(ApiError);
    expect(e.status).toBe(502);
    expect(e.exitCode).toBe(2);
    expect(mock.requests.length - before).toBe(5);
    expect(delays).toEqual([1000, 2000, 4000, 8000]);
  });

  it("never tries a 500 again, nor a call without the retry option", async () => {
    const { c, delays } = client(mock);
    mock.faults.push({ method: "POST", path: /\/runs$/, status: 500 });
    let before = posts(mock, "auto").length;
    expect((await keyed(c, "k-500").catch((x) => x)).status).toBe(500);
    expect(posts(mock, "auto").length - before).toBe(1);
    mock.faults.push({ method: "POST", path: /\/run$/, status: 503 });
    before = mock.requests.length;
    expect((await c.post("/v1/deployments/auto/run").catch((x: ApiError) => x) as ApiError).status).toBe(503);
    expect(mock.requests.length - before).toBe(1);
    expect(delays).toEqual([]);
  });
});

describe("startRun and --retry", () => {
  let mock: MockServer;
  beforeAll(async () => {
    mock = await startMockServer();
    await deploy(mock, "retry");
  });
  afterAll(() => mock.close());

  const busy = { code: "too_many_sandboxes", message: "All sandboxes are busy." };

  it("sends a retryable failure again with the same key and input, 15 s then doubled", async () => {
    const { c } = client(mock);
    const { clock, sleeps } = fakeClock();
    mock.runErrors.push(busy, busy);
    const before = posts(mock, "retry").length;
    const run = await startRun(c, "retry", { input: { issue: 7 }, key: "gh-1", retryMs: 30 * 60_000, clock });
    expect(run.status).toBe("started");
    const sent = posts(mock, "retry").slice(before);
    expect(sent.map((q) => q.headers["idempotency-key"])).toEqual(["gh-1", "gh-1", "gh-1"]);
    expect(sent.map((q) => q.body)).toEqual(Array(3).fill({ input: { issue: 7 } }));
    expect(sleeps).toEqual([15_000, 30_000]);
  });

  it("does not send a failure that is not retryable again", async () => {
    const { c } = client(mock);
    const { clock, sleeps } = fakeClock();
    mock.runErrors.push({ code: "missing_bob_api_key", message: "No BOB_API_KEY." });
    const before = posts(mock, "retry").length;
    const run = await startRun(c, "retry", { key: "gh-2", retryMs: 30 * 60_000, clock });
    expect(run).toMatchObject({ status: "failed", error: { code: "missing_bob_api_key", retryable: false } });
    expect(posts(mock, "retry").length - before).toBe(1);
    expect(sleeps).toEqual([]);
  });

  it("stops when the next try would start after the duration, and returns the last run", async () => {
    const { c } = client(mock);
    const { clock, sleeps } = fakeClock();
    mock.runErrors.push(busy, busy, busy, busy);
    const run = await startRun(c, "retry", { key: "gh-3", retryMs: 60_000, clock });
    expect(run).toMatchObject({ status: "failed", error: { retryable: true } });
    // Tries at 0, 15 and 45 seconds; the next one would be at 105 seconds.
    expect(sleeps).toEqual([15_000, 30_000]);
    mock.runErrors.length = 0;
  });

  it("without --retry, returns a retryable failure at once", async () => {
    const { c } = client(mock);
    const { clock, sleeps } = fakeClock();
    mock.runErrors.push(busy);
    expect((await startRun(c, "retry", { key: "gh-4", clock })).status).toBe("failed");
    expect(sleeps).toEqual([]);
  });

  it("reads a starting replay every 2 seconds until it started", async () => {
    const { c } = client(mock);
    const { clock, sleeps } = fakeClock();
    mock.startingReads = 3;
    const first = await c.request<Run>("POST", "/v1/deployments/retry/runs", { body: {}, headers: { "Idempotency-Key": "gh-5" } });
    expect(first.status).toBe("starting");
    const run = await startRun(c, "retry", { key: "gh-5", clock });
    expect(run).toMatchObject({ id: first.id, status: "started" });
    expect(run.session_id).toBeTruthy();
    expect(sleeps).toEqual([2000, 2000, 2000]);
    // The replay said so, and made no second run.
    const replay = await fetch(`${mock.url}/v1/deployments/retry/runs`, {
      method: "POST", headers: { Authorization: `Bearer ${mock.token}`, "Idempotency-Key": "gh-5", "Content-Type": "application/json" }, body: "{}",
    });
    expect(replay.headers.get("idempotent-replayed")).toBe("true");
    expect((await replay.json()).id).toBe(first.id);
  });

  it("stops reading a starting run after 3 minutes", async () => {
    const { c } = client(mock);
    const { clock, sleeps } = fakeClock();
    mock.startingReads = 1000;
    const first = await c.request<Run>("POST", "/v1/deployments/retry/runs", { body: {}, headers: { "Idempotency-Key": "gh-6" } });
    const run = await settleRun(c, "retry", first, clock);
    expect(run.status).toBe("starting");
    expect(sleeps).toHaveLength(90);
  });
});

describe("parseDuration", () => {
  it("reads seconds, minutes and hours, and refuses anything else", () => {
    expect(parseDuration("30s", "--timeout")).toBe(30_000);
    expect(parseDuration("15m", "--timeout")).toBe(900_000);
    expect(parseDuration("2h", "--timeout")).toBe(7_200_000);
    for (const bad of ["30", "1.5h", "2d", "-1m", ""]) expect(() => parseDuration(bad, "--retry")).toThrow(/Invalid --retry/);
  });
});

describe("commands", () => {
  let mock: MockServer;
  let env: Record<string, string>;
  const cli = (args: string[], opts: { input?: string } = {}) => runCli(args, { input: opts.input, env });

  beforeAll(async () => {
    mock = await startMockServer();
    env = { BOBOS_HOME: tempHome(), BOBOS_API_URL: mock.url, BOBOS_API_TOKEN: mock.token };
    await runCli(["secrets", "set", "BOB_API_KEY"], { input: "k\n", env });
    await runCli(["apply", join(EXAMPLES, "hello"), "--yes"], { env });
    const dir = mkdtempSync(join(tmpdir(), "bobos-runs-"));
    // Outside a `deployments` folder: a deployment by its `schedule` key, also when it is null.
    writeFileSync(join(dir, "on-demand.md"), "---\nname: on-demand\nagent: hello\nschedule: null\n---\nSay hello.");
    writeFileSync(join(dir, "opens-pr.md"), "---\nname: opens-pr\nagent: hello\nschedule: null\n---\nOpen a pull request.");
    writeFileSync(join(dir, "input.json"), '{"issue": {"number": 12, "title": "Fix it"}}');
    env.DIR = dir;
    for (const f of ["on-demand.md", "opens-pr.md"]) expect((await cli(["apply", join(dir, f), "--yes"])).code).toBe(0);
  });
  afterAll(() => mock.close());

  const last = (method: string, re: RegExp) => mock.requests.filter((q) => q.method === method && re.test(q.path)).at(-1)!;

  it("calls .../run without the new options, and .../runs with any of them", async () => {
    let r = await cli(["deployments", "run", "on-demand"]);
    expect(r.code).toBe(0);
    expect(last("POST", /\/deployments\/on-demand\/runs?$/).path).toBe("/v1/deployments/on-demand/run");
    r = await cli(["deployments", "run", "on-demand", "--input", '{"a": 1}']);
    expect(r.code).toBe(0);
    let q = last("POST", /\/deployments\/on-demand\/runs?$/);
    expect(q.path).toBe("/v1/deployments/on-demand/runs");
    expect(q.body).toEqual({ input: { a: 1 } });
    expect(q.headers["idempotency-key"]).toMatch(/^cli-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/);
    expect(json(r.stdout)).toMatchObject({ status: "started", triggered_by: { name: "installation" } });
    r = await cli(["deployments", "run", "on-demand", "--idempotency-key", "nightly-2026-11-16"]);
    q = last("POST", /\/deployments\/on-demand\/runs?$/);
    expect([q.path, q.headers["idempotency-key"], q.body]).toEqual(["/v1/deployments/on-demand/runs", "nightly-2026-11-16", {}]);
    // The same key and input again: the same run, no second session.
    const again = await cli(["deployments", "run", "on-demand", "--idempotency-key", "nightly-2026-11-16"]);
    expect(json(again.stdout).id).toBe(json(r.stdout).id);
    // --wait alone also uses the call with a key, so that a retry cannot start a second session.
    r = await cli(["deployments", "run", "on-demand", "--wait"]);
    expect(r.code).toBe(0);
    q = last("POST", /\/deployments\/on-demand\/runs?$/);
    expect(q.path).toBe("/v1/deployments/on-demand/runs");
    expect(q.headers["idempotency-key"]).toMatch(/^cli-/);
    expect(q.body).toEqual({});
  });

  it("reads the input from a file and from standard input", async () => {
    let r = await cli(["deployments", "run", "on-demand", "--input-file", join(env.DIR, "input.json")]);
    expect(r.code).toBe(0);
    expect(last("POST", /\/runs$/).body).toEqual({ input: { issue: { number: 12, title: "Fix it" } } });
    r = await cli(["deployments", "run", "on-demand", "--input-file", "-"], { input: '{"from": "stdin"}' });
    expect(r.code).toBe(0);
    expect(last("POST", /\/runs$/).body).toEqual({ input: { from: "stdin" } });
    // The input is in the session's first message, in its own block.
    const s = json((await cli(["sessions", "events", json(r.stdout).session_id])).stdout).events[0];
    expect(s.data.text).toMatch(/^Say hello\.\n\nInput for this run \(from admin installation\)[^\n]*\n```json\n\{\n  "from": "stdin"\n\}\n```$/);
  });

  it("refuses input that is not a JSON object before any call", async () => {
    const before = mock.requests.length;
    for (const bad of ["[1]", "null", "3", '"text"', "{"]) {
      const r = await cli(["deployments", "run", "on-demand", "--input", bad]);
      expect(r.code, bad).toBe(1);
      expect(r.stderr).toMatch(/--input (must be a JSON object|is not valid JSON)/);
    }
    let r = await cli(["deployments", "run", "on-demand", "--input-file", "-"], { input: "not json" });
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/The input from standard input is not valid JSON/);
    r = await cli(["deployments", "run", "on-demand", "--input-file", "-"], { input: "[]" });
    expect(r.code).toBe(1);
    r = await cli(["deployments", "run", "on-demand", "--input", "{}", "--input-file", "-"], { input: "{}" });
    expect(r.stderr).toMatch(/not both/);
    r = await cli(["deployments", "run", "on-demand", "--timeout", "1m"]);
    expect(r.stderr).toMatch(/--timeout needs --wait/);
    r = await cli(["deployments", "run", "on-demand", "--retry", "soon"]);
    expect(r.stderr).toMatch(/Invalid --retry soon/);
    expect(mock.requests.length).toBe(before);
  });

  it("refuses a bad idempotency key before any call, not as a lost connection", async () => {
    const before = mock.requests.length;
    for (const bad of ["ключ", "has space", "k".repeat(256), ""]) {
      const r = await cli(["deployments", "run", "on-demand", "--idempotency-key", bad]);
      expect(r.code, bad).toBe(1);
      expect(r.stderr).toMatch(/Invalid --idempotency-key: use 1 to 255 characters of A-Z, a-z, 0-9 and \. _ : \/ # @ \+ = -/);
      expect(r.stderr).not.toMatch(/Cannot reach/);
    }
    expect(mock.requests.length).toBe(before);
    // At the limits: accepted.
    for (const good of ["k".repeat(255), "A-z.0_9:/#@+="]) {
      const r = await cli(["deployments", "run", "on-demand", "--idempotency-key", good]);
      expect(r.code, good).toBe(0);
      expect(last("POST", /\/runs$/).headers["idempotency-key"]).toBe(good);
    }
  });

  it("exits 1 with the run when it did not start; with --wait the run and wait null", async () => {
    mock.runErrors.push({ code: "missing_bob_api_key", message: "No BOB_API_KEY." });
    let r = await cli(["deployments", "run", "on-demand", "--input", "{}", "--retry", "10m"]);
    expect(r.code).toBe(1);
    expect(json(r.stdout)).toMatchObject({ status: "failed", error: { code: "missing_bob_api_key", retryable: false } });
    mock.runErrors.push({ code: "missing_bob_api_key", message: "No BOB_API_KEY." });
    r = await cli(["deployments", "run", "on-demand", "--wait", "-o", "table"]);
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/The run failed: No BOB_API_KEY\. \(missing_bob_api_key\)/);
    mock.runErrors.push({ code: "missing_bob_api_key", message: "No BOB_API_KEY." });
    r = await cli(["deployments", "run", "on-demand", "--wait"]);
    expect(r.code).toBe(1);
    expect(json(r.stdout)).toMatchObject({ run: { status: "failed" }, wait: null });
  });

  it("tries a keyed run again after a 503, but never a run without a key, nor a 500", async () => {
    mock.faults.push({ method: "POST", path: /\/on-demand\/runs$/, status: 503 });
    let before = mock.requests.length;
    let r = await cli(["deployments", "run", "on-demand", "--idempotency-key", "k503"]);
    expect(r.code).toBe(0);
    expect(mock.requests.slice(before).filter((q) => q.method === "POST").map((q) => q.headers["idempotency-key"])).toEqual(["k503", "k503"]);
    mock.faults.push({ method: "POST", path: /\/on-demand\/run$/, status: 503 });
    before = mock.requests.length;
    r = await cli(["deployments", "run", "on-demand"]);
    expect(r.code).toBe(2);
    expect(mock.requests.length - before).toBe(1);
    mock.faults.push({ method: "POST", path: /\/on-demand\/runs$/, status: 500 });
    before = mock.requests.length;
    r = await cli(["deployments", "run", "on-demand", "--idempotency-key", "k500"]);
    expect(r.code).toBe(2);
    expect(mock.requests.length - before).toBe(1);
  });

  it("--wait prints the run and the wait result, and exits by the outcome", async () => {
    let r = await cli(["deployments", "run", "on-demand", "--input", '{"x": 1}', "--wait"]);
    expect(r.code).toBe(0);
    const out = json(r.stdout);
    expect(out.run.status).toBe("started");
    expect(out.wait).toMatchObject({ outcome: "completed", error: null, session: { id: out.run.session_id, state: "idle" } });
    r = await cli(["deployments", "run", "on-demand", "--wait", "--timeout", "30s", "-o", "table"]);
    expect(r.code).toBe(0);
    expect(r.stderr).toMatch(/Started session \S+\. Waiting for its turn to end\./);
    expect(r.stdout).toMatch(/Outcome:\s+completed/);
  });

  it("--wait still prints the run when the wait fails after the start, with the error's exit code", async () => {
    // A 401 is not tried again: exit code 1. A 500 is not tried again either: exit code 2.
    for (const [status, code] of [[401, 1], [500, 2]]) {
      mock.faults.push({ method: "GET", path: /\/wait$/, status });
      const r = await cli(["deployments", "run", "on-demand", "--input", '{"n": 1}', "--wait"]);
      expect(r.code, String(status)).toBe(code);
      const out = json(r.stdout);
      expect(out).toEqual({ run: expect.objectContaining({ status: "started", session_id: expect.stringMatching(/^sesn_/) }), wait: null });
      expect(r.stderr).toMatch(new RegExp(`Scripted ${status}\\.`));
      // The session runs, and the id in the output finds it.
      expect((await cli(["sessions", "get", out.run.session_id])).code).toBe(0);
    }
    // A table shows the session id on stderr, and no JSON.
    mock.faults.push({ method: "GET", path: /\/wait$/, status: 401 });
    const r = await cli(["deployments", "run", "on-demand", "--wait", "-o", "table"]);
    expect(r.code).toBe(1);
    expect(r.stdout).toBe("");
    expect(r.stderr).toMatch(/Started session sesn_\S+\. Waiting for its turn to end\.[\s\S]*Scripted 401\./);
  });

  it("sessions wait: exit 0 completed, 3 awaiting approval, 4 another end, 5 timed out", async () => {
    const start = async (m: string) => json((await cli(["sessions", "start", "hello", "-m", m])).stdout).id as string;
    let id = await start("quick");
    let r = await cli(["sessions", "wait", id]);
    expect(r.code).toBe(0);
    expect(json(r.stdout)).toMatchObject({ outcome: "completed", session: { id, reason: "end_turn" } });
    id = await start("needs approval");
    r = await cli(["sessions", "wait", id, "-o", "table"]);
    expect(r.code).toBe(3);
    expect(r.stdout).toMatch(/Outcome:\s+awaiting_approval/);
    expect(r.stdout).toMatch(/sessions approve\|deny sesn_\S+ appr_\d+/);
    id = await start("crash");
    r = await cli(["sessions", "wait", id]);
    expect(r.code).toBe(4);
    expect(json(r.stdout)).toMatchObject({ outcome: "failed", error: { message: "Bob stopped with an error." } });
    id = await start("slow");
    r = await cli(["sessions", "wait", id, "--timeout", "1s"]);
    expect(r.code).toBe(5);
    expect(json(r.stdout).outcome).toBeNull();
    expect(r.stderr).toMatch(/The wait timed out\. The turn still runs\./);
    // Each call asks for a whole number of seconds, at most 30.
    const waits = mock.requests.filter((q) => q.path === `/v1/sessions/${id}/wait`).map((q) => new URL(q.rawUrl, "http://x").searchParams.get("timeout"));
    expect(waits.every((t) => /^\d+$/.test(t!) && Number(t) <= 30)).toBe(true);
    await cli(["sessions", "interrupt", id]);
    r = await cli(["sessions", "wait", id, "--timeout", "0s"]);
    expect(r.code).toBe(4);
    expect(json(r.stdout).outcome).toBe("interrupted");
  });

  it("sessions wait: a wrong id is not found; an older server has no wait call", async () => {
    let r = await cli(["sessions", "wait", "sesn_nope"]);
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/not found/);
    expect(r.stderr).not.toMatch(/no wait call/);
    const old = await startMockServer({ noIntegrationApi: true });
    const e = { ...env, BOBOS_API_URL: old.url, BOBOS_API_TOKEN: old.token };
    await runCli(["secrets", "set", "BOB_API_KEY"], { input: "k\n", env: e });
    await runCli(["apply", join(EXAMPLES, "hello"), "--yes"], { env: e });
    const id = json((await runCli(["sessions", "start", "hello", "-m", "hi"], { env: e })).stdout).id;
    r = await runCli(["sessions", "wait", id], { env: e });
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/Bob OS at http:\/\/127\.0\.0\.1:\d+ is release test, which has no wait call\. `bobos sessions wait` needs a newer Bob OS/);
    // The run call with input fails closed on it, and says why.
    expect((await runCli(["apply", join(env.DIR, "on-demand.md"), "--yes"], { env: e })).code).toBe(1);
    // A 0.5.6 server refuses `schedule: null`; check the run call on a deployment with a cron.
    await runCli(["apply", join(EXAMPLES, "scheduled"), "--yes"], { env: e });
    for (const opt of [["--input", "{}"], ["--wait"]]) {
      r = await runCli(["deployments", "run", "weekday-hello", ...opt], { env: e });
      expect(r.code).toBe(1);
      expect(r.stderr).toMatch(/The server has no run call with input/);
    }
    // Without the new options, the old run call works as before.
    expect((await runCli(["deployments", "run", "weekday-hello"], { env: e })).code).toBe(0);
    // Its result has no pull requests: no line, no failure.
    r = await runCli(["sessions", "result", id, "-o", "table"], { env: e });
    expect(r.code).toBe(0);
    expect(r.stdout).not.toMatch(/Pull request:/);
    await old.close();
  });

  it("sessions result shows each pull request; --json has them", async () => {
    let r = await cli(["deployments", "run", "opens-pr", "--wait"]);
    expect(r.code).toBe(0);
    const id = json(r.stdout).run.session_id;
    r = await cli(["sessions", "result", id, "-o", "table"]);
    expect(r.stdout).toMatch(/^Pull request: https:\/\/github\.com\/acme\/shop\/pull\/\d+$/m);
    r = await cli(["sessions", "result", id, "--json"]);
    expect(json(r.stdout).pull_requests).toEqual([expect.objectContaining({ url: expect.stringMatching(/\/pull\/\d+$/), seq: expect.any(Number) })]);
  });

  it("applies the GitHub issue bot example and runs it as its workflow does", async () => {
    let r = await cli(["apply", join(EXAMPLES, "github-issue-bot"), "--yes"]);
    expect(r.code).toBe(0);
    expect(json(r.stdout).applied.map((a: any) => `${a.kind}:${a.name}:${a.action}`)).toEqual(["agent:issue-implementer:create", "deployment:implement-issue:create"]);
    r = await cli(["deployments", "run", "implement-issue", "--input-file", "-", "--idempotency-key", "gh-acme/shop-123", "--retry", "30m", "--json"],
      { input: '{"issue": {"number": 7, "title": "Fix it", "body": "Please."}}' });
    expect(r.code).toBe(0);
    const id = json(r.stdout).session_id;
    r = await cli(["sessions", "wait", id, "--timeout", "150m", "--json"]);
    expect([r.code, json(r.stdout).outcome]).toEqual([0, "completed"]);
  });

  it("shows none for a deployment without a schedule, and one run by its id", async () => {
    let r = await cli(["deployments", "list", "-o", "table"]);
    expect(r.stdout).toMatch(/on-demand\s+active\s+hello v1\s+none/);
    r = await cli(["deployments", "get", "on-demand", "-o", "table"]);
    expect(r.stdout).toMatch(/Schedule:\s+none\n/);
    expect(r.stdout).toMatch(/Next runs:\s+none\n/);
    expect(json((await cli(["deployments", "get", "on-demand"])).stdout).schedule).toEqual({ cron: null, timezone: "UTC" });
    const run = json((await cli(["deployments", "run", "on-demand", "--input", "{}"])).stdout);
    r = await cli(["deployments", "runs", "on-demand", run.id]);
    expect(r.code).toBe(0);
    expect(json(r.stdout)).toMatchObject({ id: run.id, status: "started", session_id: run.session_id });
    r = await cli(["deployments", "runs", "on-demand", run.id, "-o", "table"]);
    expect(r.stdout).toMatch(/Status:\s+started/);
    r = await cli(["deployments", "runs", "on-demand", "drun_999"]);
    expect(r.code).toBe(1);
  });
});
