/**
 * The same cases as cli/tests/manifest.test.ts, for the console's loader of picked files.
 * The CLI's symbolic link cases have no equivalent: a browser does not show links.
 */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { MAX_PAYLOAD_BYTES, Tree, countChanges, hookScript, loadAgent, loadDefinitions, loadPicked, pickedRoot, planLine, type FileTree } from "../src/lib/folder";

const EXAMPLES = resolve(import.meta.dirname, "..", "..", "examples");

function tree(files: Record<string, string | Uint8Array>): Tree {
  const enc = new TextEncoder();
  return new Tree(new Map(Object.entries(files).map(([k, v]) => [k, typeof v === "string" ? enc.encode(v) : v])));
}

/** A folder on disk as the browser gives it: paths that start with the folder's name. */
function fromDisk(dir: string, prefix: string): FileTree {
  const out: FileTree = new Map();
  const walk = (abs: string, rel: string) => {
    for (const name of readdirSync(abs)) {
      const a = join(abs, name);
      const r = `${rel}/${name}`;
      if (statSync(a).isDirectory()) walk(a, r);
      else out.set(r, new Uint8Array(readFileSync(a)));
    }
  };
  walk(dir, prefix);
  return out;
}

describe("hookScript", () => {
  it("returns the script of a relative command", () => {
    expect(hookScript("./hooks/x.sh --strict")).toBe("./hooks/x.sh");
    expect(hookScript("echo hi")).toBeUndefined();
  });
});

describe("loadAgent", () => {
  it("loads the pr-reviewer example with all its files", () => {
    const files = fromDisk(join(EXAMPLES, "pr-reviewer"), "pr-reviewer");
    const a = loadAgent(new Tree(files), pickedRoot(files));
    expect(a.name).toBe("pr-reviewer");
    expect(a.payload.instructions).toMatch(/^You are a pull request reviewer/);
    expect(Object.keys(a.payload.files).sort()).toEqual([
      "agents/test-runner.md",
      "hooks/check-command.sh",
      "rules/style.md",
      "skills/review-checklist/SKILL.md",
    ]);
    expect(a.payload.manifest.skills).toEqual(["./skills/review-checklist"]);
  });

  it("loads hello from its manifest file alone", () => {
    const files: FileTree = new Map([["agent.md", new Uint8Array(readFileSync(join(EXAMPLES, "hello", "agent.md")))]]);
    expect(pickedRoot(files)).toBe("agent.md");
    const a = loadAgent(new Tree(files), "agent.md");
    expect(a.name).toBe("hello");
    expect(a.payload.files).toEqual({});
  });

  it("includes companion files of a skill and resolves paths relative to the agent folder", () => {
    const t = tree({
      "x/agent.md": "---\nname: x\nskills: [skills/s, ./skills/t/SKILL.md]\nmodes: ./modes.yaml\n---\nbody",
      "x/skills/s/SKILL.md": "---\nname: s\n---\n",
      "x/skills/s/templates/a.txt": "template",
      "x/skills/t/SKILL.md": "---\nname: t\n---\n",
      "x/modes.yaml": "customModes: []\n",
      "x/rules/a.md": "rule",
      "x/rules/notes.txt": "not a rule",
      "x/unused.md": "not sent",
    });
    expect(Object.keys(loadAgent(t, "x").payload.files).sort()).toEqual([
      "modes.yaml", "rules/a.md", "skills/s/SKILL.md", "skills/s/templates/a.txt", "skills/t/SKILL.md",
    ]);
  });

  it("rejects a path outside the agent folder", () => {
    const t = tree({ "p/a/agent.md": "---\nname: x\nsubagents: [../other.md]\n---\n", "p/other.md": "x" });
    expect(() => loadAgent(t, "p/a")).toThrow(/outside the agent folder/);
    const h = tree({ "a/agent.md": "---\nname: x\nhooks:\n  PreToolUse:\n    - command: ../x.sh\n---\n" });
    expect(() => loadAgent(h, "a")).toThrow(/outside the agent folder/);
    const abs = tree({ "a/agent.md": "---\nname: x\nmodes: /etc/passwd\n---\n" });
    expect(() => loadAgent(abs, "a")).toThrow(/not absolute/);
  });

  it("rejects a missing skill, subagent and hook script", () => {
    expect(() => loadAgent(tree({ "a/agent.md": "---\nname: x\nskills: [./skills/nope]\n---\n" }), "a")).toThrow(/Skill ".\/skills\/nope" not found/);
    expect(() => loadAgent(tree({ "a/agent.md": "---\nname: x\nsubagents: [./agents/nope.md]\n---\n" }), "a")).toThrow(/Subagent .* not found/);
    expect(() => loadAgent(tree({ "a/agent.md": "---\nname: x\nhooks:\n  PreToolUse:\n    - command: ./hooks/nope.sh\n---\n" }), "a")).toThrow(/Hook command .* not found/);
  });

  it("rejects a skill folder without SKILL.md", () => {
    const t = tree({ "a/agent.md": "---\nname: x\nskills: [./skills/s]\n---\n", "a/skills/s/README.md": "x" });
    expect(() => loadAgent(t, "a")).toThrow(/no SKILL.md/);
  });

  it("rejects binary and non-UTF-8 files", () => {
    const t = tree({
      "a/agent.md": "---\nname: x\nskills: [./skills/s]\n---\n",
      "a/skills/s/SKILL.md": "---\nname: s\n---\n",
      "a/skills/s/logo.png": new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x00, 0x01]),
    });
    expect(() => loadAgent(t, "a")).toThrow(/binary file/);
    const latin = tree({ "a/agent.md": "---\nname: x\n---\n", "a/rules/r.md": new Uint8Array([0xe9, 0x74, 0xe9]) });
    expect(() => loadAgent(latin, "a")).toThrow(/not UTF-8/);
  });

  it("rejects an agent over the size limit", () => {
    const t = tree({ "a/agent.md": "---\nname: x\n---\nbody", "a/rules/big.md": "a".repeat(MAX_PAYLOAD_BYTES) });
    expect(() => loadAgent(t, "a")).toThrow(/The limit is 700 KB/);
  });

  it("needs a name", () => {
    expect(() => loadAgent(tree({ "a/agent.md": "---\ndescription: x\n---\n" }), "a")).toThrow(/needs a "name"/);
  });
});

