import { readFileSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { runCli, tempHome } from "./helpers.js";
import { startMockServer, type MockServer } from "./mock-server.js";

const EXAMPLES = resolve(import.meta.dirname, "..", "..", "examples");
const CLEAN = { BOBOS_API_URL: undefined, BOBOS_API_TOKEN: undefined, BOBOS_SERVER: undefined, BOBOS_STACK: undefined, BOBOS_PROJECT: undefined, BOBOS_PROJECT_NAME: undefined };

let mock: MockServer;
let older: MockServer;
beforeAll(async () => {
  mock = await startMockServer();
  older = await startMockServer({ noProjects: true });
});
afterAll(async () => {
  await mock.close();
  await older.close();
});

/** A home with one server entry `m` (the installation key unless `token` is given). */
function setup(entry: { token?: string; project?: string; url?: string } = {}) {
  const home = tempHome();
  const server = { name: "m", url: entry.url ?? mock.url, token: entry.token ?? mock.token, ...(entry.project ? { project: entry.project } : {}) };
  writeFileSync(join(home, "config.json"), JSON.stringify({ servers: [server], current: "m" }));
  const cli = (args: string[], opts: { input?: string; env?: Record<string, string> } = {}) =>
    runCli(args, { input: opts.input, env: { BOBOS_HOME: home, ...CLEAN, ...opts.env } });
  const config = () => JSON.parse(readFileSync(join(home, "config.json"), "utf8"));
  return { home, cli, config };
}

/** An empty home, for `login`. */
function fresh() {
  const home = tempHome();
  const cli = (args: string[], opts: { input?: string } = {}) => runCli(args, { input: opts.input, env: { BOBOS_HOME: home, ...CLEAN } });
  const config = () => JSON.parse(readFileSync(join(home, "config.json"), "utf8"));
  return { cli, config };
}

const lastProjectHeader = (m: MockServer) => m.requests.at(-1)?.project;

describe("the project of a call", () => {
  it("sends X-Bobos-Project from the entry, from --project and from BOBOS_PROJECT_NAME, and none by default", async () => {
    mock.addKey("p-header", "x");
    const none = setup();
    expect((await none.cli(["agents", "list"])).code).toBe(0);
    expect(lastProjectHeader(mock)).toBeUndefined();

    expect((await none.cli(["--project", "p-header", "agents", "list"])).code).toBe(0);
    expect(lastProjectHeader(mock)).toBe("p-header");
    expect((await none.cli(["agents", "list", "--project", "p-header"])).code).toBe(0);
    expect(lastProjectHeader(mock)).toBe("p-header");
    expect((await none.cli(["agents", "list"], { env: { BOBOS_PROJECT_NAME: "p-header" } })).code).toBe(0);
    expect(lastProjectHeader(mock)).toBe("p-header");

    const stored = setup({ project: "p-header" });
    expect((await stored.cli(["agents", "list"])).code).toBe(0);
    expect(lastProjectHeader(mock)).toBe("p-header");
    // --project wins over the entry.
    expect((await stored.cli(["--project", "default", "agents", "list"])).code).toBe(0);
    expect(lastProjectHeader(mock)).toBe("default");

    // With BOBOS_API_URL too.
    const r = await runCli(["agents", "list"], { env: { BOBOS_HOME: tempHome(), BOBOS_API_URL: mock.url, BOBOS_API_TOKEN: mock.token, BOBOS_PROJECT_NAME: "p-header" } });
    expect(r.code).toBe(0);
    expect(lastProjectHeader(mock)).toBe("p-header");
  });

  it("keeps BOBOS_PROJECT as the stack: no header, and the server of that stack", async () => {
    mock.addKey("payments", "x");
    const home = tempHome();
    writeFileSync(join(home, "config.json"), JSON.stringify({
      servers: [{ name: "local", url: "http://127.0.0.1:1", token: "x" }, { name: "local-dev", url: mock.url, token: mock.token }],
      current: "local",
    }));
    const r = await runCli(["agents", "list"], { env: { BOBOS_HOME: home, ...CLEAN, BOBOS_PROJECT: "dev" } });
    expect(r.code).toBe(0);
    expect(mock.requests.at(-1)).toMatchObject({ path: "/v1/agents", project: undefined });

    const n = await runCli(["agents", "list"], { env: { BOBOS_HOME: home, ...CLEAN, BOBOS_PROJECT: "dev", BOBOS_PROJECT_NAME: "payments" } });
    expect(n.code).toBe(0);
    expect(mock.requests.at(-1)).toMatchObject({ path: "/v1/agents", project: "payments" });
  });

  it("prints project_not_found and wrong_project with exit 1", async () => {
    const { cli } = setup();
    const nf = await cli(["--project", "nope", "agents", "list"]);
    expect(nf.code).toBe(1);
    expect(nf.stderr).toContain('Error: There is no project "nope".');

    const token = mock.addKey("p-wrong", "erin");
    const k = setup({ token, project: "p-wrong" });
    const wp = await k.cli(["--project", "default", "agents", "list"]);
    expect(wp.code).toBe(1);
    expect(wp.stderr).toContain('Error: This key belongs to the project "p-wrong", not "default".');
  });
});

describe("login and whoami", () => {
  it("logs in with the installation key: project default, nothing stored", async () => {
    const { cli, config } = fresh();
    const r = await cli(["login", mock.url, "--name", "m", "--token-stdin"], { input: mock.token });
    expect(r.code).toBe(0);
    expect(JSON.parse(r.stdout)).toEqual({ name: "m", url: mock.url, current: true, version: "test", project: "default", role: "admin", member: "installation" });
    expect(config().servers[0].project).toBeUndefined();
    const t = await cli(["login", mock.url, "--name", "m", "--token-stdin", "-o", "table"], { input: mock.token });
    expect(t.stderr).toContain(`Success: Logged in to ${mock.url} as server "m" (version test). Project default, role admin, member installation. It is now the current server.`);
  });

  it("logs in with the installation key and --project, and stores that project", async () => {
    mock.addKey("p-login", "x");
    const { cli, config } = fresh();
    const r = await cli(["login", mock.url, "--name", "m", "--project", "p-login", "--token-stdin"], { input: mock.token });
    expect(r.code).toBe(0);
    expect(JSON.parse(r.stdout)).toMatchObject({ project: "p-login", role: "admin" });
    expect(config().servers[0]).toEqual({ name: "m", url: mock.url, token: mock.token, project: "p-login" });

    const bad = fresh();
    const b = await bad.cli(["login", mock.url, "--name", "m", "--project", "nope", "--token-stdin"], { input: mock.token });
    expect(b.code).toBe(1);
    expect(b.stderr).toContain('There is no project "nope". Nothing was saved.');
    expect(() => bad.config()).toThrow();
  });

  it("logs in with a project key and stores its project", async () => {
    const token = mock.addKey("payments", "dana");
    const { cli, config } = fresh();
    const r = await cli(["login", mock.url, "--name", "pay", "--token-stdin", "-o", "table"], { input: `${token}\n` });
    expect(r.code).toBe(0);
    expect(r.stderr).toContain("Project payments, role member, member dana.");
    expect(r.stdout + r.stderr).not.toContain(token);
    expect(config()).toEqual({ servers: [{ name: "pay", url: mock.url, token, project: "payments" }], current: "pay" });
    // Later calls name the project.
    expect((await cli(["agents", "list"])).code).toBe(0);
    expect(lastProjectHeader(mock)).toBe("payments");
  });

  it("logs in with an admin key as with the installation key: no project stored, the admin's name shown", async () => {
    const token = mock.addAdmin("ada-login");
    const { cli, config } = fresh();
    const r = await cli(["login", mock.url, "--name", "m", "--token-stdin", "-o", "table"], { input: token });
    expect(r.code).toBe(0);
    expect(r.stderr).toContain("Project default, role admin, member ada-login.");
    expect(config().servers[0].project).toBeUndefined();
    mock.addKey("p-adm-login", "x");
    const p = await cli(["login", mock.url, "--name", "m", "--project", "p-adm-login", "--token-stdin"], { input: token });
    expect(JSON.parse(p.stdout)).toMatchObject({ project: "p-adm-login", role: "admin", member: "ada-login" });
    expect(config().servers[0].project).toBe("p-adm-login");
    const w = await cli(["whoami", "-o", "table"]);
    expect(w.stdout).toMatch(/Role: +admin/);
    expect(w.stdout).toMatch(/Member: +ada-login/);
    expect(w.stdout).toMatch(/Key: +an admin key \(adm_[0-9a-f]{12}\)/);
  });

  it("logs in to a server without /v1/me as before", async () => {
    const { cli, config } = fresh();
    const r = await cli(["login", older.url, "--name", "o", "--token-stdin"], { input: older.token });
    expect(r.code).toBe(0);
    expect(JSON.parse(r.stdout)).toEqual({ name: "o", url: older.url, current: true, version: "test", project: null, role: null, member: null });
    expect(config()).toEqual({ servers: [{ name: "o", url: older.url, token: older.token }], current: "o" });
    const t = await cli(["login", older.url, "--name", "o", "--token-stdin", "-o", "table"], { input: older.token });
    expect(t.stderr).toContain(`Success: Logged in to ${older.url} as server "o" (version test). It is now the current server.`);
    expect(older.requests.some((q) => q.path === "/v1/me")).toBe(true);
  });

  it("whoami shows the server, the project, the role and the member", async () => {
    const token = mock.addKey("payments", "dana-who");
    const { cli } = setup({ token, project: "payments" });
    const j = await cli(["whoami"]);
    expect(j.code).toBe(0);
    const me = JSON.parse(j.stdout);
    expect(me).toMatchObject({ project: "payments", role: "member", member: { name: "dana-who" }, installation: false, scope: "project" });
    const t = await cli(["whoami", "-o", "table"]);
    expect(t.stdout).toMatch(new RegExp(`Server: +m · ${mock.url}`));
    expect(t.stdout).toMatch(/Project: +payments/);
    expect(t.stdout).toMatch(/Role: +member/);
    expect(t.stdout).toMatch(/Member: +dana-who/);
    expect(t.stdout).toMatch(new RegExp(`Key: +a key of the project \\(${me.member.id}\\)`));

    const inst = setup();
    expect((await inst.cli(["whoami", "-o", "table"])).stdout).toMatch(/Key: +the installation key/);

    const o = setup({ url: older.url, token: older.token });
    const old = await o.cli(["whoami"]);
    expect(old.code).toBe(1);
    expect(old.stderr).toContain("has no projects: it is older than this CLI.");
  });

  it("status shows the project in the table, and keeps the JSON as /v1/status", async () => {
    mock.addKey("p-status", "x");
    const { cli } = setup({ project: "p-status" });
    const t = await cli(["status", "-o", "table"]);
    expect(t.code).toBe(0);
    expect(t.stdout).toMatch(/Project: +p-status/);
    expect(JSON.parse((await cli(["status"])).stdout).project).toBeUndefined();
    const o = setup({ url: older.url, token: older.token });
    const ot = await o.cli(["status", "-o", "table"]);
    expect(ot.code).toBe(0);
    expect(ot.stdout).toMatch(/Project: *\n/);
  });

  it("status names the pinned project also when the server cannot say it", async () => {
    // A server older than 0.2 has no /v1/me; the project stored by `projects use` still shows.
    const o = setup({ url: older.url, token: older.token, project: "pinned" });
    const t = await o.cli(["status", "-o", "table"]);
    expect(t.code).toBe(0);
    expect(t.stdout).toMatch(/Project: +pinned/);
  });
});

describe("projects", () => {
  it("creates, lists and archives projects", async () => {
    const { cli } = setup();
    const c = await cli(["projects", "create", "proj-a", "--description", "Team A"]);
    expect(c.code).toBe(0);
    expect(JSON.parse(c.stdout)).toMatchObject({ name: "proj-a", description: "Team A", archived: false, members: 0 });
    expect(mock.requests.at(-1)).toMatchObject({ method: "POST", path: "/v1/projects", body: { name: "proj-a", description: "Team A" } });
    const ct = await cli(["projects", "create", "proj-b", "-o", "table"]);
    expect(mock.requests.at(-1)!.body).toEqual({ name: "proj-b" });
    expect(ct.stderr).toContain("Success: Created project proj-b. Work in it with `bobos projects use proj-b`.");
    const dup = await cli(["projects", "create", "proj-a"]);
    expect(dup.code).toBe(1);
    expect(dup.stderr).toContain('The project "proj-a" exists.');

    const l = await cli(["projects", "list", "--json", "name"]);
    expect(JSON.parse(l.stdout)).toEqual(expect.arrayContaining([{ name: "default" }, { name: "proj-a" }]));
    const lt = await cli(["projects", "list", "-o", "table"]);
    expect(lt.stdout).toMatch(/NAME +MEMBERS +DESCRIPTION +CREATED +ARCHIVED/);
    expect(lt.stdout).toMatch(/proj-a +0 +Team A/);
    expect(lt.stdout).not.toMatch(/^ *\*/m);
    // After `projects use`, * marks the pinned project, as `servers list` marks the current server.
    expect((await cli(["projects", "use", "proj-a"])).code).toBe(0);
    const pt = await cli(["projects", "list", "-o", "table"]);
    expect(pt.stdout).toMatch(/^ *\* +proj-a +0 +Team A/m);
    expect(pt.stdout).toMatch(/^ +default /m);
    expect(pt.stdout.match(/\*/g)).toHaveLength(1);
    // The JSON stays the raw /v1/projects.
    expect(JSON.parse((await cli(["projects", "list"])).stdout).projects.every((p: any) => !("current" in p))).toBe(true);
    expect((await cli(["projects", "use", "default"])).code).toBe(0);

    const no = await cli(["projects", "archive", "proj-a"]);
    expect(no.code).toBe(1);
    expect(no.stderr).toMatch(/Add --yes to confirm/);
    expect(mock.projects.get("proj-a")!.archived).toBe(false);
    const a = await cli(["projects", "archive", "proj-a", "--yes", "-o", "table"]);
    expect(a.code).toBe(0);
    expect(a.stderr).toContain("Success: Archived project proj-a. Its data stays in the database.");
    expect(mock.projects.get("proj-a")!.archived).toBe(true);
    const d = await cli(["projects", "archive", "default", "--yes"]);
    expect(d.code).toBe(1);
    expect(d.stderr).toContain("The project default cannot be archived.");
  });

  it("a project key sees only its project and cannot create one", async () => {
    const token = mock.addKey("p-own", "fay");
    const { cli } = setup({ token, project: "p-own" });
    expect(JSON.parse((await cli(["projects", "list", "--json", "name"])).stdout)).toEqual([{ name: "p-own" }]);
    const c = await cli(["projects", "create", "x"]);
    expect(c.code).toBe(1);
    expect(c.stderr).toContain("Error: Only an admin can create projects.");
  });

  it("an admin key creates projects and switches between them", async () => {
    const token = mock.addAdmin("ada-proj");
    const { cli, config } = setup({ token });
    expect((await cli(["projects", "create", "p-ada"])).code).toBe(0);
    expect(JSON.parse((await cli(["projects", "list", "--json", "name"])).stdout)).toEqual(expect.arrayContaining([{ name: "default" }, { name: "p-ada" }]));
    expect((await cli(["projects", "use", "p-ada"])).code).toBe(0);
    expect(config().servers[0].project).toBe("p-ada");
    expect((await cli(["agents", "list"])).code).toBe(0);
    expect(lastProjectHeader(mock)).toBe("p-ada");
  });

  it("projects use stores the project on the current server entry", async () => {
    mock.addKey("p-use", "x");
    const { cli, config } = setup();
    const r = await cli(["projects", "use", "p-use", "-o", "table"]);
    expect(r.code).toBe(0);
    expect(r.stderr).toContain('Success: Server "m" now works in the project p-use.');
    expect(config().servers[0].project).toBe("p-use");
    expect((await cli(["agents", "list"])).code).toBe(0);
    expect(lastProjectHeader(mock)).toBe("p-use");
    // Switching again does not send the stored project.
    expect((await cli(["projects", "use", "default"])).code).toBe(0);
    expect(config().servers[0].project).toBe("default");

    const nf = await cli(["projects", "use", "nope"]);
    expect(nf.code).toBe(1);
    expect(nf.stderr).toContain('There is no project "nope".');
    expect(config().servers[0].project).toBe("default");

    const { cli: inst } = setup();
    expect((await inst(["projects", "create", "p-gone"])).code).toBe(0);
    expect((await inst(["projects", "archive", "p-gone", "--yes"])).code).toBe(0);
    const ar = await cli(["projects", "use", "p-gone"]);
    expect(ar.code).toBe(1);
    expect(ar.stderr).toBe("Error: The project p-gone is archived. Nothing was stored.\n");
    expect(config().servers[0].project).toBe("default");

    const env = await runCli(["projects", "use", "p-use"], { env: { BOBOS_HOME: tempHome(), BOBOS_API_URL: mock.url, BOBOS_API_TOKEN: mock.token } });
    expect(env.code).toBe(1);
    expect(env.stderr).toMatch(/Set BOBOS_PROJECT_NAME instead/);
  });

  it("projects use with a project key says that the key belongs to one project", async () => {
    const token = mock.addKey("p-key", "gus");
    const { cli, config } = setup({ token, project: "p-key" });
    const r = await cli(["projects", "use", "default"]);
    expect(r.code).toBe(1);
    expect(r.stderr).toContain('The token of server "m" is a key of the project p-key. A project key works only in its own project.');
    expect(config().servers[0].project).toBe("p-key");
  });
});

describe("keys", () => {
  it("creates a key, prints the token once with the login command, lists and revokes it", async () => {
    mock.addKey("p-keys", "owner");
    const { cli } = setup({ project: "p-keys" });
    const t = await cli(["keys", "create", "hana", "-o", "table"]);
    expect(t.code).toBe(0);
    const token = t.stdout.trim();
    expect(token).toMatch(/^bobos_[A-Za-z0-9_-]{43}$/);
    expect(mock.requests.at(-1)).toMatchObject({ method: "POST", path: "/v1/keys", body: { name: "hana", role: "member" }, project: "p-keys" });
    expect(t.stderr).toMatch(/Success: Created key key_[0-9a-f]{12} for hana \(member\) in the project p-keys\. The token is shown only this once:/);
    expect(t.stderr).toContain(`Give it to hana. They log in with:\n  bobos login ${mock.url} --name m-p-keys --token-stdin`);
    expect(t.stderr).not.toContain(token);

    // A project key is always a member: the server's refusal names the admin command.
    const ad = await cli(["keys", "create", "ivan", "--role", "admin"]);
    expect(ad.code).toBe(1);
    expect(ad.stderr).toContain("create one with `bobos admins create <name>`");
    expect((await cli(["keys", "create", "x", "--role", "owner"])).stderr).toContain("role must be 'member'");
    expect((await cli(["keys", "create", "--help"])).stdout).not.toContain("--role");
    const j = await cli(["keys", "create", "ivan"]);
    const key = JSON.parse(j.stdout);
    expect(key).toMatchObject({ name: "ivan", role: "member", revoked_at: null });
    expect(key.token.slice(0, 12)).toBe(key.prefix);
    const dup = await cli(["keys", "create", "ivan"]);
    expect(dup.code).toBe(1);
    expect(dup.stderr).toContain('The project has a key named "ivan".');

    const l = await cli(["keys", "list", "--json", "name,role"]);
    expect(JSON.parse(l.stdout)).toEqual(expect.arrayContaining([{ name: "hana", role: "member" }, { name: "ivan", role: "member" }]));
    const lt = await cli(["keys", "list", "-o", "table"]);
    expect(lt.stdout).toMatch(/ID +NAME +ROLE +PREFIX +CREATED +LAST USED +REVOKED/);
    expect(lt.stdout).not.toContain(key.token);

    const no = await cli(["keys", "revoke", key.id]);
    expect(no.code).toBe(1);
    expect(no.stderr).toMatch(/Add --yes to confirm/);
    const rv = await cli(["keys", "revoke", key.id, "--yes"]);
    expect(rv.code).toBe(0);
    expect(JSON.parse(rv.stdout)).toEqual({ id: key.id, revoked: true });
    expect(mock.requests.at(-1)).toMatchObject({ method: "DELETE", path: `/v1/keys/${key.id}` });
    const gone = await runCli(["agents", "list"], { env: { BOBOS_HOME: tempHome(), BOBOS_API_URL: mock.url, BOBOS_API_TOKEN: key.token } });
    expect(gone.code).toBe(1);
    expect(gone.stderr).toContain("Missing or wrong API token.");
    // The revoked key is listed last.
    expect(JSON.parse((await cli(["keys", "list"])).stdout).keys.at(-1).id).toBe(key.id);
  });

  it("suggests the plain server name in the default project", async () => {
    const { cli } = setup();
    const t = await cli(["keys", "create", "jo", "-o", "table"]);
    expect(t.stderr).toContain(`in the project default.`);
    expect(t.stderr).toContain(`bobos login ${mock.url} --name m --token-stdin`);
  });

  it("refuses a member with the server's message", async () => {
    const token = mock.addKey("p-keys2", "kim");
    const { cli } = setup({ token, project: "p-keys2" });
    const r = await cli(["keys", "list"]);
    expect(r.code).toBe(1);
    expect(r.stderr).toContain("Error: Only an admin can manage keys.");
  });
});

describe("admins", () => {
  it("creates an admin key, prints the token once with the login command, lists and revokes it", async () => {
    const { cli } = setup();
    const t = await cli(["admins", "create", "olga", "-o", "table"]);
    expect(t.code).toBe(0);
    const token = t.stdout.trim();
    expect(token).toMatch(/^bobos_[A-Za-z0-9_-]{43}$/);
    expect(mock.requests.at(-1)).toMatchObject({ method: "POST", path: "/v1/admins", body: { name: "olga" } });
    expect(t.stderr).toMatch(/Success: Created admin key adm_[0-9a-f]{12} for olga\. The token is shown only this once:/);
    expect(t.stderr).toContain(`Give it to olga. They log in with:\n  bobos login ${mock.url} --name m --token-stdin`);
    expect(t.stderr).not.toContain(token);
    const dup = await cli(["admins", "create", "olga"]);
    expect(dup.code).toBe(1);
    expect(dup.stderr).toContain('An admin key is named "olga".');

    const l = await cli(["admins", "list", "--json", "name,role"]);
    expect(JSON.parse(l.stdout)).toEqual(expect.arrayContaining([{ name: "olga", role: "admin" }]));
    const lt = await cli(["admins", "list", "-o", "table"]);
    expect(lt.stdout).toMatch(/ID +NAME +PREFIX +CREATED +LAST USED +REVOKED/);
    expect(lt.stdout).not.toContain(token);

    const id = [...mock.keys.values()].find((k) => k.token === token)!.id;
    const no = await cli(["admins", "revoke", id]);
    expect(no.code).toBe(1);
    expect(no.stderr).toMatch(/Add --yes to confirm/);
    const rv = await cli(["admins", "revoke", id, "--yes"]);
    expect(JSON.parse(rv.stdout)).toEqual({ id, revoked: true });
    expect(mock.requests.at(-1)).toMatchObject({ method: "DELETE", path: `/v1/admins/${id}` });
    const gone = await runCli(["agents", "list"], { env: { BOBOS_HOME: tempHome(), BOBOS_API_URL: mock.url, BOBOS_API_TOKEN: token } });
    expect(gone.code).toBe(1);
    expect(gone.stderr).toContain("Missing or wrong API token.");
  });

  it("refuses a member with the server's message", async () => {
    const token = mock.addKey("p-adm", "kai");
    const { cli } = setup({ token, project: "p-adm" });
    const r = await cli(["admins", "create", "x"]);
    expect(r.code).toBe(1);
    expect(r.stderr).toContain("Error: Only an admin can manage admins.");
  });
});

describe("member secrets and sessions of members", () => {
  it("sets, lists and deletes member secrets with --mine; a member cannot change project secrets", async () => {
    const token = mock.addKey("p-sec", "lee");
    const { cli } = setup({ token, project: "p-sec" });
    const s = await cli(["secrets", "set", "BOB_API_KEY", "--mine", "-o", "table"], { input: "my-key\n" });
    expect(s.code).toBe(0);
    expect(s.stderr).toContain("Success: Stored your secret BOB_API_KEY.");
    expect(mock.requests.at(-1)).toMatchObject({ method: "PUT", path: "/v1/me/secrets/BOB_API_KEY", body: { value: "my-key" } });
    expect(s.stdout + s.stderr).not.toContain("my-key");
    const l = await cli(["secrets", "list", "--mine", "--json", "name"]);
    expect(JSON.parse(l.stdout)).toEqual([{ name: "BOB_API_KEY" }]);
    expect(mock.requests.at(-1)!.path).toBe("/v1/me/secrets");
    expect(JSON.parse((await cli(["secrets", "list"])).stdout)).toEqual({ secrets: [] });

    const p = await cli(["secrets", "set", "OTHER"], { input: "v" });
    expect(p.code).toBe(1);
    expect(p.stderr).toContain("Error: Only an admin can change project secrets.");

    const d = await cli(["secrets", "delete", "BOB_API_KEY", "--mine", "-o", "table"]);
    expect(d.code).toBe(0);
    expect(d.stderr).toContain("Success: Deleted your secret BOB_API_KEY.");
    expect(mock.requests.at(-1)).toMatchObject({ method: "DELETE", path: "/v1/me/secrets/BOB_API_KEY" });
  });

  it("lists who started each session, filters with --mine, and refuses messages from another member", async () => {
    const admin = setup({ project: "p-sess" });
    mock.addKey("p-sess", "x");
    expect((await admin.cli(["apply", join(EXAMPLES, "hello"), "--yes"])).code).toBe(0);
    const token = mock.addKey("p-sess", "mona");
    const mona = setup({ token, project: "p-sess" });
    await mona.cli(["secrets", "set", "BOB_API_KEY", "--mine"], { input: "k" });
    const started = await mona.cli(["sessions", "start", "hello", "-m", "hi"]);
    expect(started.code).toBe(0);
    const s = JSON.parse(started.stdout);
    expect(s.created_by).toMatchObject({ name: "mona" });

    const t = await admin.cli(["sessions", "list", "-o", "table"]);
    expect(t.stdout).toMatch(/ID +AGENT +STATE +BY +TITLE/);
    expect(t.stdout).toMatch(new RegExp(`${s.id} +hello +\\S+(?: \\(\\S+\\))? +mona`));
    expect((await admin.cli(["sessions", "list", "-o", "wide"])).stdout).toMatch(/ BY /);

    const mine = await admin.cli(["sessions", "list", "--mine"]);
    expect(mock.requests.at(-1)!.rawUrl).toBe("/v1/sessions?mine=true");
    expect(JSON.parse(mine.stdout).sessions).toEqual([]);
    expect(JSON.parse((await mona.cli(["sessions", "list", "--mine"])).stdout).sessions.map((x: any) => x.id)).toEqual([s.id]);

    const msg = "Only mona, who started this session, can send messages to it: a turn uses that member's Bob API key.";
    for (const args of [["sessions", "send", s.id, "hello"], ["sessions", "push", s.id]]) {
      const r = await admin.cli(args);
      expect(r.code).toBe(1);
      expect(r.stderr).toBe(`Error: ${msg}\n`);
    }
  });

  it("shows no BY column for a server that does not send created_by", async () => {
    const env = { BOBOS_HOME: tempHome(), BOBOS_API_URL: older.url, BOBOS_API_TOKEN: older.token };
    await runCli(["secrets", "set", "BOB_API_KEY"], { env, input: "k" });
    await runCli(["apply", join(EXAMPLES, "hello"), "--yes"], { env });
    expect((await runCli(["sessions", "start", "hello", "-m", "hi"], { env })).code).toBe(0);
    const t = await runCli(["sessions", "list", "-o", "table"], { env });
    expect(t.stdout).toMatch(/ID +AGENT +STATE +TITLE/);
    expect(t.stdout).not.toContain(" BY ");
  });
});
