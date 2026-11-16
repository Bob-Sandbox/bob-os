import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { runCli, tempHome } from "./helpers.js";
import { startMockServer, type MockServer } from "./mock-server.js";

const EXAMPLES = resolve(import.meta.dirname, "..", "..", "examples");

let mock: MockServer;
let env: Record<string, string>;

const cli = (args: string[], opts: { input?: string; env?: Record<string, string> } = {}) =>
  runCli(args, { input: opts.input, env: { ...env, ...opts.env } });

const json = (s: string) => JSON.parse(s);

beforeAll(async () => {
  mock = await startMockServer();
  env = { BOBOS_HOME: tempHome(), BOBOS_API_URL: mock.url, BOBOS_API_TOKEN: mock.token };
});
afterAll(() => mock.close());

async function setupAgent(): Promise<void> {
  await cli(["secrets", "set", "BOB_API_KEY"], { input: "k\n" });
  await cli(["apply", join(EXAMPLES, "hello"), "--yes"]);
}

async function waitIdle(id: string): Promise<any> {
  for (let i = 0; i < 100; i++) {
    const s = json((await cli(["sessions", "get", id])).stdout);
    if (s.state !== "running") return s;
    await new Promise((r) => setTimeout(r, 50));
  }
  throw new Error("session stayed running");
}

describe("errors", () => {
  it("prints the API error on stderr with exit 1", async () => {
    const r = await cli(["agents", "get", "nope"]);
    expect(r.code).toBe(1);
    expect(r.stdout).toBe("");
    expect(r.stderr).toContain('Error: Agent "nope" not found.');
  });
  it("reports a wrong token", async () => {
    const r = await cli(["agents", "list"], { env: { BOBOS_API_TOKEN: "wrong" } });
    expect(r.code).toBe(1);
    expect(r.stderr).toContain("Missing or wrong API token.");
  });
  it("uses exit 2 when the server is unreachable", async () => {
    const r = await cli(["agents", "list"], { env: { BOBOS_API_URL: "http://127.0.0.1:1" } });
    expect(r.code).toBe(2);
    expect(r.stderr).toMatch(/Cannot reach Bob OS/);
  });
});

describe("apply", () => {
  it("shows a plan with --dry-run and changes nothing", async () => {
    const r = await cli(["apply", join(EXAMPLES, "pr-reviewer"), "--dry-run"]);
    expect(r.code).toBe(0);
    expect(json(r.stdout).plan[0]).toMatchObject({ kind: "agent", name: "pr-reviewer", action: "create" });
    expect((await cli(["agents", "list"])).stdout).not.toContain("pr-reviewer");
  });

  it("refuses to apply without --yes when it cannot ask", async () => {
    const r = await cli(["apply", join(EXAMPLES, "pr-reviewer")]);
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/Add --yes/);
  });

  it("creates, then reports unchanged, then updates with the changed parts", async () => {
    const dir = join(tempHome(), "agent");
    mkdirSync(dir);
    writeFileSync(join(dir, "agent.md"), "---\nname: changer\n---\nOne");
    let r = await cli(["apply", dir, "--yes"]);
    expect(r.code).toBe(0);
    expect(json(r.stdout).applied[0]).toMatchObject({ name: "changer", action: "create", version: 1 });

    r = await cli(["apply", dir, "--yes"]);
    expect(json(r.stdout)).toMatchObject({ applied: [], plan: [{ action: "unchanged" }] });

    writeFileSync(join(dir, "agent.md"), "---\nname: changer\nmodes: ./m.yaml\n---\nTwo");
    writeFileSync(join(dir, "m.yaml"), "customModes: []\n");
    r = await cli(["apply", dir, "--dry-run"]);
    expect(json(r.stdout).plan[0]).toMatchObject({ action: "update", changes: ["files", "instructions"] });

    r = await cli(["apply", dir, "--yes"]);
    expect(json(r.stdout).applied[0]).toMatchObject({ action: "update", version: 2 });
    const versions = json((await cli(["agents", "versions", "changer"])).stdout);
    expect(versions.versions.map((v: any) => v.version)).toEqual([1, 2]);
  });

  it("applies a project folder and sends the files", async () => {
    const dir = tempHome();
    mkdirSync(join(dir, "agents", "p"), { recursive: true });
    mkdirSync(join(dir, "environments"));
    writeFileSync(join(dir, "agents", "p", "agent.md"), "---\nname: p\n---\nP");
    writeFileSync(join(dir, "environments", "e.yaml"), "name: e1\npackages:\n  pip: [ruff]\n");
    const r = await cli(["apply", dir, "--yes"]);
    expect(r.code).toBe(0);
    expect(json(r.stdout).applied.map((a: any) => `${a.kind}:${a.name}`)).toEqual(["environment:e1", "agent:p"]);
    const e = json((await cli(["environments", "get", "e1"])).stdout);
    expect(e.packages).toEqual({ pip: ["ruff"] });
  });

  it("shows the server's validation error with the file", async () => {
    const dir = join(tempHome(), "bad");
    mkdirSync(dir);
    writeFileSync(join(dir, "agent.md"), "---\nname: bad\ncolour: blue\n---\nx");
    const r = await cli(["apply", dir, "--yes"]);
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/agent bad .*Unknown manifest key "colour"/);
  });

  it("shows an invalid subagent as a clear error and applies nothing", async () => {
    const dir = join(tempHome(), "subbad");
    mkdirSync(join(dir, "agents"), { recursive: true });
    writeFileSync(join(dir, "agent.md"), "---\nname: subbad\nsubagents: [./agents/t.md]\n---\nx");
    writeFileSync(join(dir, "agents", "t.md"), "---\nname: t\nmodel: standard\n---\nRun tests.");
    const r = await cli(["apply", dir, "--yes"]);
    expect(r.code).toBe(1);
    expect(r.stdout).toBe("");
    expect(r.stderr).toContain(`Error: agent subbad (${join(dir, "agent.md")}): agents/t.md uses 'model', which Bob does not accept`);
    expect((await cli(["agents", "list"])).stdout).not.toContain("subbad");
  });

  it("sends the files that the manifest names", async () => {
    await cli(["apply", join(EXAMPLES, "pr-reviewer"), "--yes"]);
    const a = json((await cli(["agents", "get", "pr-reviewer"])).stdout);
    expect(Object.keys(a.definition.files)).toContain("skills/review-checklist/SKILL.md");
    expect(a.definition.skills).toEqual(["review-checklist"]);
  });
});

