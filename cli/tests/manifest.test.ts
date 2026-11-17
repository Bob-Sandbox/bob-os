import { mkdirSync, mkdtempSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import {
  MAX_PAYLOAD_BYTES,
  hookScript,
  loadAgent,
  loadDefinitions,
  loadDeployments,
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

  describe("symbolic links", () => {
    // A secret outside the agent folder, as ~/.bobos/config.json would be.
    function withSecret() {
      const outside = tmp();
      write(outside, "config.json", '{"api_token":"SECRET"}');
      mkdirSync(join(outside, "dir"));
      write(outside, "dir/SKILL.md", "---\nname: s\n---\nSECRET");
      const d = tmp();
      write(d, "agent.md", "---\nname: x\n---\nbody");
      return { outside, d };
    }

    it("refuses a rule that links outside the agent folder", () => {
      const { outside, d } = withSecret();
      mkdirSync(join(d, "rules"));
      symlinkSync(join(outside, "config.json"), join(d, "rules", "style.md"));
      expect(() => loadAgent(d)).toThrow(/Rule "style.md" \(rules\/style.md\) is a symbolic link to .*config.json, outside the agent folder/);
    });

    it("refuses a rules folder that links outside", () => {
      const { outside, d } = withSecret();
      write(outside, "r/a.md", "SECRET");
      symlinkSync(join(outside, "r"), join(d, "rules"));
      expect(() => loadAgent(d)).toThrow(/"rules" folder .*symbolic link/);
    });

    it("refuses a hook script, a subagent and a modes file that link outside", () => {
      const { outside, d } = withSecret();
      mkdirSync(join(d, "hooks"));
      symlinkSync(join(outside, "config.json"), join(d, "hooks", "x.sh"));
      write(d, "agent.md", "---\nname: x\nhooks:\n  PreToolUse:\n    - command: ./hooks/x.sh\n---\n");
      expect(() => loadAgent(d)).toThrow(/Hook command .*symbolic link/);
      mkdirSync(join(d, "agents"));
      symlinkSync(join(outside, "config.json"), join(d, "agents", "t.md"));
      write(d, "agent.md", "---\nname: x\nsubagents: [./agents/t.md]\n---\n");
      expect(() => loadAgent(d)).toThrow(/Subagent .*symbolic link/);
      symlinkSync(join(outside, "config.json"), join(d, "modes.yaml"));
      write(d, "agent.md", "---\nname: x\nmodes: ./modes.yaml\n---\n");
      expect(() => loadAgent(d)).toThrow(/Modes file .*symbolic link/);
    });

    it("refuses a skill folder, or a file inside a skill, that links outside", () => {
      const { outside, d } = withSecret();
      mkdirSync(join(d, "skills"));
      symlinkSync(join(outside, "dir"), join(d, "skills", "s"));
      write(d, "agent.md", "---\nname: x\nskills: [./skills/s]\n---\n");
      expect(() => loadAgent(d)).toThrow(/Skill .*symbolic link/);

      const d2 = tmp();
      write(d2, "agent.md", "---\nname: x\nskills: [./skills/t]\n---\n");
      write(d2, "skills/t/SKILL.md", "---\nname: t\n---\n");
      symlinkSync(join(outside, "config.json"), join(d2, "skills", "t", "notes.txt"));
      expect(() => loadAgent(d2)).toThrow(/notes.txt\) is a symbolic link/);
    });

    it("refuses a manifest that links outside", () => {
      const { outside, d } = withSecret();
      write(outside, "agent.md", "---\nname: y\n---\n");
      const d2 = tmp();
      symlinkSync(join(outside, "agent.md"), join(d2, "agent.md"));
      expect(() => loadAgent(d2)).toThrow(/The manifest .*symbolic link/);
      void d;
    });

    it("accepts a link that stays inside the agent folder, and an agent folder that is itself a link", () => {
      const d = tmp();
      write(d, "agent.md", "---\nname: x\nskills: [./skills/s]\n---\n");
      write(d, "skills/s/SKILL.md", "---\nname: s\n---\n");
      write(d, "shared/a.md", "shared rule");
      mkdirSync(join(d, "rules"));
      symlinkSync(join(d, "shared", "a.md"), join(d, "rules", "a.md"));
      symlinkSync(join(d, "shared"), join(d, "skills", "s", "more"));
      const a = loadAgent(d);
      expect(a.payload.files["rules/a.md"]).toBe("shared rule");
      expect(a.payload.files["skills/s/more/a.md"]).toBe("shared rule");
      const linkParent = tmp();
      symlinkSync(d, join(linkParent, "agent-link"));
      expect(loadAgent(join(linkParent, "agent-link")).name).toBe("x");
    });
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
    // Adding an example must not break this test: check these three, environments first.
    const found = loadDefinitions(EXAMPLES).map((x) => `${x.kind}:${x.name}`);
    expect(found).toEqual(expect.arrayContaining(["environment:python-dev", "agent:hello", "agent:pr-reviewer"]));
    const lastEnv = found.map((x) => x.startsWith("environment:")).lastIndexOf(true);
    const firstAgent = found.findIndex((x) => x.startsWith("agent:"));
    expect(lastEnv).toBeLessThan(firstAgent);
  });

  it("leaves examples/github-issue-bot out of examples/, and loads it from its own folder", () => {
    const all = loadDefinitions(EXAMPLES).map((x) => x.name);
    expect(all).not.toContain("issue-implementer");
    expect(all).not.toContain("implement-issue");
    const bot = loadDefinitions(join(EXAMPLES, "github-issue-bot"));
    expect(bot.map((x) => `${x.kind}:${x.name}`)).toEqual(["agent:issue-implementer", "deployment:implement-issue"]);
    // The rules of docs/API.md section 4 for a deployment that takes input from outside.
    const agent = bot[0].kind === "agent" ? bot[0].payload : undefined;
    expect(agent?.manifest).toMatchObject({ approval: "ask", limits: { max_turns: expect.any(Number), max_cost: expect.any(Number) } });
    expect(JSON.stringify(agent)).not.toContain("GIT_TOKEN");
    expect(bot[1].payload).toMatchObject({ schedule: null, repository: { push: "session" } });
    expect(bot[1].payload).not.toHaveProperty("memory_stores");
  });

  it("loads deployments last, from deployments/*.md and from a single file", () => {
    const d = tmp();
    write(d, "agents/a/agent.md", "---\nname: a\n---\nA");
    write(d, "deployments/nightly.md", "---\nname: nightly\nagent: a\nschedule: {cron: \"0 2 * * *\"}\n---\n\nDo it.\n");
    write(d, "environments/e.yaml", "name: e\n");
    const defs = loadDefinitions(d);
    expect(defs.map((x) => `${x.kind}:${x.name}`)).toEqual(["environment:e", "agent:a", "deployment:nightly"]);
    expect(defs[2].payload).toEqual({ name: "nightly", agent: "a", schedule: { cron: "0 2 * * *" }, message: "Do it." });
    // One file: a deployment by its folder, or by its `schedule` key.
    expect(loadDefinitions(join(d, "deployments", "nightly.md"))[0].kind).toBe("deployment");
    write(d, "other/x.md", "---\nname: x\nagent: a\nschedule: {cron: \"* * * * *\"}\n---\nHi");
    expect(loadDefinitions(join(d, "other", "x.md"))[0].kind).toBe("deployment");
    expect(loadDefinitions(join(d, "agents", "a", "agent.md"))[0].kind).toBe("agent");
    write(d, "deployments/bad.md", "---\nname: bad\nmessage: hi\n---\n");
    expect(() => loadDefinitions(join(d, "deployments", "bad.md"))).toThrow(/The message is the Markdown body/);
  });

  it("loads a deployment with schedule: null, also outside a deployments folder", () => {
    const d = tmp();
    write(d, "agents/a/agent.md", "---\nname: a\n---\nA");
    write(d, "on-demand.md", "---\nname: on-demand\nagent: a\nschedule: null\n---\nRun it.");
    write(d, "deployments/manual.md", "---\nname: manual\nagent: a\nschedule: {cron: null, timezone: UTC}\n---\nRun it.");
    const one = loadDefinitions(join(d, "on-demand.md"));
    expect(one.map((x) => `${x.kind}:${x.name}`)).toEqual(["deployment:on-demand"]);
    expect(one[0].payload).toEqual({ name: "on-demand", agent: "a", schedule: null, message: "Run it." });
    expect(loadDefinitions(d).map((x) => `${x.kind}:${x.name}`)).toEqual(["agent:a", "deployment:manual"]);
    expect(loadDeployments(d).map((x) => x.name)).toEqual(["on-demand", "manual"]);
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
