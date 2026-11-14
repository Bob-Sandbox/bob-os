/**
 * Load definitions from files that the user picks or drops, as `bobos apply <path>` loads them
 * from disk (cli/src/lib/manifest.ts): an agent folder, an agent.md, an environment .yaml, or a
 * project folder. The rules are the CLI's: paths in skills, subagents, modes and hooks are
 * relative to the agent folder, `rules/*.md` are collected, only text files, at most 700 KB per
 * definition, and nothing outside the agent folder.
 *
 * The files are a tree of posix paths (relative to what the user picked) to their bytes. A
 * browser reads through symbolic links and does not say that a file is one, so the CLI's
 * symbolic link checks have no equivalent here: the user picked the files themselves.
 */

import YAML from "yaml";
import type { AgentPayload } from "./api";
import { parseFrontmatter } from "./manifest";

export const MAX_PAYLOAD_BYTES = 700 * 1024;

export type FileTree = Map<string, Uint8Array>;

export interface LoadedAgent {
  kind: "agent";
  name: string;
  dir: string;
  manifestPath: string;
  payload: AgentPayload;
}

export interface LoadedEnvironment {
  kind: "environment";
  name: string;
  path: string;
  payload: Record<string, unknown>;
}

export type LoadedDefinition = LoadedAgent | LoadedEnvironment;

export class LoadError extends Error {}

/** Normalize a posix path. Undefined when it leaves the top of the tree. */
function norm(path: string): string | undefined {
  const out: string[] = [];
  for (const part of path.split("/")) {
    if (part === "" || part === ".") continue;
    if (part === "..") {
      if (!out.length) return undefined;
      out.pop();
    } else out.push(part);
  }
  return out.join("/");
}

const joinPath = (dir: string, rel: string) => (dir ? `${dir}/${rel}` : rel);
const basename = (p: string) => p.slice(p.lastIndexOf("/") + 1);
const dirname = (p: string) => (p.includes("/") ? p.slice(0, p.lastIndexOf("/")) : "");
const extname = (p: string) => {
  const b = basename(p);
  const i = b.lastIndexOf(".");
  return i > 0 ? b.slice(i).toLowerCase() : "";
};
const show = (p: string) => p || ".";

export class Tree {
  constructor(public files: FileTree) {}

  isFile(p: string): boolean {
    return this.files.has(p);
  }

  isDir(p: string): boolean {
    if (p === "") return this.files.size > 0;
    const prefix = p + "/";
    for (const k of this.files.keys()) if (k.startsWith(prefix)) return true;
    return false;
  }

  exists(p: string): boolean {
    return this.isFile(p) || this.isDir(p);
  }

  /** The names in a folder, sorted. */
  children(p: string): string[] {
    const prefix = p ? p + "/" : "";
    const names = new Set<string>();
    for (const k of this.files.keys()) {
      if (k.startsWith(prefix)) names.add(k.slice(prefix.length).split("/")[0]);
    }
    return [...names].sort();
  }

  /** Every file under a folder, sorted, without .DS_Store. */
  listFiles(dir: string): string[] {
    const prefix = dir ? dir + "/" : "";
    return [...this.files.keys()].filter((k) => k.startsWith(prefix) && basename(k) !== ".DS_Store").sort();
  }

  readText(p: string, label: string): string {
    const bytes = this.files.get(p);
    if (!bytes) throw new LoadError(`${label} does not exist.`);
    if (bytes.includes(0)) throw new LoadError(`${label} is a binary file. An agent folder can contain only text files.`);
    try {
      return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
    } catch {
      throw new LoadError(`${label} is not UTF-8 text. An agent folder can contain only text files.`);
    }
  }
}

function asList(value: unknown, key: string): unknown[] {
  if (value === undefined || value === null) return [];
  if (!Array.isArray(value)) throw new LoadError(`"${key}" in the manifest must be a list.`);
  return value;
}

/** The first word of a hook command, when it is a path in the agent folder. */
export function hookScript(command: string): string | undefined {
  const first = command.trim().split(/\s+/)[0];
  return first.startsWith("./") || first.startsWith("../") ? first : undefined;
}

/** A path from the manifest, resolved in the agent folder. Paths outside it are refused. */
function resolveRef(agentDir: string, ref: unknown, label: string): string {
  if (typeof ref !== "string" || ref.trim() === "") throw new LoadError(`${label} must be a path, relative to the agent folder.`);
  if (ref.startsWith("/") || /^[A-Za-z]:[\\/]/.test(ref)) throw new LoadError(`${label} "${ref}" must be relative to the agent folder, not absolute.`);
  const abs = norm(joinPath(agentDir, ref.replace(/\\/g, "/")));
  const inside = abs !== undefined && (agentDir === "" ? abs !== "" : abs.startsWith(agentDir + "/"));
  if (!inside) {
    throw new LoadError(`${label} is outside the agent folder. Every file of an agent must be inside its folder (${show(agentDir)}).`);
  }
  return abs!;
}

