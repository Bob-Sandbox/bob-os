import { existsSync, mkdirSync, mkdtempSync, readFileSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { loadDefinitions, loadDeployment, loadMemoryStore } from "../src/lib/manifest.js";
import { checkMemoryStores, exportTarget, memoryPath, memoryPrefix, memoryUrlPath, parseMemoryFlag, scanFolder } from "../src/lib/memory.js";
import { formatEvent } from "../src/lib/render.js";
import { runCli, tempHome } from "./helpers.js";
import { startMockServer, type MockServer } from "./mock-server.js";

const EXAMPLES = resolve(import.meta.dirname, "..", "..", "examples");
const tmp = () => mkdtempSync(join(tmpdir(), "bobos-mem-"));
function write(dir: string, rel: string, text: string | Buffer): string {
  const p = join(dir, rel);
  mkdirSync(dirname(p), { recursive: true });
  writeFileSync(p, text);
  return p;
}

describe("memory paths", () => {
  it("adds the leading / and encodes each segment for the URL", () => {
    expect(memoryPath("notes/a.md")).toBe("/notes/a.md");
    expect(memoryUrlPath("/notes/a_b.md")).toBe("notes/a_b.md");
    expect(memoryPrefix(undefined)).toBe("/");
    expect(memoryPrefix("notes")).toBe("/notes/");
    expect(memoryPrefix("/notes/")).toBe("/notes/");
  });

  it("refuses paths that could leave the store in the URL or break the contract rules", () => {
    for (const bad of ["/../x", "/a/../../b", "/a/./b", "/a//b", "/.bobos-memory-store", "/a b", "/a/%2E%2E", `/${"a/".repeat(16)}b`, `/${"a".repeat(512)}`]) {
      expect(() => memoryUrlPath(bad), bad).toThrow(/Invalid memory path/);
    }
  });
});

describe("--memory", () => {
  it("parses a store with and without its access", () => {
    expect(parseMemoryFlag("team-notes")).toEqual({ store: "team-notes" });
    expect(parseMemoryFlag("team-notes:read_only")).toEqual({ store: "team-notes", access: "read_only" });
    expect(parseMemoryFlag("x:read_write")).toEqual({ store: "x", access: "read_write" });
  });

  it("refuses a bad suffix, an empty store and a bad name", () => {
    expect(() => parseMemoryFlag("x:ro")).toThrow(/must be read_only or read_write/);
    expect(() => parseMemoryFlag("x:")).toThrow(/must be read_only or read_write/);
    expect(() => parseMemoryFlag(":read_only")).toThrow(/name a store/);
    expect(() => parseMemoryFlag("Team")).toThrow(/Invalid --memory store/);
  });
});

describe("memory_stores in a deployment", () => {
  it("passes through loadDeployment, with a shape check", () => {
    const d = tmp();
    const ok = write(d, "deployments/n.md", "---\nname: n\nagent: a\nschedule: {cron: \"0 2 * * *\"}\nmemory_stores:\n  - store: team-notes\n  - {store: docs, access: read_only, instructions: Read first.}\n---\nGo.");
    expect(loadDeployment(ok).payload.memory_stores).toEqual([
      { store: "team-notes" },
      { store: "docs", access: "read_only", instructions: "Read first." },
    ]);
    const bad = (ms: string) => write(d, "deployments/bad.md", `---\nname: b\nagent: a\nschedule: {cron: "0 2 * * *"}\nmemory_stores: ${ms}\n---\nGo.`);
    expect(() => loadDeployment(bad("team-notes"))).toThrow(/must be a list/);
    expect(() => loadDeployment(bad("[{store: a}, {store: a}]"))).toThrow(/names the store "a" twice/);
    expect(() => loadDeployment(bad("[{store: a, access: rw}]"))).toThrow(/use read_write or read_only/);
    expect(() => loadDeployment(bad("[{store: a, mode: x}]"))).toThrow(/unknown key "mode"/);
    expect(() => checkMemoryStores(Array.from({ length: 9 }, (_, i) => ({ store: `s${i}` })), "x")).toThrow(/the limit is 8/);
  });
});

describe("memory store definitions", () => {
  it("loads memory/*.yaml first in a project folder, and a single memory/<name>.yaml", () => {
    const d = tmp();
    write(d, "agents/a/agent.md", "---\nname: a\n---\nA");
    write(d, "environments/e.yaml", "name: e\n");
    write(d, "memory/notes.yaml", "name: notes\ndescription: Team notes.\n");
    write(d, "deployments/n.md", "---\nname: n\nagent: a\nschedule: {cron: \"0 2 * * *\"}\n---\nGo.");
    const defs = loadDefinitions(d);
    expect(defs.map((x) => `${x.kind}:${x.name}`)).toEqual(["memory_store:notes", "environment:e", "agent:a", "deployment:n"]);
    expect(defs[0].payload).toEqual({ name: "notes", description: "Team notes." });
    expect(loadDefinitions(join(d, "memory", "notes.yaml"))[0].kind).toBe("memory_store");
    expect(loadDefinitions(join(d, "environments", "e.yaml"))[0].kind).toBe("environment");
    expect(loadDefinitions(join(EXAMPLES, "memory", "team-notes.yaml"))[0]).toMatchObject({ kind: "memory_store", name: "team-notes" });
  });

  it("refuses unknown keys, a bad name, a long description and two stores with one name", () => {
    const d = tmp();
    expect(() => loadMemoryStore(write(d, "memory/a.yaml", "name: a\nsize: 3\n"))).toThrow(/unknown key "size"/);
    expect(() => loadMemoryStore(write(d, "memory/b.yaml", "name: Team_Notes\n"))).toThrow(/needs a "name" of lowercase/);
    expect(() => loadMemoryStore(write(d, "memory/c.yaml", "description: x\n"))).toThrow(/needs a "name"/);
    expect(() => loadMemoryStore(write(d, "memory/d.yaml", `name: d\ndescription: ${"x".repeat(2001)}\n`))).toThrow(/at most 2,000/);
    const e = tmp();
    write(e, "memory/one.yaml", "name: same\n");
    write(e, "memory/two.yaml", "name: same\n");
    expect(() => loadDefinitions(e)).toThrow(/Two memory stores are named "same"/);
  });
});

describe("import scan", () => {
  it("skips dot files and folders silently, and reports links, large, binary and badly named files", () => {
    const d = tmp();
    write(d, "a.md", "A");
    write(d, "notes/b.md", "B");
    write(d, ".hidden", "x");
    write(d, ".git/config", "x");
    write(d, "notes/.DS_Store", "x");
    write(d, "big.md", "x".repeat(102_401));
    write(d, "bin.dat", Buffer.from([0xff, 0xfe, 0x00, 0x01]));
    write(d, "bad name.md", "x");
    symlinkSync(join(d, "a.md"), join(d, "link.md"));
    const r = scanFolder(d);
    expect(r.files).toEqual([{ path: "/a.md", content: "A" }, { path: "/notes/b.md", content: "B" }]);
    expect(r.skipped).toEqual([
      { path: "/bad name.md", reason: expect.stringMatching(/^invalid path/) },
      { path: "/big.md", reason: "larger than 100 KB" },
      { path: "/bin.dat", reason: "not UTF-8 text" },
      { path: "/link.md", reason: "not a regular file" },
    ]);
  });
});

describe("export target", () => {
  it("writes under the folder and refuses anything that would leave it", () => {
    const d = tmp();
    expect(exportTarget(d, "/notes/a.md")).toBe(join(d, "notes", "a.md"));
    expect(existsSync(join(d, "notes"))).toBe(true);
    expect(() => exportTarget(d, "/../evil.md")).toThrow(/Refusing to export/);
    expect(() => exportTarget(d, "/a/../../evil.md")).toThrow(/Refusing to export/);
    expect(() => exportTarget(d, "notes/a.md")).toThrow(/must start with \//);
    const outside = tmp();
    symlinkSync(outside, join(d, "out"));
    expect(() => exportTarget(d, "/out/x.md")).toThrow(/outside/);
  });
});

describe("memory events", () => {
  it("formats memory.updated, memory.refused and memory.conflict", () => {
    const ev = (type: string, data: Record<string, unknown>) => formatEvent({ type, data })!.replace(/\x1b\[[0-9;]*m/g, "");
    expect(ev("memory.updated", { store: "notes", created: ["/a.md"], updated: ["/b.md", "/c.md"], deleted: [] }))
      .toBe("· memory notes: created /a.md; updated /b.md, /c.md");
    expect(ev("memory.refused", { store: "notes", path: "/x.bin", reason: "not UTF-8 text" })).toBe("! memory notes: refused /x.bin (not UTF-8 text)");
    expect(ev("memory.refused", { store: "notes", reason: "store_full" })).toBe("! memory notes: refused (store_full)");
    expect(ev("memory.conflict", { store: "notes", path: "/a.md" }))
      .toBe("! memory notes: conflict on /a.md; the store changed first and keeps its version");
  });
});

describe("bobos memory (against the mock server)", () => {
  let mock: MockServer;
  let env: Record<string, string>;
  const cli = (args: string[], opts: { input?: string } = {}) => runCli(args, { input: opts.input, env });
  const json = (s: string) => JSON.parse(s);
  const last = (method: string, path: string) => mock.requests.filter((q) => q.method === method && q.path === path).at(-1);

  beforeAll(async () => {
    mock = await startMockServer();
    env = { BOBOS_HOME: tempHome(), BOBOS_API_URL: mock.url, BOBOS_API_TOKEN: mock.token };
  });
  afterAll(() => mock.close());

  it("applies stores first, with a plan, and reports unchanged and updated", async () => {
    const d = tmp();
    write(d, "agents/m/agent.md", "---\nname: m\n---\nM");
    write(d, "memory/team.yaml", "name: team\ndescription: One.\n");
    let r = await cli(["apply", d, "--dry-run", "-o", "table"]);
    expect(r.stdout).toMatch(/^\+ memory store team \(create\)\n\+ agent m \(create\)/);
    expect(mock.memoryStores.has("team")).toBe(false);
    r = await cli(["apply", d, "--yes"]);
    expect(r.code).toBe(0);
    expect(json(r.stdout).applied.map((a: any) => `${a.kind}:${a.name}:${a.action}`)).toEqual(["memory_store:team:create", "agent:m:create"]);
    expect(last("POST", "/v1/memory_stores/apply")!.body).toEqual({ name: "team", description: "One." });
    r = await cli(["apply", join(d, "memory", "team.yaml"), "--yes"]);
    expect(json(r.stdout)).toMatchObject({ applied: [], plan: [{ kind: "memory_store", action: "unchanged" }] });
    write(d, "memory/team.yaml", "name: team\ndescription: Two.\n");
    r = await cli(["apply", join(d, "memory", "team.yaml"), "--yes", "-o", "table"]);
    expect(r.stdout).toContain("~ memory store team (update: definition)");
    expect(r.stderr).toContain("Updated memory store team");
  });

  it("refuses an invalid store file before any request", async () => {
    const d = tmp();
    write(d, "memory/x.yaml", "name: x\nkind: notes\n");
    const before = mock.requests.length;
    const r = await cli(["apply", d, "--yes"]);
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/unknown key "kind"/);
    expect(mock.requests.length).toBe(before);
  });

  it("puts, lists, cats, versions, restores and removes memories", async () => {
    await cli(["apply", join(EXAMPLES, "memory", "team-notes.yaml"), "--yes"]);
    let r = await cli(["memory", "put", "team-notes", "conventions/style.md"], { input: "Use tabs.\n" });
    expect(r.code).toBe(0);
    expect(json(r.stdout)).toMatchObject({ path: "/conventions/style.md", size: 10 });
    expect(last("PUT", "/v1/memory_stores/team-notes/memories/conventions/style.md")!.body).toEqual({ content: "Use tabs.\n" });

    const f = write(tmp(), "n.md", "Two\n");
    r = await cli(["memory", "put", "team-notes", "/conventions/style.md", "--file", f, "--if-sha", "nope", "-o", "table"]);
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/sha256/);
    const sha = mock.memoryStores.get("team-notes")!.memories.get("/conventions/style.md")!.sha256;
    r = await cli(["memory", "put", "team-notes", "/conventions/style.md", "--file", f, "--if-sha", sha, "-o", "table"]);
    expect(r.stderr).toContain("Saved /conventions/style.md in team-notes (4 B).");
    expect(last("PUT", "/v1/memory_stores/team-notes/memories/conventions/style.md")!.body).toEqual({ content: "Two\n", precondition_sha256: sha });
    await cli(["memory", "put", "team-notes", "top.md"], { input: "Top" });

    r = await cli(["memory", "cat", "team-notes", "/conventions/style.md"]);
    expect(r.stdout).toBe("Two\n");
    r = await cli(["memory", "cat", "team-notes", "/conventions/style.md", "--json", "content,path"]);
    expect(json(r.stdout)).toEqual({ content: "Two\n", path: "/conventions/style.md" });

    r = await cli(["memory", "ls", "team-notes"]);
    expect(json(r.stdout).memories.map((m: any) => m.path)).toEqual(["/conventions/style.md", "/top.md"]);
    expect(last("GET", "/v1/memory_stores/team-notes/memories")!.rawUrl).toContain("path_prefix=%2F");
    r = await cli(["memory", "ls", "team-notes", "--depth", "1", "-o", "table"]);
    expect(r.stdout).toMatch(/PATH\s+SIZE\s+UPDATED\n.*\n\s*\/conventions\/\s*\n\s*\/top\.md\s+3 B/);
    r = await cli(["memory", "ls", "team-notes", "conventions"]);
    expect(last("GET", "/v1/memory_stores/team-notes/memories")!.rawUrl).toContain("path_prefix=%2Fconventions%2F");
    expect((await cli(["memory", "ls", "team-notes", "--depth", "2"])).stderr).toMatch(/Invalid --depth 2/);

    r = await cli(["memory", "versions", "team-notes", "conventions/style.md"]);
    const versions = json(r.stdout).versions;
    expect(versions.map((v: any) => v.operation)).toEqual(["update", "create"]);
    expect(last("GET", "/v1/memory_stores/team-notes/versions")!.rawUrl).toContain("path=%2Fconventions%2Fstyle.md");
    await cli(["memory", "versions", "team-notes", "--limit", "1"]);
    expect(last("GET", "/v1/memory_stores/team-notes/versions")!.rawUrl).toContain("limit=1");
    expect((await cli(["memory", "versions", "team-notes", "--limit", "x"])).stderr).toMatch(/Invalid --limit x/);
    r = await cli(["memory", "versions", "team-notes", "-o", "table"]);
    expect(r.stdout).toMatch(/ID\s+PATH\s+OPERATION\s+BY\s+SIZE\s+CREATED/);

    r = await cli(["memory", "restore", "team-notes", versions[1].id, "-o", "table"]);
    expect(r.stderr).toContain(`Restored /conventions/style.md in team-notes from version ${versions[1].id}.`);
    expect((await cli(["memory", "cat", "team-notes", "conventions/style.md"])).stdout).toBe("Use tabs.\n");

    r = await cli(["memory", "rm", "team-notes", "/top.md"]);
    expect(json(r.stdout)).toEqual({ store: "team-notes", path: "/top.md", deleted: true });
    expect(last("DELETE", "/v1/memory_stores/team-notes/memories/top.md")).toBeDefined();
  });

  it("refuses a path with .. before any request", async () => {
    const before = mock.requests.length;
    for (const args of [["rm", "team-notes", "/../../x"], ["cat", "team-notes", "a/../../b"], ["put", "team-notes", ".."]]) {
      const r = await cli(["memory", ...args], { input: "x" });
      expect(r.code).toBe(1);
      expect(r.stderr).toMatch(/Invalid memory path/);
    }
    expect((await cli(["memory", "get", ".."])).stderr).toMatch(/Invalid store name/);
    expect((await cli(["memory", "restore", "team-notes", ".."])).stderr).toMatch(/Invalid version id/);
    expect(mock.requests.length).toBe(before);
  });

  it("refuses content that is not UTF-8 or larger than 100 KB", async () => {
    const d = tmp();
    let r = await cli(["memory", "put", "team-notes", "/b.md", "--file", write(d, "b", Buffer.from([0xc3, 0x28]))]);
    expect(r.stderr).toMatch(/not UTF-8 text/);
    r = await cli(["memory", "put", "team-notes", "/b.md", "--file", write(d, "c", "x".repeat(102_401))]);
    expect(r.stderr).toMatch(/at most 100 KB/);
  });

  it("imports a folder and reports what it skipped", async () => {
    await cli(["apply", write(tmp(), "memory/imp.yaml", "name: imp\n"), "--yes"]);
    const d = tmp();
    write(d, "a.md", "A");
    write(d, "sub/b.md", "B");
    write(d, ".git/HEAD", "x");
    write(d, "big.md", "x".repeat(102_401));
    let r = await cli(["memory", "import", "imp", d]);
    expect(r.code).toBe(0);
    expect(json(r.stdout)).toEqual({ store: "imp", imported: ["/a.md", "/sub/b.md"], skipped: [{ path: "/big.md", reason: "larger than 100 KB" }] });
    expect([...mock.memoryStores.get("imp")!.memories.keys()].sort()).toEqual(["/a.md", "/sub/b.md"]);
    r = await cli(["memory", "import", "imp", d, "-o", "table"]);
    expect(r.stderr).toContain("skipped /big.md: larger than 100 KB");
    expect(r.stderr).toContain("Imported 2 memories into imp; skipped 1 file.");
  });

  it("exports every memory, and refuses a hostile path from the server before writing", async () => {
    const out = join(tmp(), "out");
    let r = await cli(["memory", "export", "imp", out]);
    expect(r.code).toBe(0);
    expect(json(r.stdout)).toMatchObject({ store: "imp", exported: ["/a.md", "/sub/b.md"] });
    expect(readFileSync(join(out, "sub", "b.md"), "utf8")).toBe("B");

    const st = mock.memoryStores.get("imp")!;
    st.memories.set("/../../escape.md", { path: "/../../escape.md", content: "x", size: 1, sha256: "s", version: "v", updated_at: "" });
    const out2 = join(tmp(), "deep", "out");
    r = await cli(["memory", "export", "imp", out2]);
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/Refusing to export the memory "\/\.\.\/\.\.\/escape\.md".*Nothing was written/);
    expect(existsSync(out2)).toBe(false);
    expect(existsSync(join(out2, "..", "..", "escape.md"))).toBe(false);
    st.memories.delete("/../../escape.md");
  });

  it("lists and gets stores, redacts and deletes only with --yes, and archives", async () => {
    let r = await cli(["memory", "list"]);
    expect(json(r.stdout).memory_stores.map((s: any) => s.name)).toEqual(expect.arrayContaining(["team-notes", "imp"]));
    r = await cli(["memory", "list", "-o", "table"]);
    expect(r.stdout).toMatch(/NAME\s+MEMORIES\s+SIZE\s+DESCRIPTION\s+UPDATED/);
    r = await cli(["memory", "get", "team-notes", "-o", "table"]);
    expect(r.stdout).toMatch(/Name:\s+team-notes/);
    expect(r.stdout).toMatch(/Memories:\s+1/);

    const versions = json((await cli(["memory", "versions", "team-notes", "/conventions/style.md"])).stdout).versions;
    const old = versions.at(-1).id;
    r = await cli(["memory", "redact", "team-notes", old]);
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/Add --yes to confirm/);
    expect(last("POST", `/v1/memory_stores/team-notes/versions/${old}/redact`)).toBeUndefined();
    r = await cli(["memory", "redact", "team-notes", old, "--yes"]);
    expect(json(r.stdout)).toMatchObject({ id: old, redacted_at: expect.any(String) });

    r = await cli(["memory", "archive", "imp", "-o", "table"]);
    expect(r.stderr).toContain("Archived memory store imp.");
    expect(json((await cli(["memory", "list"])).stdout).memory_stores.map((s: any) => s.name)).not.toContain("imp");
    r = await cli(["memory", "list", "--all"]);
    expect(last("GET", "/v1/memory_stores")!.rawUrl).toContain("include_archived=true");

    r = await cli(["memory", "delete", "imp"]);
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/cannot be undone\. Add --yes to confirm/);
    expect(mock.memoryStores.has("imp")).toBe(true);
    r = await cli(["memory", "delete", "imp", "--yes"]);
    expect(json(r.stdout)).toEqual({ name: "imp", deleted: true });
    expect(mock.memoryStores.has("imp")).toBe(false);
  });

  it("attaches stores to a session with --memory and shows them", async () => {
    await cli(["secrets", "set", "BOB_API_KEY"], { input: "k\n" });
    await cli(["apply", join(EXAMPLES, "hello"), "--yes"]);
    let r = await cli(["sessions", "start", "hello", "-m", "hi", "--memory", "team-notes:read_only", "--memory", "team"]);
    expect(r.code).toBe(0);
    expect(last("POST", "/v1/sessions")!.body!.memory_stores).toEqual([{ store: "team-notes", access: "read_only" }, { store: "team" }]);
    const id = json(r.stdout).id;
    r = await cli(["sessions", "get", id, "-o", "table"]);
    expect(r.stdout).toMatch(/Memory:\s+team-notes \(read_only\), team \(read_write\)/);
    r = await cli(["sessions", "start", "hello", "-m", "hi", "--memory", "team-notes", "-o", "table"]);
    expect(r.stderr).toMatch(/Started session \S+ \(\S+, memory: team-notes \(read_write\)\)/);

    const before = mock.requests.length;
    r = await cli(["sessions", "start", "hello", "-m", "hi", "--memory", "team-notes:rw"]);
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/^Error: Invalid --memory "team-notes:rw": .*must be read_only or read_write/);
    expect(r.stderr).not.toMatch(/\n\s+at /);
    expect(mock.requests.length).toBe(before);

    r = await cli(["sessions", "start", "hello", "-m", "hi"]);
    expect(last("POST", "/v1/sessions")!.body).not.toHaveProperty("memory_stores");
    r = await cli(["sessions", "get", json(r.stdout).id, "-o", "table"]);
    expect(r.stdout).not.toMatch(/Memory:/);
  });

  it("drops the deployment's missing-store warning when the same apply creates the store", async () => {
    const d = tmp();
    write(d, "memory/fresh.yaml", "name: fresh\n");
    write(d, "deployments/n.md", "---\nname: fresh-dep\nagent: hello\nschedule: {cron: \"0 2 * * *\"}\nmemory_stores: [{store: fresh}, {store: absent}]\n---\nGo.");
    const r = await cli(["apply", d, "--dry-run"]);
    expect(r.code).toBe(0);
    const plan = json(r.stdout).plan;
    expect(plan.map((p: any) => `${p.kind}:${p.name}`)).toEqual(["memory_store:fresh", "deployment:fresh-dep"]);
    expect(plan[1].warnings).toEqual(["memory store absent does not exist yet"]);
  });

  it("sends a deployment's memory_stores", async () => {
    const d = tmp();
    write(d, "deployments/n.md", "---\nname: with-mem\nagent: hello\nschedule: {cron: \"0 2 * * *\"}\nmemory_stores: [{store: team-notes, access: read_only}]\n---\nGo.");
    write(d, "deployments/plain.md", "---\nname: no-mem\nagent: hello\nschedule: {cron: \"0 3 * * *\"}\n---\nGo.");
    let r = await cli(["apply", d, "--yes"]);
    expect(r.code).toBe(0);
    expect(mock.requests.filter((q) => q.path === "/v1/deployments/apply" && q.body?.name === "with-mem").at(-1)!.body!.memory_stores)
      .toEqual([{ store: "team-notes", access: "read_only" }]);
    r = await cli(["deployments", "get", "with-mem", "-o", "table"]);
    expect(r.stdout).toMatch(/Memory:\s+team-notes \(read_only\)/);
    r = await cli(["deployments", "get", "no-mem", "-o", "table"]);
    expect(r.stdout).not.toMatch(/Memory:/);
  });
});
