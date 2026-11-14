import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import {
  MAX_PAYLOAD_BYTES,
  hookScript,
  loadAgent,
  loadDefinitions,
  parseFrontmatter,
} from "../src/lib/manifest.js";

const EXAMPLES = resolve(import.meta.dirname, "..", "..", "examples");

function tmp(): string {
  return mkdtempSync(join(tmpdir(), "bobos-manifest-"));
}

function write(dir: string, rel: string, content: string | Buffer) {
  const p = join(dir, rel);
  mkdirSync(join(p, ".."), { recursive: true });
  writeFileSync(p, content);
}

describe("parseFrontmatter", () => {
  it("splits the header and the body", () => {
    const { header, body } = parseFrontmatter("---\nname: a\ngroups: [read]\n---\n\nHello\nthere\n");
    expect(header).toEqual({ name: "a", groups: ["read"] });
    expect(body).toBe("Hello\nthere");
  });
  it("accepts CRLF and an empty body", () => {
    const { header, body } = parseFrontmatter("---\r\nname: a\r\n---\r\n");
    expect(header).toEqual({ name: "a" });
    expect(body).toBe("");
  });
  it("rejects a file without a header", () => {
    expect(() => parseFrontmatter("# just text", "x.md")).toThrow(/no YAML header/);
  });
  it("rejects invalid YAML and non-mappings", () => {
    expect(() => parseFrontmatter("---\nname: [a\n---\n")).toThrow(/invalid YAML/);
    expect(() => parseFrontmatter("---\n- a\n---\n")).toThrow(/mapping/);
  });
});

describe("hookScript", () => {
  it("returns the script of a relative command", () => {
    expect(hookScript("./hooks/x.sh --strict")).toBe("./hooks/x.sh");
    expect(hookScript("echo hi")).toBeUndefined();
  });
});

describe("loadAgent", () => {
  it("loads the pr-reviewer example with all its files", () => {
    const a = loadAgent(join(EXAMPLES, "pr-reviewer"));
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

  it("loads hello from its manifest file", () => {
    const a = loadAgent(join(EXAMPLES, "hello", "agent.md"));
    expect(a.name).toBe("hello");
    expect(a.payload.files).toEqual({});
  });

  it("includes companion files of a skill and resolves paths relative to the agent folder", () => {
    const d = tmp();
    write(d, "agent.md", "---\nname: x\nskills: [skills/s, ./skills/t/SKILL.md]\nmodes: ./modes.yaml\n---\nbody");
    write(d, "skills/s/SKILL.md", "---\nname: s\n---\n");
    write(d, "skills/s/templates/a.txt", "template");
    write(d, "skills/t/SKILL.md", "---\nname: t\n---\n");
    write(d, "modes.yaml", "customModes: []\n");
    write(d, "rules/a.md", "rule");
    write(d, "rules/notes.txt", "not a rule");
    const a = loadAgent(d);
    expect(Object.keys(a.payload.files).sort()).toEqual([
      "modes.yaml",
      "rules/a.md",
      "skills/s/SKILL.md",
      "skills/s/templates/a.txt",
      "skills/t/SKILL.md",
    ]);
  });

  it("rejects a path outside the agent folder", () => {
    const d = tmp();
    write(d, "a/agent.md", "---\nname: x\nsubagents: [../other.md]\n---\n");
    write(d, "other.md", "x");
    expect(() => loadAgent(join(d, "a"))).toThrow(/outside the agent folder/);
  });

  it("rejects a missing skill, subagent and hook script", () => {
    const d = tmp();
    write(d, "agent.md", "---\nname: x\nskills: [./skills/nope]\n---\n");
    expect(() => loadAgent(d)).toThrow(/Skill ".\/skills\/nope" not found/);
    write(d, "agent.md", "---\nname: x\nsubagents: [./agents/nope.md]\n---\n");
    expect(() => loadAgent(d)).toThrow(/Subagent .* not found/);
    write(d, "agent.md", "---\nname: x\nhooks:\n  PreToolUse:\n    - command: ./hooks/nope.sh\n---\n");
    expect(() => loadAgent(d)).toThrow(/Hook command .* not found/);
  });

  it("rejects a skill folder without SKILL.md", () => {
    const d = tmp();
    write(d, "agent.md", "---\nname: x\nskills: [./skills/s]\n---\n");
    write(d, "skills/s/README.md", "x");
    expect(() => loadAgent(d)).toThrow(/no SKILL.md/);
  });

  it("rejects binary files", () => {
    const d = tmp();
    write(d, "agent.md", "---\nname: x\nskills: [./skills/s]\n---\n");
    write(d, "skills/s/SKILL.md", "---\nname: s\n---\n");
    write(d, "skills/s/logo.png", Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x00, 0x01]));
    expect(() => loadAgent(d)).toThrow(/binary file/);
  });

  it("rejects an agent over the size limit", () => {
    const d = tmp();
    write(d, "agent.md", "---\nname: x\n---\nbody");
    write(d, "rules/big.md", "a".repeat(MAX_PAYLOAD_BYTES));
    expect(() => loadAgent(d)).toThrow(/The limit is 700 KB/);
  });

  it("needs a name", () => {
    const d = tmp();
    write(d, "agent.md", "---\ndescription: x\n---\n");
    expect(() => loadAgent(d)).toThrow(/needs a "name"/);
  });
});