const relative = (agentDir: string, p: string) => (agentDir ? p.slice(agentDir.length + 1) : p);

/** The files that a manifest refers to, plus `rules/*.md`, keyed by path in the agent folder. */
export function collectAgentFiles(tree: Tree, agentDir: string, header: Record<string, unknown>): Record<string, string> {
  const files: Record<string, string> = {};
  const add = (abs: string, label: string) => {
    const rel = relative(agentDir, abs);
    if (!(rel in files)) files[rel] = tree.readText(abs, `${label} (${rel})`);
  };

  for (const ref of asList(header.skills, "skills")) {
    const label = `Skill "${String(ref)}"`;
    let abs = resolveRef(agentDir, ref, label);
    if (tree.isFile(abs) && basename(abs) === "SKILL.md") abs = dirname(abs);
    if (!tree.isDir(abs)) throw new LoadError(`${label} not found: ${show(abs)} is not a folder.`);
    if (!tree.isFile(joinPath(abs, "SKILL.md"))) throw new LoadError(`${label} has no SKILL.md in ${show(abs)}.`);
    for (const f of tree.listFiles(abs)) add(f, label);
  }

  for (const ref of asList(header.subagents, "subagents")) {
    const label = `Subagent "${String(ref)}"`;
    const abs = resolveRef(agentDir, ref, label);
    if (!tree.isFile(abs)) throw new LoadError(`${label} not found: ${show(abs)} is not a file.`);
    add(abs, label);
  }

  if (header.modes !== undefined && header.modes !== null) {
    const label = `Modes file "${String(header.modes)}"`;
    const abs = resolveRef(agentDir, header.modes, label);
    if (!tree.isFile(abs)) throw new LoadError(`${label} not found: ${show(abs)} is not a file.`);
    add(abs, label);
  }

  const hooks = header.hooks;
  if (hooks !== undefined && hooks !== null) {
    if (typeof hooks !== "object" || Array.isArray(hooks)) throw new LoadError(`"hooks" in the manifest must map event names to lists of hooks.`);
    for (const [event, list] of Object.entries(hooks as Record<string, unknown>)) {
      for (const hook of asList(list, `hooks.${event}`)) {
        const command = (hook as { command?: unknown })?.command;
        if (typeof command !== "string") throw new LoadError(`Each hook in "hooks.${event}" needs a "command".`);
        const script = hookScript(command);
        if (!script) continue;
        const label = `Hook command "${script}" (hooks.${event})`;
        const abs = resolveRef(agentDir, script, label);
        if (!tree.isFile(abs)) throw new LoadError(`${label} not found: ${show(abs)} is not a file.`);
        add(abs, label);
      }
    }
  }

  const rulesDir = joinPath(agentDir, "rules");
  for (const f of tree.children(rulesDir)) {
    const abs = joinPath(rulesDir, f);
    if (extname(f) === ".md" && tree.isFile(abs)) add(abs, `Rule "${f}"`);
  }
  return files;
}

export function payloadSize(payload: unknown): number {
  return new TextEncoder().encode(JSON.stringify(payload)).length;
}

function checkSize(payload: unknown, what: string): void {
  const size = payloadSize(payload);
  if (size > MAX_PAYLOAD_BYTES) {
    throw new LoadError(`${what} is ${Math.ceil(size / 1024)} KB. The limit is ${MAX_PAYLOAD_BYTES / 1024} KB. Remove large files from the agent folder.`);
  }
}

/** An agent from its folder, or from its manifest file. */
export function loadAgent(tree: Tree, path: string): LoadedAgent {
  const manifestPath = tree.isDir(path) ? joinPath(path, "agent.md") : path;
  if (!tree.isFile(manifestPath)) throw new LoadError(`No agent manifest at ${manifestPath}.`);
  const dir = dirname(manifestPath);
  const { header, body } = parseFrontmatter(tree.readText(manifestPath, manifestPath), manifestPath);
  if (typeof header.name !== "string" || header.name === "") throw new LoadError(`${manifestPath} needs a "name" in its YAML header.`);
  const payload: AgentPayload = { manifest: header, instructions: body, files: collectAgentFiles(tree, dir, header) };
  checkSize(payload, `Agent "${header.name}"`);
  return { kind: "agent", name: header.name, dir, manifestPath, payload };
}

export function loadEnvironment(tree: Tree, path: string): LoadedEnvironment {
  let data: unknown;
  try {
    data = YAML.parse(tree.readText(path, path));
  } catch (err) {
    if (err instanceof LoadError) throw err;
    throw new LoadError(`${path} is not valid YAML: ${(err as Error).message}`);
  }
  if (!data || typeof data !== "object" || Array.isArray(data)) throw new LoadError(`${path} must be a YAML mapping that describes one environment.`);
  const payload = data as Record<string, unknown>;
  if (typeof payload.name !== "string" || payload.name === "") throw new LoadError(`${path} needs a "name".`);
  checkSize(payload, `Environment "${payload.name}"`);
  return { kind: "environment", name: payload.name, path, payload };
}