describe("apply --wait", () => {
  function envFile(name: string): string {
    const dir = tempHome();
    const f = join(dir, `${name}.yaml`);
    writeFileSync(f, `name: ${name}\npackages:\n  pip: [ruff]\n`);
    return f;
  }

  it("without --wait, a session in a building environment says so and how to wait", async () => {
    await setupAgent();
    const f = envFile("slowenv");
    let r = await cli(["apply", f, "--yes"]);
    expect(json(r.stdout).applied[0]).toMatchObject({ name: "slowenv", status: "building" });
    r = await cli(["sessions", "start", "hello", "-m", "x", "--env", "slowenv"]);
    expect(r.code).toBe(1);
    expect(r.stderr).toContain("Environment 'slowenv' is building. Its image is still building");
    expect(r.stderr).toContain("bobos environments get slowenv");
    expect(r.stderr).toContain("--wait");
  });

  it("--wait waits until the environment is ready, with progress on stderr", async () => {
    await setupAgent();
    const f = envFile("waitenv");
    const r = await cli(["apply", f, "--yes", "--wait"]);
    expect(r.code).toBe(0);
    expect(json(r.stdout).applied[0].name).toBe("waitenv");
    expect(r.stderr).toContain("environment waitenv is ready");
    const s = await cli(["sessions", "start", "hello", "-m", "x", "--env", "waitenv"]);
    expect(s.code).toBe(0);
  });

  it("--wait also waits when the definition is unchanged", async () => {
    const f = envFile("againenv");
    await cli(["apply", f, "--yes"]);
    const r = await cli(["apply", f, "--yes", "--wait"]);
    expect(r.code).toBe(0);
    expect(r.stderr).toContain("environment againenv is ready");
  });

  it("--wait fails with the end of the build log when the build fails", async () => {
    const r = await cli(["apply", envFile("broken-env"), "--yes", "--wait"]);
    expect(r.code).toBe(1);
    expect(r.stderr).toContain("The image of environment broken-env failed to build.");
    expect(r.stderr).toContain("E: Unable to locate package nope");
  });
});

