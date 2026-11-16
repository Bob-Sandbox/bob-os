import { lstatSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import type { Command } from "commander";
import { parse } from "yaml";
import { createProgram } from "../src/cli.js";
import { findSkills, readSkills, SKILLS_CLI_VERSION, skillsArgv } from "../src/commands/skills.js";
import { runCli, tempHome } from "./helpers.js";

const ROOT = resolve(import.meta.dirname, "..", "..");
const SKILLS = join(ROOT, "skills");
const NAMES = ["build-bobos-agent", "schedule-bobos-agent", "use-bobos"];

function files(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const p = join(dir, e.name);
    return e.isDirectory() ? files(p) : [p];
  });
}

function frontmatter(file: string): Record<string, unknown> {
  const m = /^---\r?\n([\s\S]*?)\r?\n---\r?\n/.exec(readFileSync(file, "utf8"));
  if (!m) throw new Error(`${file} has no frontmatter`);
  return parse(m[1]);
}

describe("bobos skills", () => {
  it("runs npx skills only on the bundled folder, with the mapped flags", () => {
    expect(skillsArgv("/b", {})).toEqual(["-y", `skills@${SKILLS_CLI_VERSION}`, "add", "/b"]);
    expect(skillsArgv("/b", { global: true, yes: true, agent: ["claude-code", "cursor"] }, ["use-bobos"])).toEqual([
      "-y", `skills@${SKILLS_CLI_VERSION}`, "add", "/b", "--skill", "use-bobos", "-g", "-y", "--agent", "claude-code", "cursor",
    ]);
  });

  it("finds the repository's skills from source", () => {
    expect(findSkills({})).toBe(SKILLS);
    expect(readSkills(SKILLS).map((s) => s.name)).toEqual(NAMES);
  });

  it("lists the bundled skills", async () => {
    const r = await runCli(["skills", "list", "--json", "name"], { env: { BOBOS_HOME: tempHome() } });
    expect(r.code).toBe(0);
    expect(JSON.parse(r.stdout)).toEqual(NAMES.map((name) => ({ name })));
  });

  it("refuses arguments: the source is never user input", async () => {
    const r = await runCli(["skills", "install", "someone/other-skills"], { env: { BOBOS_HOME: tempHome() } });
    expect(r.code).not.toBe(0);
  });
});

// The Agent Skills specification (agentskills.io/specification), checked on every skill.
describe.each(NAMES)("skill %s", (name) => {
  const dir = join(SKILLS, name);
  const skillFile = join(dir, "SKILL.md");

  it("has valid frontmatter", () => {
    const f = frontmatter(skillFile);
    expect(f.name).toBe(name);
    expect(String(f.name)).toMatch(/^[a-z0-9]+(-[a-z0-9]+)*$/);
    expect(String(f.name).length).toBeLessThanOrEqual(64);
    expect(typeof f.description).toBe("string");
    expect(String(f.description).trim().length).toBeGreaterThan(0);
    expect(String(f.description).length).toBeLessThanOrEqual(1024);
    if (f.compatibility !== undefined) expect(String(f.compatibility).length).toBeLessThanOrEqual(500);
    if (f["allowed-tools"] !== undefined) expect(typeof f["allowed-tools"]).toBe("string");
    const meta = (f.metadata ?? {}) as Record<string, unknown>;
    for (const v of Object.values(meta)) expect(typeof v).toBe("string");
    // A release changes only VERSION, so a skill names no version.
    expect(meta.version).toBeUndefined();
  });

  it("keeps SKILL.md under 500 lines", () => {
    expect(readFileSync(skillFile, "utf8").split("\n").length).toBeLessThan(500);
  });

  it("has no symlinks and no links that leave the skill (an installed skill is copied alone)", () => {
    for (const file of files(dir)) {
      expect(lstatSync(file).isSymbolicLink(), file).toBe(false);
      if (!file.endsWith(".md")) continue;
      for (const [, target] of readFileSync(file, "utf8").matchAll(/\]\(([^)#\s]+)(?:#[^)]*)?\)/g)) {
        if (/^[a-z]+:/i.test(target)) continue;
        const to = resolve(dirname(file), target);
        expect(relative(dir, to).startsWith(".."), `${relative(ROOT, file)} links outside the skill: ${target}`).toBe(false);
        expect(() => lstatSync(to), `${relative(ROOT, file)} links to a missing file: ${target}`).not.toThrow();
      }
    }
  });
});

describe("the commands that the skills name", () => {
  const program = createProgram();
  const VALUE_OPTIONS = new Set(["--server", "--stack", "--project", "-o", "--output"]);

  function child(cmd: Command, word: string): Command | undefined {
    return cmd.commands.find((c) => c.name() === word || c.aliases().includes(word));
  }

  /** `bobos ...` invocations inside code spans and code blocks. */
  function invocations(text: string): string[] {
    const code = [...text.matchAll(/```[^\n]*\n([\s\S]*?)```/g)].map((m) => m[1]);
    const spans = text.replace(/```[\s\S]*?```/g, "").matchAll(/`([^`\n]+)`/g);
    code.push(...[...spans].map((m) => m[1]));
    return code.flatMap((c) => [...c.matchAll(/(?:^|[\s$(|&;])bobos\s+([^\n|;&)#]*)/gm)].map((m) => m[1].trim()));
  }

  it.each(NAMES)("exist in the CLI (%s)", (name) => {
    const bad: string[] = [];
    for (const file of files(join(SKILLS, name)).filter((f) => f.endsWith(".md"))) {
      for (const line of invocations(readFileSync(file, "utf8"))) {
        const words = line.split(/\s+/);
        let cmd: Command = program;
        for (let i = 0; i < words.length; i++) {
          const w = words[i];
          if (w.startsWith("-")) {
            if (VALUE_OPTIONS.has(w)) i++;
            continue;
          }
          if (!/^[a-z][a-z-]*$/.test(w) || cmd.commands.length === 0) break;
          const next = child(cmd, w);
          if (!next) {
            bad.push(`${relative(ROOT, file)}: bobos ${line}`);
            break;
          }
          cmd = next;
        }
      }
    }
    expect(bad).toEqual([]);
  });
});