const isYaml = (p: string) => [".yaml", ".yml"].includes(extname(p));

/**
 * Every definition at `path` in the tree ("" is the top). Environments come first, because
 * sessions of the agents may use them.
 */
export function loadDefinitions(tree: Tree, path = ""): LoadedDefinition[] {
  if (!tree.exists(path)) throw new LoadError(`${show(path)} does not exist.`);
  if (tree.isFile(path)) {
    if (isYaml(path)) return [loadEnvironment(tree, path)];
    if (extname(path) === ".md") return [loadAgent(tree, path)];
    throw new LoadError(`${path} is not an agent manifest (.md) or an environment file (.yaml).`);
  }
  if (tree.isFile(joinPath(path, "agent.md"))) return [loadAgent(tree, path)];

  const defs: LoadedDefinition[] = [];
  const envDir = joinPath(path, "environments");
  for (const f of tree.children(envDir)) {
    if (isYaml(f) && tree.isFile(joinPath(envDir, f))) defs.push(loadEnvironment(tree, joinPath(envDir, f)));
  }
  const agentDirs: string[] = [];
  const agentsDir = joinPath(path, "agents");
  for (const d of tree.children(agentsDir)) {
    if (tree.isFile(joinPath(agentsDir, `${d}/agent.md`))) agentDirs.push(joinPath(agentsDir, d));
  }
  for (const d of tree.children(path)) {
    if (d === "agents" || d === "environments") continue;
    const sub = joinPath(path, d);
    if (tree.isDir(sub) && tree.isFile(joinPath(sub, "agent.md"))) agentDirs.push(sub);
  }
  const agents = agentDirs.map((d) => loadAgent(tree, d));
  const seen = new Map<string, string>();
  for (const a of agents) {
    const prev = seen.get(a.name);
    if (prev) throw new LoadError(`Two agents are named "${a.name}": ${prev} and ${a.manifestPath}.`);
    seen.set(a.name, a.manifestPath);
  }
  defs.push(...agents);
  if (!defs.length) {
    const entries = tree.children(path).filter((e) => !e.startsWith("."));
    const found = entries.length ? `It contains: ${entries.slice(0, 12).join(", ")}${entries.length > 12 ? ", ..." : ""}.` : "It is empty.";
    throw new LoadError(`Nothing to apply in ${show(path)}. Looked for agent.md, <name>/agent.md, agents/<name>/agent.md and environments/*.yaml. ${found}`);
  }
  return defs;
}

/**
 * What the user picked: one file is the path itself; files that all sit in one top folder are
 * that folder; anything else is a project at the top.
 */
/** Several files picked without a folder: each one is a definition of its own. */
export function looseFiles(files: FileTree): string[] | undefined {
  const keys = [...files.keys()];
  return keys.length > 1 && keys.every((k) => !k.includes("/")) ? keys.sort() : undefined;
}

/** The definitions in what was picked or dropped: loose files one by one, else the folder. */
export function loadPicked(files: FileTree): LoadedDefinition[] {
  const tree = new Tree(files);
  const loose = looseFiles(files);
  return loose ? loose.flatMap((k) => loadDefinitions(tree, k)) : loadDefinitions(tree, pickedRoot(files));
}

export function pickedRoot(files: FileTree): string {
  const keys = [...files.keys()];
  if (keys.length === 1 && !keys[0].includes("/")) return keys[0];
  const tops = new Set(keys.map((k) => k.split("/")[0]));
  if (tops.size === 1 && keys.every((k) => k.includes("/"))) return [...tops][0];
  return "";
}

// -- the plan -------------------------------------------------------------------

export interface PlanItem {
  kind: "agent" | "environment";
  name: string;
  action: string;
  changes?: string[];
  version?: number;
  warnings?: string[];
  status?: string;
}

export const PLAN_SIGN: Record<string, string> = { create: "+", update: "~", unchanged: "=" };

/** One plan line, as `bobos apply` prints it. */
export function planLine(it: PlanItem): string {
  const sign = PLAN_SIGN[it.action] ?? "?";
  const label = `${it.kind} ${it.name}`;
  if (it.action === "create") return `${sign} ${label} (create)`;
  if (it.action === "update") return `${sign} ${label} (update: ${it.changes?.length ? it.changes.join(", ") : "definition"})`;
  if (it.action === "unchanged") return `${sign} ${label} (unchanged)`;
  return `${sign} ${label} (${it.action})`;
}

export function countChanges(items: PlanItem[]): number {
  return items.filter((i) => i.action !== "unchanged").length;
}
