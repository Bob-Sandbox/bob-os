import { readFileSync, statSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { checkLoginUrl, isLoopback, nameFromUrl } from "../src/commands/servers.js";
import { runCli, tempHome } from "./helpers.js";
import { startMockServer, type MockServer } from "./mock-server.js";

let mock: MockServer;
let old: MockServer;
beforeAll(async () => {
  mock = await startMockServer();
  old = await startMockServer({ old: true });
});
afterAll(async () => {
  await mock.close();
  await old.close();
});

const CLEAN = { BOBOS_API_URL: undefined, BOBOS_API_TOKEN: undefined, BOBOS_SERVER: undefined, BOBOS_STACK: undefined, BOBOS_PROJECT: undefined, BOBOS_PROJECT_NAME: undefined };

function setup() {
  const home = tempHome();
  const cli = (args: string[], opts: { input?: string; env?: Record<string, string> } = {}) =>
    runCli(args, { input: opts.input, env: { BOBOS_HOME: home, ...CLEAN, ...opts.env } });
  const config = () => JSON.parse(readFileSync(join(home, "config.json"), "utf8"));
  return { home, cli, config };
}

describe("login safety", () => {
  it("allows https anywhere and http only to this machine", () => {
    expect(checkLoginUrl("https://bobos.example.com/")).toBe("https://bobos.example.com");
    expect(checkLoginUrl("http://127.0.0.1:7700")).toBe("http://127.0.0.1:7700");
    expect(checkLoginUrl("http://localhost:7700/")).toBe("http://localhost:7700");
    expect(checkLoginUrl("http://[::1]:7700")).toBe("http://[::1]:7700");
    expect(() => checkLoginUrl("http://bobos.example.com")).toThrow(/unencrypted.*--insecure/);
    expect(checkLoginUrl("http://bobos.example.com", true)).toBe("http://bobos.example.com");
    expect(() => checkLoginUrl("ftp://x")).toThrow(/http or https/);
    expect(() => checkLoginUrl("https://u:p@x")).toThrow(/user name or password/);
    expect(() => checkLoginUrl("https://x/?token=a")).toThrow(/query/);
    expect(() => checkLoginUrl("not a url")).toThrow(/is not a URL/);
    expect(isLoopback("127.1.2.3")).toBe(true);
    expect(isLoopback("10.0.0.1")).toBe(false);
    expect(nameFromUrl("https://Bobos.Example.com:8443")).toBe("bobos-example-com-8443");
  });

  it("does not take the token as an argument", async () => {
    const { cli } = setup();
    const r = await cli(["login", mock.url, "--token", mock.token]);
    expect(r.code).not.toBe(0);
    expect(r.stderr).toMatch(/unknown option '--token'/);
  });

  it("needs --token-stdin without a terminal", async () => {
    const { cli } = setup();
    const r = await cli(["login", mock.url]);
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/--token-stdin/);
  });

  it("refuses plain http to another host before it asks for a token", async () => {
    const { cli } = setup();
    const r = await cli(["login", "http://bobos.example.com", "--token-stdin"], { input: "t\n" });
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/--insecure/);
  });

  it("checks the token before it saves anything", async () => {
    const { cli, home } = setup();
    const r = await cli(["login", mock.url, "--name", "m", "--token-stdin"], { input: "wrong\n" });
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/refused the token. Nothing was saved/);
    expect(() => readFileSync(join(home, "config.json"))).toThrow();
  });
});

describe("login, servers, logout", () => {
  it("logs in, makes the server current, and never prints the token", async () => {
    const { cli, config, home } = setup();
    const r = await cli(["login", `${mock.url}/`, "--name", "m", "--token-stdin"], { input: `${mock.token}\n` });
    expect(r.code).toBe(0);
    expect(JSON.parse(r.stdout)).toEqual({ name: "m", url: mock.url, current: true, version: "test", project: "default", role: "admin", member: "installation" });
    expect(config()).toEqual({ servers: [{ name: "m", url: mock.url, token: mock.token }], current: "m" });
    expect(statSync(join(home, "config.json")).mode & 0o777).toBe(0o600);
    expect(r.stdout + r.stderr).not.toContain(mock.token);
    expect(mock.requests.some((q) => q.path === "/v1/status")).toBe(true);

    // The server is used without any flag or variable.
    expect((await cli(["agents", "list"])).code).toBe(0);

    const list = await cli(["servers", "list"]);
    expect(JSON.parse(list.stdout)).toEqual({ servers: [{ name: "m", url: mock.url, current: true, logged_in: true }], current: "m" });
    expect(list.stdout).not.toContain(mock.token);
  });

  it("logs in to a server from before 0.2 with /v1/health and an authenticated read", async () => {
    const { cli, config } = setup();
    const r = await cli(["login", old.url, "--name", "o", "--token-stdin"], { input: old.token });
    expect(r.code).toBe(0);
    expect(config().current).toBe("o");
    const paths = old.requests.map((q) => q.path);
    expect(paths).toEqual(expect.arrayContaining(["/v1/status", "/v1/health", "/v1/agents"]));
    expect(JSON.parse(r.stdout)).toMatchObject({ project: null, role: null, member: null });
  });

  it("switches with servers use and --server, and removes and logs out", async () => {
    const { cli, config, home } = setup();
    writeFileSync(join(home, "config.json"), JSON.stringify({
      servers: [{ name: "a", url: mock.url, token: mock.token }, { name: "b", url: "http://127.0.0.1:1", token: "x" }],
      current: "b",
    }));
    expect((await cli(["agents", "list"])).code).toBe(2);
    expect((await cli(["agents", "list", "--server", "a"])).code).toBe(0);
    expect((await cli(["agents", "list"], { env: { BOBOS_SERVER: "a" } })).code).toBe(0);
    expect((await cli(["servers", "use", "a"])).code).toBe(0);
    expect(config().current).toBe("a");
    expect((await cli(["servers", "use", "zzz"])).stderr).toMatch(/no server named "zzz"/);

    const lo = await cli(["logout"]);
    expect(lo.code).toBe(0);
    expect(config().servers[0]).toEqual({ name: "a", url: mock.url });
    expect((await cli(["agents", "list"])).stderr).toMatch(/logged out of server "a"/);

    expect((await cli(["servers", "remove", "a"])).code).toBe(0);
    expect(config()).toEqual({ servers: [{ name: "b", url: "http://127.0.0.1:1", token: "x" }] });
  });
});

