/** The output helpers ported from the Ixora CLI, and the global options -o, --json [fields], --no-color. */
import { Command } from "commander";
import { calculateColWidths, getJsonFields, getOutputFormat, selectFields } from "../src/lib/output.js";
import { runCli, tempHome } from "./helpers.js";
import { startMockServer, type MockServer } from "./mock-server.js";

function cmdWith(args: string[]): Command {
  const program = new Command()
    .option("--json [fields]")
    .option("-o, --output <format>")
    .option("--no-color");
  let sub!: Command;
  program.command("x").action((_o, c: Command) => (sub = c));
  program.parse(["node", "bobos", "x", ...args], { from: "node" });
  return sub;
}

describe("getOutputFormat", () => {
  it("--json wins over --output; -o picks; piped output is json", () => {
    expect(getOutputFormat(cmdWith(["--json", "-o", "table"]))).toBe("json");
    expect(getOutputFormat(cmdWith(["-o", "table"]))).toBe("table");
    expect(getOutputFormat(cmdWith(["-o", "json"]))).toBe("json");
    // vitest's stdout is not a terminal
    expect(getOutputFormat(cmdWith([]))).toBe("json");
  });
  it("reads the field list of --json", () => {
    expect(getJsonFields(cmdWith(["--json=id,state"]))).toBe("id,state");
    expect(getJsonFields(cmdWith(["--json"]))).toBeUndefined();
  });
});

describe("selectFields", () => {
  it("picks fields of each row, and warns on stderr about a field no row has", () => {
    const writes: string[] = [];
    const orig = process.stderr.write.bind(process.stderr);
    (process.stderr as any).write = (s: string) => (writes.push(s), true);
    try {
      expect(selectFields([{ id: "a", state: "idle", x: 1 }, { id: "b" }], "id, state, nope")).toEqual([
        { id: "a", state: "idle" },
        { id: "b" },
      ]);
    } finally {
      (process.stderr as any).write = orig;
    }
    expect(writes.join("")).toMatch(/Field "nope" did not match any rows/);
    expect(writes.join("")).not.toMatch(/"state"/);
  });
});

describe("calculateColWidths", () => {
  it("splits the terminal width over the columns, at least 10 each", () => {
    expect(calculateColWidths(4, 100)).toEqual([22, 22, 22, 22]);
    expect(calculateColWidths(8, 40)).toEqual(Array(8).fill(10));
    expect(calculateColWidths(3, undefined)).toBeUndefined();
  });
});

describe("the global options on commands", () => {
  let mock: MockServer;
  let env: Record<string, string>;
  beforeAll(async () => {
    mock = await startMockServer();
    env = { BOBOS_HOME: tempHome(), BOBOS_API_URL: mock.url, BOBOS_API_TOKEN: mock.token };
    await runCli(["secrets", "set", "BOB_API_KEY"], { input: "k\n", env });
    await runCli(["secrets", "set", "GIT_TOKEN"], { input: "g\n", env });
  });
  afterAll(() => mock.close());

  it("bare JSON is the raw API result, without an envelope", async () => {
    const r = await runCli(["secrets", "list", "--json"], { env });
    const data = JSON.parse(r.stdout);
    expect(Object.keys(data)).toEqual(["secrets"]);
    expect(data.secrets.map((s: any) => s.name).sort()).toEqual(["BOB_API_KEY", "GIT_TOKEN"]);
  });

  it("--json <fields> prints a flat array of the list's rows", async () => {
    const r = await runCli(["secrets", "list", "--json", "name"], { env });
    expect(JSON.parse(r.stdout).sort((a: any, b: any) => a.name.localeCompare(b.name))).toEqual([{ name: "BOB_API_KEY" }, { name: "GIT_TOKEN" }]);
  });

  it("-o table prints a table even when piped, and --no-color has no escape codes", async () => {
    const r = await runCli(["secrets", "list", "-o", "table", "--no-color"], { env: { ...env, FORCE_COLOR: "1" } });
    expect(r.stdout).toMatch(/NAME.*UPDATED/);
    expect(r.stdout).toContain("BOB_API_KEY");
    expect(r.stdout).not.toMatch(/\x1b\[/);
  });

  it("a mutation puts a parseable object on stdout with -o json, and a success line on stderr with -o table", async () => {
    const j = await runCli(["secrets", "delete", "GIT_TOKEN", "-o", "json"], { env });
    expect(JSON.parse(j.stdout)).toEqual({ name: "GIT_TOKEN", deleted: true });
    const t = await runCli(["secrets", "set", "GIT_TOKEN", "-o", "table"], { input: "g\n", env });
    expect(t.stdout).toBe("");
    expect(t.stderr).toMatch(/Success: Stored secret GIT_TOKEN\./);
  });

  it("refuses an unknown output format", async () => {
    const r = await runCli(["secrets", "list", "-o", "yaml"], { env });
    expect(r.code).not.toBe(0);
    expect(r.stderr).toMatch(/choices/);
  });
});