describe("loadDefinitions", () => {
  it("loads an environment file", () => {
    const defs = loadDefinitions(join(EXAMPLES, "environments", "python-dev.yaml"));
    expect(defs).toHaveLength(1);
    expect(defs[0]).toMatchObject({ kind: "environment", name: "python-dev" });
  });

  it("loads a project folder: environments first, then agents", () => {
    const d = tmp();
    write(d, "agents/b/agent.md", "---\nname: b\n---\nB");
    write(d, "agents/a/agent.md", "---\nname: a\n---\nA");
    write(d, "agents/notes/README.md", "not an agent");
    write(d, "environments/e.yaml", "name: e\n");
    const defs = loadDefinitions(d);
    expect(defs.map((x) => `${x.kind}:${x.name}`)).toEqual(["environment:e", "agent:a", "agent:b"]);
  });

  it("picks up child folders with an agent.md, as in examples/", () => {
    const defs = loadDefinitions(EXAMPLES);
    expect(defs.map((x) => `${x.kind}:${x.name}`)).toEqual([
      "environment:python-dev",
      "agent:hello",
      "agent:pr-reviewer",
    ]);
  });

  it("rejects two agents with the same name", () => {
    const d = tmp();
    write(d, "agents/a/agent.md", "---\nname: same\n---\n");
    write(d, "b/agent.md", "---\nname: same\n---\n");
    expect(() => loadDefinitions(d)).toThrow(/Two agents are named "same"/);
  });

  it("says what it looked for and what it found when there is nothing to apply", () => {
    expect(() => loadDefinitions(tmp())).toThrow(/Nothing to apply.*Looked for agent.md.*It is empty\./);
    const d = tmp();
    write(d, "notes.txt", "x");
    write(d, "sub/readme.md", "x");
    expect(() => loadDefinitions(d)).toThrow(/It contains: notes.txt, sub\./);
  });
});

/** Bob 2.1.0 drops a subagent file silently when its front matter has keys it rejects. */
describe("example subagents", () => {
  const TIERS = ["fast", "premium", "ultra", "explorer"];
  for (const ex of ["pr-reviewer"]) {
    it(`${ex}: every subagent loads in Bob 2.1.0`, () => {
      const a = loadAgent(join(EXAMPLES, ex));
      const subs = Object.entries(a.payload.files).filter(([p]) => p.startsWith("agents/"));
      expect(subs.length).toBeGreaterThan(0);
      for (const [p, text] of subs) {
        const { header } = parseFrontmatter(text, p);
        expect(header, p).not.toHaveProperty("model");
        if ("modelTier" in header) expect(TIERS).toContain(header.modelTier);
        expect(header.name ?? p.replace(/^agents\/|\.md$/g, "")).toBe(p.replace(/^agents\/|\.md$/g, ""));
        for (const k of ["groups", "allowTools", "denyTools"]) {
          if (k in header) expect(Array.isArray(header[k]), `${p} ${k}`).toBe(true);
        }
      }
    });
  }
});
