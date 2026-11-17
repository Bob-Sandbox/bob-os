/**
 * The output module ported from the Ixora CLI (tests adapted from Ixora's
 * tests/lib/agentos-output-table.test.ts), and the global options -o, --json [fields], --no-color.
 */
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import chalk from "chalk";
import type { Command } from "commander";
import {
  calculateColWidths,
  contextLine,
  targetLine,
  envStatusText,
  fmt,
  getJsonFields,
  getOutputFormat,
  isWideOutput,
  outputDetail,
  outputList,
  reportMutation,
  selectFields,
  sessionStateText,
  wrapHanging,
} from "../src/lib/output.js";
import { runCli, tempHome } from "./helpers.js";
import { startMockServer, type MockServer } from "./mock-server.js";

// eslint-disable-next-line no-control-regex
const strip = (s: string): string => s.replace(/\x1b\[[0-9;]*m/g, "");

/** A Command stand-in: the helpers only read optsWithGlobals(). */
function cmdWith(globals: Record<string, unknown>): Command {
  return { optsWithGlobals: () => globals } as unknown as Command;
}

const col = (header: string, natural: number, hint = {}) => ({ header, natural, hint });

describe("getOutputFormat / getJsonFields / isWideOutput", () => {
  it("--json wins over --output; -o picks; -o wide is a table; piped output is json", () => {
    expect(getOutputFormat(cmdWith({ json: true, output: "table" }))).toBe("json");
    expect(getOutputFormat(cmdWith({ output: "table" }))).toBe("table");
    expect(getOutputFormat(cmdWith({ output: "wide" }))).toBe("table");
    expect(isWideOutput(cmdWith({ output: "wide" }))).toBe(true);
    expect(isWideOutput(cmdWith({ output: "wide", json: true }))).toBe(false);
    expect(getOutputFormat(cmdWith({ output: "json" }))).toBe("json");
    expect(getOutputFormat(cmdWith({}))).toBe("json"); // vitest's stdout is not a terminal
  });
  it("reads the field list of --json", () => {
    expect(getJsonFields(cmdWith({ json: "id,state" }))).toBe("id,state");
    expect(getJsonFields(cmdWith({ json: true }))).toBeUndefined();
  });
});

describe("selectFields", () => {
  it("picks fields of each row, and warns on stderr about a field no row has", () => {
    const err = vi.spyOn(process.stderr, "write").mockImplementation(() => true);
    try {
      expect(selectFields([{ id: "a", state: "idle", x: 1 }, { id: "b" }], "id, state, nope")).toEqual([
        { id: "a", state: "idle" },
        { id: "b" },
      ]);
      const text = err.mock.calls.map((c: unknown[]) => String(c[0])).join("");
      expect(text).toMatch(/Field "nope" did not match any rows/);
      expect(text).not.toMatch(/"state"/);
    } finally {
      err.mockRestore();
    }
  });
});

describe("calculateColWidths", () => {
  it("keeps natural widths when the width is unknown or everything fits", () => {
    expect(calculateColWidths([col("A", 5), col("B", 80)], undefined)).toEqual([5, 80]);
    expect(calculateColWidths([col("A", 5), col("B", 20)], 40)).toEqual([5, 20]);
  });
  it("shares the spare width narrowest-first", () => {
    expect(calculateColWidths([col("A", 5), col("B", 40), col("C", 30)], 60)).toEqual([5, 23, 23]);
  });
  it("never truncates or hides a protected column", () => {
    const widths = calculateColWidths([col("ID", 30, { protected: true }), col("B", 50), col("C", 50)], 70);
    expect(widths[0]).toBe(30);
    expect(calculateColWidths([col("ID", 36, { protected: true, priority: 9 }), col("B", 20)], 30)[0]).not.toBeNull();
  });
  it("hides the highest-priority-number column first", () => {
    const widths = calculateColWidths([col("NAME", 16, { protected: true }), col("DESC", 40, { priority: 1 }), col("WHEN", 8)], 32);
    expect(widths).toEqual([16, null, 8]);
  });
  it("-o wide shows every column at full width", () => {
    expect(calculateColWidths([col("A", 50, { priority: 5 }), col("B", 60)], 20, true)).toEqual([50, 60]);
  });
});

describe("cell formatters", () => {
  const level = chalk.level;
  beforeEach(() => {
    chalk.level = 1;
  });
  afterEach(() => {
    chalk.level = level;
  });

  it("colours session states", () => {
    expect(sessionStateText("running")).toBe(chalk.cyan("running"));
    expect(sessionStateText("idle", "end_turn")).toBe(chalk.green("idle (end_turn)"));
    expect(sessionStateText("idle", "awaiting_approval")).toBe(chalk.yellow("idle (awaiting_approval)"));
    expect(sessionStateText("idle", "error")).toBe(chalk.red("idle (error)"));
    expect(sessionStateText("ended", "archived")).toBe(chalk.dim("ended (archived)"));
  });

  it("colours environment status", () => {
    expect(envStatusText("ready")).toBe(chalk.green("ready"));
    expect(envStatusText("building")).toBe(chalk.yellow("building"));
    expect(envStatusText("failed")).toBe(chalk.red("failed"));
  });

  it("has no colour at level 0 (--no-color, or piped)", () => {
    chalk.level = 0;
    expect(sessionStateText("running")).toBe("running");
    expect(contextLine(["bobos", "http://127.0.0.1:7700"])).toBe("bobos · http://127.0.0.1:7700");
  });

  it("names the pinned project in the context line under a list, between the server and the URL", () => {
    chalk.level = 0;
    expect(targetLine({ name: "aws", url: "https://bobos.example.com" })).toBe("aws · https://bobos.example.com");
    expect(targetLine({ name: "aws", url: "https://bobos.example.com", project: "bots" })).toBe("aws · bots · https://bobos.example.com");
  });

  it("formats times as Ixora does", () => {
    vi.setSystemTime(new Date("2026-09-23T12:00:00Z"));
    expect(fmt.relativeTime("2026-09-23T09:00:00Z", {}, { wide: false })).toBe("3h ago");
    expect(fmt.relativeTime("2026-09-23T09:00:00.123Z", {}, { wide: true })).toBe("2026-09-23T09:00:00Z");
    vi.useRealTimers();
  });
});

describe("outputList and outputDetail", () => {
  let out: any;
  let err: any;
  let columnsEnv: string | undefined;
  const stdout = (): string => strip(out.mock.calls.map((c: unknown[]) => String(c[0])).join(""));
  const stderr = (): string => strip(err.mock.calls.map((c: unknown[]) => String(c[0])).join(""));
  const DESCRIPTION = "Builds the application that a repository's README specifies, then opens a pull request.";
  const ROWS = [
    { name: "app-builder", version: 3, description: DESCRIPTION },
    { name: "hello", version: 1, description: "The smallest agent." },
  ];
  const SPEC = {
    rows: ROWS,
    columns: ["NAME", "VERSION", "DESCRIPTION"],
    keys: ["name", "version", "description"],
    hints: { name: { protected: true }, description: { priority: 1 } },
  };

  beforeEach(() => {
    columnsEnv = process.env.COLUMNS;
    out = vi.spyOn(process.stdout, "write").mockImplementation(() => true);
    err = vi.spyOn(process.stderr, "write").mockImplementation(() => true);
  });
  afterEach(() => {
    if (columnsEnv === undefined) delete process.env.COLUMNS;
    else process.env.COLUMNS = columnsEnv;
    vi.restoreAllMocks();
  });

  it("renders bold headers, one rule, no box", async () => {
    delete process.env.COLUMNS;
    await outputList(cmdWith({ output: "table" }), { agents: ROWS }, SPEC);
    const lines = stdout().split("\n");
    expect(lines[0]).toMatch(/^\s+NAME\s+VERSION\s+DESCRIPTION$/);
    expect(lines[1]).toMatch(/^\s─+$/);
    expect(lines[2]).toContain(DESCRIPTION);
    expect(stdout()).not.toMatch(/[│┌├└]/);
  });

  it("wraps a long description at a narrow width and loses no text; names stay whole", async () => {
    process.env.COLUMNS = "60";
    await outputList(cmdWith({ output: "table" }), { agents: ROWS }, SPEC);
    const text = stdout();
    for (const line of text.trimEnd().split("\n")) expect(line.length).toBeLessThanOrEqual(59);
    expect(text).toContain("app-builder");
    expect(text).not.toContain("…");
    expect(text.replace(/\s+/g, " ")).toContain(DESCRIPTION);
    expect(stderr()).toBe("");
  });

  it("hides a column that cannot fit and names it in a dim stderr line", async () => {
    process.env.COLUMNS = "30";
    await outputList(cmdWith({ output: "table" }), { agents: ROWS }, SPEC);
    expect(stdout()).not.toContain("DESCRIPTION");
    expect(stderr()).toBe("1 column hidden (DESCRIPTION): -o wide\n");
  });

  it("bare JSON is the raw API result, without an envelope; --json <fields> gives a flat array", async () => {
    await outputList(cmdWith({ output: "json" }), { agents: ROWS }, SPEC);
    expect(JSON.parse(stdout())).toEqual({ agents: ROWS });
    out.mockClear();
    await outputList(cmdWith({ json: "name" }), { agents: ROWS }, SPEC);
    expect(JSON.parse(stdout())).toEqual([{ name: "app-builder" }, { name: "hello" }]);
  });

  it("outputDetail wraps long values with a hanging indent", () => {
    process.env.COLUMNS = "50";
    outputDetail(cmdWith({ output: "table" }), { name: "app-builder", description: DESCRIPTION }, {
      labels: ["Name", "Description"],
      keys: ["name", "description"],
    });
    expect(stdout()).toBe([
      "Name:         app-builder",
      "Description:  Builds the application that a",
      "              repository's README specifies, then",
      "              opens a pull request.",
      "",
    ].join("\n"));
  });

  it("reportMutation projects --json <fields>, and writes Success on stderr for a table", () => {
    reportMutation(cmdWith({ json: "id,nope" }), { id: "sesn_1", state: "running" }, "Started");
    expect(JSON.parse(stdout())).toEqual({ id: "sesn_1" });
    expect(stderr()).toMatch(/Field "nope" did not match any rows/);
    out.mockClear();
    err.mockClear();
    reportMutation(cmdWith({ output: "table" }), { id: "sesn_1" }, "Started sesn_1.");
    expect(stdout()).toBe("");
    expect(stderr()).toBe("Success: Started sesn_1.\n");
  });
});

describe("wrapHanging", () => {
  it("indents embedded newlines and breaks words longer than a line", () => {
    expect(wrapHanging("first\nsecond", 4, 80)).toBe("first\n    second");
    expect(wrapHanging("x".repeat(45), 4, 24)).toBe(`${"x".repeat(20)}\n    ${"x".repeat(20)}\n    ${"x".repeat(5)}`);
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
    const data = JSON.parse((await runCli(["secrets", "list", "--json"], { env })).stdout);
    expect(Object.keys(data)).toEqual(["secrets"]);
  });

  it("--json <fields> prints a flat array of the list's rows", async () => {
    const r = await runCli(["secrets", "list", "--json", "name"], { env });
    expect(JSON.parse(r.stdout).map((x: any) => x.name).sort()).toEqual(["BOB_API_KEY", "GIT_TOKEN"]);
  });

  it("-o table prints a borderless table even when piped, without colour", async () => {
    const r = await runCli(["secrets", "list", "-o", "table", "--no-color"], { env: { ...env, FORCE_COLOR: "1" } });
    expect(r.stdout).toMatch(/NAME\s+UPDATED\n ─+/);
    expect(r.stdout).toContain("BOB_API_KEY");
    expect(r.stdout).not.toMatch(/\x1b\[|│/);
  });

  it("a long agent description wraps at COLUMNS=60 and keeps all its text", async () => {
    const description = "Builds the application that a repository's README specifies, runs its tests, and then opens a pull request.";
    const dir = join(tempHome(), "long");
    mkdirSync(dir);
    writeFileSync(join(dir, "agent.md"), `---\nname: long-description\ndescription: ${JSON.stringify(description)}\n---\nBody`);
    expect((await runCli(["apply", dir, "--yes"], { env })).code).toBe(0);
    const r = await runCli(["agents", "list", "-o", "table"], { env: { ...env, COLUMNS: "60" } });
    expect(r.stdout).toContain("long-description");
    // Other cells sit on the same lines, so check every word, in order, and that nothing is cut.
    expect(r.stdout).not.toContain("…");
    let at = 0;
    for (const word of description.split(" ")) {
      at = r.stdout.indexOf(word, at);
      expect(at, word).toBeGreaterThanOrEqual(0);
    }
    expect(r.stdout.split("\n").every((line) => line.length <= 59)).toBe(true);
  });

  it("mutations: -o json gives the object, --json <fields> projects it, a table writes Success on stderr", async () => {
    const j = await runCli(["secrets", "delete", "GIT_TOKEN", "-o", "json"], { env });
    expect(JSON.parse(j.stdout)).toEqual({ name: "GIT_TOKEN", deleted: true });
    const t = await runCli(["secrets", "set", "GIT_TOKEN", "-o", "table"], { input: "g\n", env });
    expect(t.stdout).toBe("");
    expect(t.stderr).toMatch(/Success: Stored secret GIT_TOKEN\./);
    expect((await runCli(["apply", join(import.meta.dirname, "..", "..", "examples", "hello"), "--yes"], { env })).code).toBe(0);
    const s = await runCli(["sessions", "start", "hello", "--message", "x", "--json", "id"], { env });
    expect(s.code).toBe(0);
    expect(Object.keys(JSON.parse(s.stdout))).toEqual(["id"]);
  });

  it("refuses an unknown output format", async () => {
    const r = await runCli(["secrets", "list", "-o", "yaml"], { env });
    expect(r.code).not.toBe(0);
    expect(r.stderr).toMatch(/choices/);
  });
});