describe("deployments", () => {
  const DEP = join(EXAMPLES, "scheduled", "deployments", "weekday-hello.md");

  it("applies a deployment file, also through bobos apply, and shows the plan", async () => {
    await setupAgent();
    let r = await cli(["deployments", "apply", DEP, "--dry-run"]);
    expect(r.code).toBe(0);
    expect(json(r.stdout).plan[0]).toMatchObject({ kind: "deployment", name: "weekday-hello", action: "create" });
    r = await cli(["deployments", "apply", DEP, "--yes", "-o", "table"]);
    expect(r.code).toBe(0);
    expect(r.stderr).toMatch(/Created deployment weekday-hello \(agent version 1\)/);
    const sent = mock.requests.filter((q) => q.path === "/v1/deployments/apply").at(-1)!;
    expect(sent.body).toMatchObject({ name: "weekday-hello", agent: "hello", schedule: { cron: "0 9 * * 1-5", timezone: "America/Chicago" },
      context: { audience: "new contributors", sentences: 3 } });
    expect(sent.body!.message).toMatch(/^Read the README/);
    r = await cli(["apply", join(EXAMPLES, "scheduled"), "--yes"]);
    expect(json(r.stdout).applied).toEqual([]);
    // `deployments apply` takes a folder of deployment files, and finds none in an agent folder.
    const dir = mkdtempSync(join(tmpdir(), "bobos-deps-"));
    writeFileSync(join(dir, "a.md"), "---\nname: dep-a\nagent: hello\nschedule: {cron: \"0 1 * * *\"}\n---\nA.");
    writeFileSync(join(dir, "b.md"), "---\nname: dep-b\nagent: hello\nschedule: {cron: \"0 2 * * *\"}\n---\nB.");
    writeFileSync(join(dir, "notes.md"), "# Notes, not a deployment");
    r = await cli(["deployments", "apply", dir, "--yes"]);
    expect(r.code).toBe(0);
    expect(json(r.stdout).applied.map((a: any) => a.name)).toEqual(["dep-a", "dep-b"]);
    r = await cli(["deployments", "apply", join(EXAMPLES, "scheduled", "deployments"), "--dry-run"]);
    expect(json(r.stdout).plan.map((p: any) => p.name)).toEqual(["weekday-hello"]);
    r = await cli(["deployments", "apply", join(EXAMPLES, "hello"), "--yes"]);
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/No deployments in/);
  });

  it("applies an agent and its deployment from one folder, and moves the deployment to a new agent version", async () => {
    const dir = mkdtempSync(join(tmpdir(), "bobos-dep-"));
    mkdirSync(join(dir, "agents", "sched"), { recursive: true });
    mkdirSync(join(dir, "deployments"));
    writeFileSync(join(dir, "agents", "sched", "agent.md"), "---\nname: sched\n---\nYou help.");
    writeFileSync(join(dir, "deployments", "sched-daily.md"), "---\nname: sched-daily\nagent: sched\nschedule: {cron: \"0 6 * * *\"}\n---\nCheck.");
    let r = await cli(["apply", dir, "--yes"]);
    expect(r.code).toBe(0);
    expect(json(r.stdout).applied.map((a: any) => `${a.kind}:${a.name}:${a.action}`)).toEqual(["agent:sched:create", "deployment:sched-daily:create"]);
    expect(json((await cli(["deployments", "get", "sched-daily"])).stdout).agent_version).toBe(1);
    writeFileSync(join(dir, "agents", "sched", "agent.md"), "---\nname: sched\n---\nYou help carefully.");
    r = await cli(["apply", dir, "--dry-run"]);
    expect(json(r.stdout).plan.map((p: any) => `${p.kind}:${p.action}:${(p.changes ?? []).join(",")}`)).toEqual([
      "agent:update:instructions", "deployment:update:agent_version"]);
    r = await cli(["apply", dir, "--yes"]);
    expect(r.code).toBe(0);
    expect(json((await cli(["deployments", "get", "sched-daily"])).stdout).agent_version).toBe(2);
    // With `agent_version:` in its header, the deployment keeps that version when the agent changes.
    writeFileSync(join(dir, "deployments", "sched-daily.md"), "---\nname: sched-daily\nagent: sched\nagent_version: 1\nschedule: {cron: \"0 6 * * *\"}\n---\nCheck.");
    writeFileSync(join(dir, "agents", "sched", "agent.md"), "---\nname: sched\n---\nYou help very carefully.");
    r = await cli(["apply", dir, "--yes"]);
    expect(r.code).toBe(0);
    const sent = mock.requests.filter((q) => q.path === "/v1/deployments/apply").at(-1)!;
    expect(sent.body!.agent_version).toBe(1);
    expect(json((await cli(["deployments", "get", "sched-daily"])).stdout).agent_version).toBe(1);
  });

  it("restores an archived agent in the same apply without moving or re-applying its deployment", async () => {
    const dir = mkdtempSync(join(tmpdir(), "bobos-dep-"));
    mkdirSync(join(dir, "agents", "keep"), { recursive: true });
    mkdirSync(join(dir, "deployments"));
    writeFileSync(join(dir, "agents", "keep", "agent.md"), "---\nname: keep\n---\nYou help.");
    writeFileSync(join(dir, "deployments", "keep-daily.md"), "---\nname: keep-daily\nagent: keep\nschedule: {cron: \"0 6 * * *\"}\n---\nCheck.");
    expect((await cli(["apply", dir, "--yes"])).code).toBe(0);
    await cli(["agents", "archive", "keep"]);
    // Alone, the deployment warns that its agent is archived.
    let r = await cli(["deployments", "apply", join(dir, "deployments"), "--dry-run"]);
    expect(json(r.stdout).plan[0]).toMatchObject({ action: "unchanged", warnings: ["agent keep is archived"] });
    // With its agent restored in the same apply: no warning, no version move, nothing applied to it.
    r = await cli(["apply", dir, "--dry-run"]);
    expect(json(r.stdout).plan).toEqual([
      expect.objectContaining({ kind: "agent", action: "update", changes: ["archived"], version: 1 }),
      expect.objectContaining({ kind: "deployment", action: "unchanged", warnings: [] }),
    ]);
    r = await cli(["apply", dir, "--yes", "-o", "table"]);
    expect(r.code).toBe(0);
    expect(r.stderr).toMatch(/Updated agent keep version 1/);
    expect(r.stderr).not.toMatch(/deployment keep-daily/);
    expect(json((await cli(["deployments", "get", "keep-daily"])).stdout).agent_version).toBe(1);
  });

  it("lists, gets, pauses, runs, unpauses and lists runs", async () => {
    await setupAgent();
    await cli(["deployments", "apply", DEP, "--yes"]);
    let r = await cli(["deployments", "list", "-o", "table"]);
    expect(r.stdout).toMatch(/weekday-hello\s+active\s+hello v1\s+0 9 \* \* 1-5 \(America\/Chicago\)/);
    r = await cli(["deployments", "get", "weekday-hello", "-o", "table"]);
    expect(r.stdout).toMatch(/Next runs:\s+2030-01-01T02:00:00Z, 2030-01-02T02:00:00Z/);
    expect(r.stdout).toMatch(/Read the README/);
    expect(r.stdout).toMatch(/context \(added to each run's first message\):\n\{\n  "audience": "new contributors",\n  "sentences": 3\n\}/);
    r = await cli(["deployments", "pause", "weekday-hello", "-o", "table"]);
    expect(r.stderr).toMatch(/Paused deployment weekday-hello/);
    expect(json((await cli(["deployments", "get", "weekday-hello"])).stdout).upcoming_runs_at).toEqual([]);
    r = await cli(["deployments", "run", "weekday-hello", "-o", "table"]);
    expect(r.code).toBe(0);
    const id = /Started session (\S+)\./.exec(r.stderr)![1];
    expect((await waitIdle(id)).agent).toBe("hello");
    r = await cli(["deployments", "runs", "weekday-hello"]);
    expect(json(r.stdout).runs[0]).toMatchObject({ trigger: "manual", session_id: id });
    expect(json((await cli(["deployments", "runs", "weekday-hello", "--failed"])).stdout).runs).toEqual([]);
    r = await cli(["deployments", "unpause", "weekday-hello"]);
    expect(json(r.stdout).state).toBe("active");
    r = await cli(["deployments", "archive", "weekday-hello"]);
    expect(json(r.stdout).state).toBe("archived");
    r = await cli(["deployments", "run", "weekday-hello"]);
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/archived/);
    const listed = json((await cli(["deployments", "list"])).stdout).deployments;
    expect(listed.find((d: any) => d.name === "weekday-hello").state).toBe("archived");
    expect((await cli(["deployments", "list", "-o", "table"])).stdout).not.toMatch(/weekday-hello/);
    expect((await cli(["deployments", "list", "--all", "-o", "table"])).stdout).toMatch(/weekday-hello\s+archived/);
  });
});