describe("loadDefinitions", () => {
  it("loads an environment file", () => {
    const files: FileTree = new Map([["python-dev.yaml", new Uint8Array(readFileSync(join(EXAMPLES, "environments", "python-dev.yaml")))]]);
    const defs = loadDefinitions(new Tree(files), pickedRoot(files));
    expect(defs).toHaveLength(1);
    expect(defs[0]).toMatchObject({ kind: "environment", name: "python-dev" });
  });

  it("loads a project folder: environments first, then agents", () => {
    const t = tree({
      "p/agents/b/agent.md": "---\nname: b\n---\nB",
      "p/agents/a/agent.md": "---\nname: a\n---\nA",
      "p/agents/notes/README.md": "not an agent",
      "p/environments/e.yaml": "name: e\n",
    });
    expect(loadDefinitions(t, "p").map((x) => `${x.kind}:${x.name}`)).toEqual(["environment:e", "agent:a", "agent:b"]);
  });

  it("picks up child folders with an agent.md, as in examples/", () => {
    // The examples folder, limited to the examples this test knows.
    const files: FileTree = new Map([
      ...fromDisk(join(EXAMPLES, "hello"), "examples/hello"),
      ...fromDisk(join(EXAMPLES, "pr-reviewer"), "examples/pr-reviewer"),
      ["examples/environments/python-dev.yaml", new Uint8Array(readFileSync(join(EXAMPLES, "environments", "python-dev.yaml")))],
      ["examples/README.md", new TextEncoder().encode("readme")],
    ]);
    expect(loadDefinitions(new Tree(files), pickedRoot(files)).map((x) => `${x.kind}:${x.name}`)).toEqual([
      "environment:python-dev", "agent:hello", "agent:pr-reviewer",
    ]);
  });

  it("treats several dropped folders as a project", () => {
    const files: FileTree = new Map([...fromDisk(join(EXAMPLES, "hello"), "hello"), ["environments/python-dev.yaml", new Uint8Array(readFileSync(join(EXAMPLES, "environments", "python-dev.yaml")))]]);
    expect(pickedRoot(files)).toBe("");
    expect(loadDefinitions(new Tree(files), "").map((x) => x.name)).toEqual(["python-dev", "hello"]);
  });

  it("rejects two agents with the same name", () => {
    const t = tree({ "p/agents/a/agent.md": "---\nname: same\n---\n", "p/b/agent.md": "---\nname: same\n---\n" });
    expect(() => loadDefinitions(t, "p")).toThrow(/Two agents are named "same"/);
  });

  it("says what it looked for and what it found when there is nothing to apply", () => {
    expect(() => loadDefinitions(tree({ "p/notes.txt": "x", "p/sub/readme.md": "x" }), "p")).toThrow(/Nothing to apply.*Looked for agent.md.*It contains: notes.txt, sub\./);
    expect(() => loadDefinitions(tree({ "x.txt": "a" }), "x.txt")).toThrow(/not an agent manifest/);
  });
});

describe("plan lines", () => {
  it("prints the CLI's plan signs", () => {
    const items = [
      { kind: "environment" as const, name: "e", action: "create" },
      { kind: "agent" as const, name: "a", action: "update", changes: ["instructions", "skills"] },
      { kind: "agent" as const, name: "b", action: "unchanged" },
    ];
    expect(items.map(planLine)).toEqual(["+ environment e (create)", "~ agent a (update: instructions, skills)", "= agent b (unchanged)"]);
    expect(countChanges(items)).toBe(2);
  });
});


describe("loose picked files", () => {
  const enc = new TextEncoder();
  const picked = (files: Record<string, string>): FileTree => new Map(Object.entries(files).map(([k, v]) => [k, enc.encode(v)]));

  it("loads each loose file on its own", () => {
    const files = picked({
      "python-dev.yaml": "name: python-dev\n",
      "node-gh.yaml": "name: node-gh\n",
      "agent.md": "---\nname: hello\n---\nSay hello.\n",
    });
    expect(loadPicked(files).map((x) => `${x.kind}:${x.name}`)).toEqual(["agent:hello", "environment:node-gh", "environment:python-dev"]);
  });

  it("still loads a folder from its root", () => {
    const files = picked({ "proj/environments/e.yaml": "name: e\n", "proj/a/agent.md": "---\nname: a\n---\nx\n" });
    expect(loadPicked(files).map((x) => `${x.kind}:${x.name}`)).toEqual(["environment:e", "agent:a"]);
  });
});
