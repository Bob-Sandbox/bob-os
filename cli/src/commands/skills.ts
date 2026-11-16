import { spawn, spawnSync } from "node:child_process";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { Command } from "commander";
import { parse } from "yaml";
import { act, Exit } from "../lib/context.js";
import { info, outputList } from "../lib/output.js";

/**
 * The version of the `skills` CLI (vercel-labs/skills) that `bobos skills` runs through npx.
 * Pinned, so that a new upstream release cannot change what these commands do.
 */
export const SKILLS_CLI_VERSION = "1.5.13";

export interface BundledSkill {
  name: string;
  description: string;
}

interface InstallOptions {
  global?: boolean;
  yes?: boolean;
  agent?: string[];
}

/**
 * The skills folder that this CLI carries. `BOBOS_SKILLS_DIR` wins (tests, development).
 * A built CLI has it next to its code (`dist/skills`); from source, the repository's `skills/`.
 */
export function findSkills(env: NodeJS.ProcessEnv = process.env): string {
  if (env.BOBOS_SKILLS_DIR) return resolve(env.BOBOS_SKILLS_DIR);
  let dir = dirname(fileURLToPath(import.meta.url));
  for (;;) {
    if (existsSync(join(dir, "skills", "use-bobos", "SKILL.md"))) return join(dir, "skills");
    const parent = dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  throw new Error("This CLI has no skills folder (skills/use-bobos/SKILL.md). Reinstall the CLI, or set BOBOS_SKILLS_DIR.");
}

/** The name and description of each skill in the folder, from the frontmatter of its SKILL.md. */
export function readSkills(dir: string): BundledSkill[] {
  const out: BundledSkill[] = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const file = join(dir, entry.name, "SKILL.md");
    if (!entry.isDirectory() || !existsSync(file)) continue;
    const front = /^---\r?\n([\s\S]*?)\r?\n---/.exec(readFileSync(file, "utf8"));
    const meta = (front ? parse(front[1]) : {}) as { name?: unknown; description?: unknown };
    out.push({ name: String(meta.name ?? entry.name), description: String(meta.description ?? "").trim() });
  }
  return out.sort((a, b) => a.name.localeCompare(b.name));
}

/**
 * The npx arguments. The source is always the bundled folder, never user input, so these
 * commands can only install the Bob OS skills. `names` limits the run to those skills.
 */
export function skillsArgv(dir: string, opts: InstallOptions, names: string[] = []): string[] {
  const argv = ["-y", `skills@${SKILLS_CLI_VERSION}`, "add", dir];
  for (const name of names) argv.push("--skill", name);
  if (opts.global) argv.push("-g");
  if (opts.yes) argv.push("-y");
  if (opts.agent?.length) argv.push("--agent", ...opts.agent);
  return argv;
}

function npx(argv: string[]): Promise<number> {
  return new Promise((res, rej) => {
    const child = spawn("npx", argv, { stdio: "inherit" });
    child.on("error", (err) =>
      rej((err as NodeJS.ErrnoException).code === "ENOENT" ? new Error("npx was not found. Install Node.js 22 or later (it includes npx).") : err),
    );
    child.on("close", (code) => res(code ?? 1));
  });
}

/** The bundled skills that are installed in the scope, from `skills list --json`. */
function installedSkills(bundled: BundledSkill[], global: boolean): string[] {
  const r = spawnSync("npx", ["-y", `skills@${SKILLS_CLI_VERSION}`, "list", global ? "-g" : "-p", "--json"], { encoding: "utf8" });
  if (r.error || r.status !== 0) throw new Error("Could not list the installed skills with `npx skills list`.");
  const installed = new Set((JSON.parse(r.stdout) as { name: string }[]).map((s) => s.name));
  return bundled.map((s) => s.name).filter((n) => installed.has(n));
}

function checkAgents(opts: InstallOptions): void {
  if (opts.agent?.some((a) => !a.trim())) throw new Error("--agent: an agent name cannot be empty.");
}

async function run(argv: string[]): Promise<void> {
  const code = await npx(argv);
  if (code !== 0) {
    info(`npx skills exited with code ${code}.`);
    throw new Exit(code);
  }
}

export function registerSkills(program: Command): void {
  const skills = program
    .command("skills")
    .description("Install the Bob OS skills into your coding agent (Claude Code, Cursor, Codex, ...), so it can drive bobos for you");

  const scope = (c: Command) =>
    c
      .option("-g, --global", "use your user folder instead of the current project")
      .option("--agent <agents...>", "the coding agents, for example claude-code cursor (default: the ones found)")
      .allowExcessArguments(false);

  scope(
    skills
      .command("install")
      .alias("add")
      .description("Install the skills that come with this CLI version")
      .option("-y, --yes", "do not ask questions"),
  ).action(
    act(async (opts: InstallOptions) => {
      checkAgents(opts);
      const dir = findSkills();
      info(`Installing the Bob OS skills from ${dir}`);
      await run(skillsArgv(dir, opts));
    }),
  );

  skills
    .command("list")
    .description("List the skills that come with this CLI version (not what is installed)")
    .allowExcessArguments(false)
    .action(
      act(async (_opts, cmd: Command) => {
        const rows = readSkills(findSkills()) as unknown as Record<string, unknown>[];
        await outputList(cmd, rows, { rows, columns: ["SKILL", "DESCRIPTION"], keys: ["name", "description"], hints: { name: { protected: true } } });
      }),
    );

  scope(
    skills
      .command("update")
      .alias("upgrade")
      .description("Replace the installed Bob OS skills with the ones of this CLI version (run it after a CLI upgrade)"),
  ).action(
    act(async (opts: InstallOptions) => {
      checkAgents(opts);
      const dir = findSkills();
      const names = installedSkills(readSkills(dir), Boolean(opts.global));
      if (names.length === 0) {
        throw new Error(`No Bob OS skills are installed in the ${opts.global ? "user" : "project"} scope. Run \`bobos skills install${opts.global ? " --global" : ""}\` first.`);
      }
      info(`Updating ${names.join(", ")}`);
      await run(skillsArgv(dir, { ...opts, yes: true }, names));
    }),
  );
}