describe("resources", () => {
  it("lists, gets and archives agents", async () => {
    await cli(["apply", join(EXAMPLES, "hello"), "--yes"]);
    const list = json((await cli(["agents", "list"])).stdout);
    expect(list.agents.map((a: any) => a.name)).toContain("hello");
    const got = json((await cli(["agents", "get", "hello", "--version", "1"])).stdout);
    expect(got.definition.instructions).toMatch(/helpful assistant/);
    const arch = json((await cli(["agents", "archive", "hello"])).stdout);
    expect(arch).toEqual({ id: "hello", archived: true });
    await cli(["apply", join(EXAMPLES, "hello"), "--yes"]);
  });

  it("lists and archives environments", async () => {
    const list = json((await cli(["environments", "list"])).stdout);
    expect(list.environments.map((e: any) => e.name)).toContain("default");
    await cli(["apply", join(EXAMPLES, "environments", "python-dev.yaml"), "--yes"]);
    const r = await cli(["envs", "archive", "python-dev"]);
    expect(json(r.stdout)).toEqual({ name: "python-dev", archived: true });
  });

  it("sets a secret from stdin, from an env var, never prints it, and deletes it", async () => {
    let r = await cli(["secrets", "set", "MY_TOKEN"], { input: "piped-value\n" });
    expect(r.code).toBe(0);
    expect(mock.secrets.get("MY_TOKEN")?.value).toBe("piped-value");
    expect(r.stdout + r.stderr).not.toContain("piped-value");

    r = await cli(["secrets", "set", "OTHER", "--from-env", "SRC_VAR"], { env: { SRC_VAR: "from-env-value" } });
    expect(r.code).toBe(0);
    expect(mock.secrets.get("OTHER")?.value).toBe("from-env-value");
    expect(r.stdout + r.stderr).not.toContain("from-env-value");

    r = await cli(["secrets", "set", "OTHER", "--from-env", "UNSET_VAR_X"]);
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/UNSET_VAR_X is not set/);

    r = await cli(["secrets", "set", "bad-name"], { input: "x" });
    expect(r.code).toBe(1);

    const list = json((await cli(["secrets", "list"])).stdout);
    expect(list.secrets.map((s: any) => s.name)).toEqual(expect.arrayContaining(["MY_TOKEN", "OTHER"]));
    expect(JSON.stringify(list)).not.toContain("value");

    r = await cli(["secrets", "delete", "MY_TOKEN"]);
    expect(json(r.stdout)).toEqual({ name: "MY_TOKEN", deleted: true });
  });

  it("does not take a secret value as an argument", async () => {
    const r = await cli(["secrets", "set", "X_Y", "the-value"]);
    expect(r.code).toBe(1);
  });
});