describe("platform commands", () => {
  const env = () => ({ BOBOS_HOME: tempHome(), BOBOS_API_URL: mock.url, BOBOS_API_TOKEN: mock.token });

  it("status uses /v1/status", async () => {
    const r = await runCli(["status"], { env: env() });
    expect(r.code).toBe(0);
    expect(JSON.parse(r.stdout)).toMatchObject({ version: "test", sandbox_backend: "native", engine: "ok", database: "ok", sessions: { running: 0 } });
    const t = await runCli(["status", "-o", "table"], { env: env() });
    expect(t.stdout).toMatch(/Server: +BOBOS_API_URL · http:\/\/127\.0\.0\.1:\d+/);
    expect(t.stdout).toMatch(/Sessions: +0 running, 0 idle, 0 awaiting approval/);
  });

  it("status falls back to /v1/health on a server from before 0.2", async () => {
    const r = await runCli(["status"], { env: { BOBOS_HOME: tempHome(), BOBOS_API_URL: old.url, BOBOS_API_TOKEN: old.token } });
    expect(r.code).toBe(0);
    expect(JSON.parse(r.stdout)).toEqual({ status: "ok", version: "test", sandbox_image: "bobos-sandbox:test", engine: "ok", database: "ok" });
  });

  it("usage passes --days and --agent, and prints totals and tables", async () => {
    const r = await runCli(["usage", "--days", "7", "--agent", "hello"], { env: env() });
    expect(r.code).toBe(0);
    expect(JSON.parse(r.stdout).totals).toEqual({ sessions: 2, turns: 3, cost: 0.5 });
    expect(mock.requests.at(-1)?.rawUrl).toBe("/v1/usage?days=7&agent=hello");
    const t = await runCli(["usage", "-o", "table"], { env: env() });
    expect(t.stdout).toMatch(/Cost: +\$1\.75/);
    expect(t.stdout).toMatch(/AGENT +SESSIONS +TURNS +COST/);
    expect(t.stdout).toMatch(/pr-reviewer +1 +4 +\$1\.25/);
    expect(t.stdout).toMatch(/MEMBER +SESSIONS +TURNS +COST/);
    expect(t.stdout).toMatch(/dana +3 +7 +\$1\.75/);
    expect(t.stdout).toMatch(/2026-11-14/);
    expect((await runCli(["usage", "--days", "x"], { env: env() })).stderr).toMatch(/Invalid --days/);
  });

  it("usage --json picks fields", async () => {
    const r = await runCli(["usage", "--json", "totals"], { env: env() });
    expect(Object.keys(JSON.parse(r.stdout))).toEqual(["totals"]);
  });

  it("lists and stops sandboxes", async () => {
    const l = await runCli(["sandboxes", "list", "--json", "session_id,state"], { env: env() });
    expect(JSON.parse(l.stdout)).toEqual([{ session_id: "sesn_sbx1", state: "running" }]);
    const w = await runCli(["sandboxes", "list", "-o", "wide"], { env: env() });
    expect(w.stdout).toMatch(/sesn_sbx1 +hello +running .* bobos-sbx-sesn_sbx1-1/);
    const s = await runCli(["sandboxes", "stop", "sesn_sbx1"], { env: env() });
    expect(JSON.parse(s.stdout)).toEqual({ session_id: "sesn_sbx1", state: "idle", reason: "interrupted" });
    expect((await runCli(["sandboxes", "stop", "nope"], { env: env() })).code).toBe(1);
  });

  it("rebuilds an environment", async () => {
    const r = await runCli(["environments", "rebuild", "default"], { env: env() });
    expect(r.code).toBe(0);
    expect(JSON.parse(r.stdout)).toEqual({ name: "default", status: "building" });
    expect(mock.requests.at(-1)).toMatchObject({ method: "POST", path: "/v1/environments/default/rebuild" });
  });
});