describe("sessions", () => {
  it("needs BOB_API_KEY to start a session", async () => {
    mock.secrets.delete("BOB_API_KEY");
    await cli(["apply", join(EXAMPLES, "hello"), "--yes"]);
    const r = await cli(["sessions", "start", "hello", "-m", "hi"]);
    expect(r.code).toBe(1);
    expect(r.stderr).toContain("bobos secrets set BOB_API_KEY");
  });

  it("sends the push rule, and refuses a bad one before any request", async () => {
    await setupAgent();
    const posts = () => mock.requests.filter((q) => q.path === "/v1/sessions" && q.method === "POST");
    const before = posts().length;
    const repo = ["--repo", "https://github.com/a/b"];
    for (const args of [[...repo, "--push", "everything"], [...repo, "--read-only", "--push", "all"], ["--push", "off"]]) {
      const r = await cli(["sessions", "start", "hello", "-m", "x", ...args]);
      expect(r.code).toBe(1);
    }
    expect(posts().length).toBe(before);
    let r = await cli(["sessions", "start", "hello", "-m", "x", "--repo", "https://github.com/a/b", "--read-only"]);
    expect(r.code).toBe(0);
    expect(posts().at(-1)!.body!.repository).toEqual({ url: "https://github.com/a/b", push: "off" });
    r = await cli(["sessions", "start", "hello", "-m", "x", "--repo", "https://github.com/a/b", "--push", "session", "-o", "table"]);
    expect(posts().at(-1)!.body!.repository).toEqual({ url: "https://github.com/a/b", push: "session" });
    expect(r.stdout + r.stderr).toContain("push: session");
  });

  it("starts, follows, sends, and gets the result", async () => {
    await setupAgent();
    let r = await cli([
      "sessions", "start", "hello", "-m", "first task",
      "--repo", "https://github.com/octocat/Hello-World", "--ref", "master", "--title", "T",
    ]);
    expect(r.code).toBe(0);
    const s = json(r.stdout);
    expect(s).toMatchObject({ agent: "hello", repository: { url: "https://github.com/octocat/Hello-World", ref: "master" }, title: "T" });
    const body = mock.requests.filter((q) => q.path === "/v1/sessions" && q.method === "POST").at(-1)!.body;
    expect(body).toEqual({ agent: "hello", message: "first task", title: "T", repository: { url: "https://github.com/octocat/Hello-World", ref: "master" } });
    r = await cli(["sessions", "get", s.id, "-o", "table"]);
    expect(r.stdout).toContain("https://github.com/octocat/Hello-World @ master");

    expect((await waitIdle(s.id)).reason).toBe("end_turn");

    // events: paged (the mock returns 3 per page) and complete.
    r = await cli(["sessions", "events", s.id]);
    const evs = json(r.stdout);
    expect(evs.events.map((e: any) => e.seq)).toEqual(Array.from({ length: evs.last_seq }, (_, i) => i + 1));
    expect(evs.events.map((e: any) => e.type)).toContain("turn.completed");

    r = await cli(["sessions", "events", s.id, "--after", "5"]);
    expect(json(r.stdout).events[0].seq).toBe(6);

    r = await cli(["sessions", "send", s.id, "slow one"]);
    expect(json(r.stdout).state).toBe("running");
    r = await cli(["sessions", "send", s.id, "third"]);
    expect(r.code).toBe(1);
    expect(r.stderr).toContain("running a turn");
    await cli(["sessions", "interrupt", s.id]);
    r = await cli(["sessions", "send", s.id, "second task"]);
    expect(r.code).toBe(0);
    await waitIdle(s.id);

    r = await cli(["sessions", "result", s.id]);
    const res = json(r.stdout);
    expect(res.answer).toBe("Done: second task");
    expect(res.workspace.patch).toBeUndefined();
    expect(mock.requests.at(-1)!.path).toBe(`/v1/sessions/${s.id}/result`);

    r = await cli(["sessions", "result", s.id, "--patch"]);
    expect(json(r.stdout).workspace.patch).toContain("diff --git");

    r = await cli(["sessions", "list", "--agent", "hello"]);
    expect(json(r.stdout).sessions.map((x: any) => x.id)).toContain(s.id);

    r = await cli(["sessions", "push", s.id]);
    expect(r.code).toBe(0);
    await waitIdle(s.id);

    r = await cli(["sessions", "archive", s.id]);
    expect(json(r.stdout)).toMatchObject({ state: "ended", reason: "archived" });
  });

  it("forks a session, and checks --agent-version before any request", async () => {
    await setupAgent();
    const s = json((await cli(["sessions", "start", "hello", "-m", "x", "--title", "Review"])).stdout);
    await waitIdle(s.id);
    const forks = () => mock.requests.filter((q) => q.path === `/v1/sessions/${s.id}/fork`);
    let r = await cli(["sessions", "fork", s.id, "--agent-version", "newest"]);
    expect(r.code).toBe(1);
    expect(r.stderr).toContain("use a number or latest");
    expect(forks().length).toBe(0);

    r = await cli(["sessions", "fork", s.id, "-o", "table"]);
    expect(r.code).toBe(0);
    expect(forks().at(-1)!.body).toEqual({});
    expect(r.stderr).toContain(`Forked ${s.id} to session`);
    expect(r.stderr).toContain("(idle, hello version 1)");

    r = await cli(["sessions", "fork", s.id, "--agent-version", "latest", "--env", "default", "--title", "T2",
      "-m", "go on", "--empty"]);
    expect(r.code).toBe(0);
    expect(forks().at(-1)!.body).toEqual({ agent_version: "latest", environment: "default", title: "T2", message: "go on", empty: true });
    const f = json(r.stdout);
    expect(f).toMatchObject({ title: "T2", state: "running", forked_from: { session: s.id } });
    await waitIdle(f.id);
    r = await cli(["sessions", "get", f.id, "-o", "table"]);
    expect(r.stdout).toContain(`Forked from`);
    expect(r.stdout).toContain(`${s.id} (at event`);
    r = await cli(["sessions", "events", f.id, "-o", "table"]);
    expect(r.stdout).toContain(`forked from session ${s.id} at event`);
    r = await cli(["sessions", "events", s.id, "-o", "table"]);
    expect(r.stdout).toContain(`forked to session ${f.id}`);
  });

  it("restarts a session, and checks --agent-version before any request", async () => {
    await setupAgent();
    const s = json((await cli(["sessions", "start", "hello", "-m", "slow work"])).stdout);
    const restarts = () => mock.requests.filter((q) => q.path === `/v1/sessions/${s.id}/restart`);
    let r = await cli(["sessions", "restart", s.id, "--agent-version", "0"]);
    expect(r.code).toBe(1);
    expect(r.stderr).toContain("use a number or latest");
    expect(restarts().length).toBe(0);
    r = await cli(["sessions", "restart", s.id, "-o", "table"]);
    expect(r.code).toBe(0);
    expect(restarts().at(-1)!.body).toEqual({});
    expect(r.stderr).toContain(`Restarted session ${s.id} (idle (restarted), hello version 1)`);
    r = await cli(["sessions", "restart", s.id, "--agent-version", "latest", "-m", "go on"]);
    expect(r.code).toBe(0);
    expect(restarts().at(-1)!.body).toEqual({ agent_version: "latest", message: "go on" });
    expect(json(r.stdout)).toMatchObject({ state: "running" });
    await waitIdle(s.id);
    r = await cli(["sessions", "events", s.id, "-o", "table"]);
    expect(r.stdout).toContain("· idle (restarted)");
  });

  it("deletes a session only with --yes", async () => {
    await setupAgent();
    const s = json((await cli(["sessions", "start", "hello", "-m", "x"])).stdout);
    await waitIdle(s.id);
    const before = mock.requests.length;
    let r = await cli(["sessions", "delete", s.id]);
    expect(r.code).toBe(1);
    expect(r.stderr).toContain(`Deleting the session ${s.id} cannot be undone. Add --yes to confirm.`);
    expect(mock.requests.length).toBe(before);
    r = await cli(["sessions", "delete", s.id, "--yes", "-o", "table"]);
    expect(r.code).toBe(0);
    expect(r.stderr).toContain(`Success: Deleted session ${s.id}.`);
    expect(mock.requests.at(-1)).toMatchObject({ method: "DELETE", path: `/v1/sessions/${s.id}` });
    expect(mock.sessions.has(s.id)).toBe(false);
    r = await cli(["sessions", "delete", s.id, "-y"]);
    expect(r.code).toBe(1);
    expect(r.stderr).toContain(`Session "${s.id}" not found.`);
  });

  it("follows events as JSON lines until the session ends", async () => {
    await setupAgent();
    const s = json((await cli(["sessions", "start", "hello", "-m", "go delay"])).stdout);
    const follow = cli(["sessions", "events", s.id, "--follow"]);
    await new Promise((r) => setTimeout(r, 1600));
    await waitIdle(s.id);
    await cli(["sessions", "archive", s.id]);
    const r = await follow;
    expect(r.code).toBe(0);
    const lines = r.stdout.trim().split("\n").map((l) => JSON.parse(l));
    expect(lines.some((e) => e.type === "agent.message_delta")).toBe(true);
    expect(lines.at(-1)).toMatchObject({ type: "session.state", data: { state: "ended" } });
    const stored = lines.filter((e) => typeof e.seq === "number").map((e) => e.seq);
    expect(stored).toEqual([...new Set(stored)].sort((a, b) => a - b));
  });

  it("interrupts a turn", async () => {
    await setupAgent();
    const s = json((await cli(["sessions", "start", "hello", "-m", "slow work"])).stdout);
    const r = await cli(["sessions", "interrupt", s.id]);
    expect(json(r.stdout)).toMatchObject({ state: "idle", reason: "interrupted" });
  });

  it("approves and denies", async () => {
    await setupAgent();
    const s = json((await cli(["sessions", "start", "hello", "-m", "this needs approval"])).stdout);
    let got = await waitIdle(s.id);
    expect(got.reason).toBe("awaiting_approval");
    const appr = got.pending_approvals[0].id;
    let r = await cli(["sessions", "approve", s.id, appr]);
    expect(r.code).toBe(0);
    expect((await waitIdle(s.id)).reason).toBe("end_turn");
    expect(json((await cli(["sessions", "result", s.id])).stdout).answer).toBe("Tests pass.");

    await cli(["sessions", "send", s.id, "again needs approval"]);
    got = await waitIdle(s.id);
    r = await cli(["sessions", "deny", s.id, got.pending_approvals[0].id]);
    expect(r.code).toBe(0);
    await waitIdle(s.id);
    expect(json((await cli(["sessions", "result", s.id])).stdout).answer).toBe("I did not run the tests.");
    r = await cli(["sessions", "approve", s.id, "appr_nope"]);
    expect(r.code).toBe(1);
  });
});

describe("ids in URLs", () => {
  const WEIRD = "call/ab+cd==?x y";
  const ENCODED = "call%2Fab%2Bcd%3D%3D%3Fx%20y";

  it("percent-encodes every path segment", async () => {
    const before = mock.requests.length;
    await cli(["agents", "get", WEIRD]);
    await cli(["agents", "versions", WEIRD]);
    await cli(["environments", "get", WEIRD]);
    await cli(["sessions", "get", WEIRD]);
    await cli(["sessions", "events", WEIRD]);
    await cli(["sessions", "result", WEIRD]);
    await cli(["sessions", "interrupt", WEIRD]);
    await cli(["secrets", "delete", "A_B"]);
    const urls = mock.requests.slice(before).map((r) => r.rawUrl);
    expect(urls.slice(0, 7)).toEqual([
      `/v1/agents/${ENCODED}`,
      `/v1/agents/${ENCODED}/versions`,
      `/v1/environments/${ENCODED}`,
      `/v1/sessions/${ENCODED}`,
      `/v1/sessions/${ENCODED}/events?after=0&limit=500`,
      `/v1/sessions/${ENCODED}/result?patch=false`,
      `/v1/sessions/${ENCODED}/interrupt`,
    ]);
  });

  it("approves an approval id with / + = ? and a space, and shows it without the model's tool call id", async () => {
    await setupAgent();
    const s = json((await cli(["sessions", "start", "hello", "-m", "weird needs approval"])).stdout);
    await waitIdle(s.id);
    const c = await cli(["sessions", "connect", s.id], { input: "" });
    expect(c.stdout).toContain(`? approval ${WEIRD}: execute_command npm test`);
    expect(c.stdout).not.toContain("toolu_");
    const r = await cli(["sessions", "approve", s.id, WEIRD]);
    expect(r.code).toBe(0);
    expect(mock.requests.at(-1)!.rawUrl).toBe(`/v1/sessions/${s.id}/approvals/${ENCODED}`);
    expect((await waitIdle(s.id)).reason).toBe("end_turn");
  });
});

describe("sessions connect", () => {
  it("replays, follows, sends piped lines one per idle turn, and returns", async () => {
    await setupAgent();
    const s = json((await cli(["sessions", "start", "hello", "-m", "one"])).stdout);
    const r = await cli(["sessions", "connect", s.id], { input: "two\nthree\n" });
    expect(r.code).toBe(0);
    expect(r.stdout).toContain(`Connected to ${s.id}`);
    expect(r.stdout).toContain("you> one");
    expect(r.stdout).toContain("> read_file README.md");
    expect(r.stdout).toContain("bob> Done: one");
    expect(r.stdout).toContain("you> two");
    expect(r.stdout).toContain("bob> Done: two");
    expect(r.stdout).toContain("bob> Done: three");
    // Each answer is printed once, although it was streamed as deltas.
    expect(r.stdout.split("bob> Done: three").length).toBe(2);
    expect(r.stdout).not.toContain("Detached");
  });

  it("reconnects from the last seq when the stream drops", async () => {
    const flaky = await startMockServer({ dropStreamAfter: 2 });
    const e = { BOBOS_HOME: tempHome(), BOBOS_API_URL: flaky.url, BOBOS_API_TOKEN: flaky.token };
    await runCli(["secrets", "set", "BOB_API_KEY"], { input: "k", env: e });
    await runCli(["apply", join(EXAMPLES, "hello"), "--yes"], { env: e });
    const s = json((await runCli(["sessions", "start", "hello", "-m", "drop delay"], { env: e })).stdout);
    const r = await runCli(["sessions", "connect", s.id], { env: e, input: "" });
    await flaky.close();
    expect(r.code).toBe(0);
    expect(flaky.streamConnections).toBeGreaterThan(1);
    expect(r.stdout).toContain("bob> Done: drop delay");
    expect(r.stdout.split("· idle (end_turn)").length).toBe(2);
    expect(r.stdout).toContain("connecting again after event");
  });

  it("prints the approval and how to answer it when it cannot ask", async () => {
    await setupAgent();
    const s = json((await cli(["sessions", "start", "hello", "-m", "needs approval"])).stdout);
    const r = await cli(["sessions", "connect", s.id], { input: "" });
    expect(r.code).toBe(0);
    expect(r.stdout).toMatch(/\? approval appr_\d+: execute_command npm test/);
    expect(r.stdout).toMatch(/bobos sessions approve\|deny/);
  });

  it("says that an ended session has ended", async () => {
    await setupAgent();
    const s = json((await cli(["sessions", "start", "hello", "-m", "x"])).stdout);
    await waitIdle(s.id);
    await cli(["sessions", "archive", s.id]);
    const r = await cli(["sessions", "connect", s.id]);
    expect(r.code).toBe(0);
    expect(r.stdout).toContain("The session has ended (archived).");
  });

  it("starts and connects with --connect", async () => {
    await setupAgent();
    const r = await cli(["sessions", "start", "hello", "-m", "quick", "--connect"]);
    expect(r.code).toBe(0);
    expect(r.stdout).toContain("bob> Done: quick");
  });
});
