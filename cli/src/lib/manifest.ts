import { existsSync, readdirSync, readFileSync, realpathSync, statSync } from "node:fs";
import { basename, dirname, extname, isAbsolute, join, relative, resolve, sep } from "node:path";
import YAML from "yaml";
import { checkMemoryStores, STORE_NAME } from "./memory.js";

/** The compiled definition must stay under 700 KB (CONTRACTS section 2). */
export const MAX_PAYLOAD_BYTES = 700 * 1024;

export interface AgentPayload {
  manifest: Record<string, unknown>;
  instructions: string;
  files: Record<string, string>;
}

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

export interface LoadedDeployment {
  kind: "deployment";
  name: string;
  path: string;
  payload: Record<string, unknown>;
}

export interface LoadedMemoryStore {
  kind: "memory_store";
  name: string;
  path: string;
  payload: { name: string; description?: string };
}

export type Definition = LoadedMemoryStore | LoadedAgent | LoadedEnvironment | LoadedDeployment;

/** Split a Markdown file with a YAML header into the header and the body. */
export function parseFrontmatter(
  text: string,
  source = "the file",
): { header: Record<string, unknown>; body: string } {
  const src = text.replace(/^﻿/, "");
  const m = /^---[ \t]*\r?\n([\s\S]*?)\r?\n---[ \t]*(?:\r?\n|$)/.exec(src);
  if (!m) {
    throw new Error(`${source} has no YAML header. It must start with a line "---".`);
  }
  let header: unknown;
  try {
    header = YAML.parse(m[1]);
  } catch (err) {
    throw new Error(`${source} has an invalid YAML header: ${(err as Error).message}`);
  }
  if (header === null || header === undefined) header = {};
  if (typeof header !== "object" || Array.isArray(header)) {
    throw new Error(`The YAML header of ${source} must be a mapping of keys to values.`);
  }
  return { header: header as Record<string, unknown>, body: src.slice(m[0].length).trim() };
}

/** Read a file as UTF-8 text. Reject binary files. */
export function readText(path: string, label: string): string {
  const buf = readFileSync(path);
  if (buf.includes(0)) {
    throw new Error(`${label} is a binary file. An agent folder can contain only text files.`);
  }
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(buf);
  } catch {
    throw new Error(`${label} is not UTF-8 text. An agent folder can contain only text files.`);
  }
}

/** Posix-style path of `abs` relative to the agent folder. Rejects paths outside it. */
export function relativeInside(agentDir: string, abs: string, label: string): string {
  const rel = relative(agentDir, abs);
  if (rel === "" || rel.startsWith("..") || isAbsolute(rel)) {
    throw new Error(
      `${label} is outside the agent folder. Every file of an agent must be inside its folder (${agentDir}).`,
    );
  }
  assertRealInside(agentDir, abs, label);
  return rel.split(sep).join("/");
}

/**
 * Refuse a path whose real location is outside the agent folder: a symbolic
 * link (of the file or of any folder on the way to it) must not pull in files
 * from elsewhere on this machine.
 */
export function assertRealInside(agentDir: string, abs: string, label: string): void {
  if (!existsSync(abs)) return;
  const root = realpathSync(agentDir);
  const real = realpathSync(abs);
  const rel = relative(root, real);
  if (rel.startsWith("..") || isAbsolute(rel)) {
    throw new Error(
      `${label} (${relative(agentDir, abs) || abs}) is a symbolic link to ${real}, outside the agent folder. Every file of an agent must be inside its folder (${agentDir}).`,
    );
  }
}

function resolveRef(agentDir: string, ref: unknown, label: string): string {
  if (typeof ref !== "string" || ref.trim() === "") {
    throw new Error(`${label} must be a path, relative to the agent folder.`);
  }
  if (isAbsolute(ref)) {
    throw new Error(`${label} "${ref}" must be relative to the agent folder, not absolute.`);
  }
  return resolve(agentDir, ref);
}

/** Every file under `dir`. Symbolic links are followed only when they stay in the agent folder. */
function listFiles(agentDir: string, dir: string, label: string): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir, { withFileTypes: true }).sort((a, b) =>
    a.name.localeCompare(b.name),
  )) {
    if (entry.name === ".DS_Store") continue;
    const p = join(dir, entry.name);
    if (entry.isSymbolicLink()) assertRealInside(agentDir, p, label);
    const st = entry.isSymbolicLink() ? statSync(p) : undefined;
    if (entry.isDirectory() || st?.isDirectory()) out.push(...listFiles(agentDir, p, label));
    else if (entry.isFile() || st?.isFile()) out.push(p);
  }
  return out;
}

function asList(value: unknown, key: string): unknown[] {
  if (value === undefined || value === null) return [];
  if (!Array.isArray(value)) throw new Error(`"${key}" in the manifest must be a list.`);
  return value;
}

/** The first word of a hook command, when it is a path in the agent folder. */
export function hookScript(command: string): string | undefined {
  const first = command.trim().split(/\s+/)[0];
  return first.startsWith("./") || first.startsWith("../") ? first : undefined;
}

/**
 * Collect the files that an agent manifest refers to, plus `rules/*.md`.
 * Keys are paths relative to the agent folder.
 */
export function collectAgentFiles(
  agentDir: string,
  header: Record<string, unknown>,
): Record<string, string> {
  const files: Record<string, string> = {};
  const add = (abs: string, label: string) => {
    const rel = relativeInside(agentDir, abs, label);
    if (!(rel in files)) files[rel] = readText(abs, `${label} (${rel})`);
  };

  for (const ref of asList(header.skills, "skills")) {
    const label = `Skill "${String(ref)}"`;
    let abs = resolveRef(agentDir, ref, label);
    if (existsSync(abs)) assertRealInside(agentDir, abs, label);
    if (existsSync(abs) && statSync(abs).isFile() && basename(abs) === "SKILL.md") {
      abs = dirname(abs);
    }
    if (!existsSync(abs) || !statSync(abs).isDirectory()) {
      throw new Error(`${label} not found: ${abs} is not a folder.`);
    }
    if (!existsSync(join(abs, "SKILL.md"))) {
      throw new Error(`${label} has no SKILL.md in ${abs}.`);
    }
    for (const f of listFiles(agentDir, abs, label)) add(f, label);
  }

  for (const ref of asList(header.subagents, "subagents")) {
    const label = `Subagent "${String(ref)}"`;
    const abs = resolveRef(agentDir, ref, label);
    if (!existsSync(abs) || !statSync(abs).isFile()) {
      throw new Error(`${label} not found: ${abs} is not a file.`);
    }
    add(abs, label);
  }

  if (header.modes !== undefined && header.modes !== null) {
    const label = `Modes file "${String(header.modes)}"`;
    const abs = resolveRef(agentDir, header.modes, label);
    if (!existsSync(abs) || !statSync(abs).isFile()) {
      throw new Error(`${label} not found: ${abs} is not a file.`);
    }
    add(abs, label);
  }

  const hooks = header.hooks;
  if (hooks !== undefined && hooks !== null) {
    if (typeof hooks !== "object" || Array.isArray(hooks)) {
      throw new Error(`"hooks" in the manifest must map event names to lists of hooks.`);
    }
    for (const [event, list] of Object.entries(hooks as Record<string, unknown>)) {
      for (const hook of asList(list, `hooks.${event}`)) {
        const command = (hook as { command?: unknown })?.command;
        if (typeof command !== "string") {
          throw new Error(`Each hook in "hooks.${event}" needs a "command".`);
        }
        const script = hookScript(command);
        if (!script) continue;
        const label = `Hook command "${script}" (hooks.${event})`;
        const abs = resolve(agentDir, script);
        if (!existsSync(abs) || !statSync(abs).isFile()) {
          throw new Error(`${label} not found: ${abs} is not a file.`);
        }
        add(abs, label);
      }
    }
  }

  const rulesDir = join(agentDir, "rules");
  if (existsSync(rulesDir)) assertRealInside(agentDir, rulesDir, 'The "rules" folder');
  if (existsSync(rulesDir) && statSync(rulesDir).isDirectory()) {
    for (const f of readdirSync(rulesDir).sort()) {
      const abs = join(rulesDir, f);
      if (extname(f) === ".md" && statSync(abs).isFile()) add(abs, `Rule "${f}"`);
    }
  }
  return files;
}

export function payloadSize(payload: unknown): number {
  return Buffer.byteLength(JSON.stringify(payload), "utf8");
}

function checkSize(payload: unknown, what: string): void {
  const size = payloadSize(payload);
  if (size > MAX_PAYLOAD_BYTES) {
    throw new Error(
      `${what} is ${Math.ceil(size / 1024)} KB. The limit is ${MAX_PAYLOAD_BYTES / 1024} KB. Remove large files from the agent folder.`,
    );
  }
}

/** Load an agent from its folder or its manifest file. */
export function loadAgent(path: string): LoadedAgent {
  const abs = resolve(path);
  const manifestPath =
    existsSync(abs) && statSync(abs).isDirectory() ? join(abs, "agent.md") : abs;
  if (!existsSync(manifestPath)) throw new Error(`No agent manifest at ${manifestPath}.`);
  const dir = dirname(manifestPath);
  assertRealInside(dir, manifestPath, "The manifest");
  const { header, body } = parseFrontmatter(
    readText(manifestPath, manifestPath),
    manifestPath,
  );
  if (typeof header.name !== "string" || header.name === "") {
    throw new Error(`${manifestPath} needs a "name" in its YAML header.`);
  }
  const payload: AgentPayload = {
    manifest: header,
    instructions: body,
    files: collectAgentFiles(dir, header),
  };
  checkSize(payload, `Agent "${header.name}"`);
  return { kind: "agent", name: header.name, dir, manifestPath, payload };
}

export function loadEnvironment(path: string): LoadedEnvironment {
  const abs = resolve(path);
  let data: unknown;
  try {
    data = YAML.parse(readText(abs, abs));
  } catch (err) {
    throw new Error(`${abs} is not valid YAML: ${(err as Error).message}`);
  }
  if (!data || typeof data !== "object" || Array.isArray(data)) {
    throw new Error(`${abs} must be a YAML mapping that describes one environment.`);
  }
  const payload = data as Record<string, unknown>;
  if (typeof payload.name !== "string" || payload.name === "") {
    throw new Error(`${abs} needs a "name".`);
  }
  checkSize(payload, `Environment "${payload.name}"`);
  return { kind: "environment", name: payload.name, path: abs, payload };
}

/**
 * Load a deployment: a Markdown file whose YAML header names the agent, the environment, the
 * repository and the schedule, and whose body is the first message of each session.
 */
export function loadDeployment(path: string): LoadedDeployment {
  const abs = resolve(path);
  const { header, body } = parseFrontmatter(readText(abs, abs), abs);
  if (typeof header.name !== "string" || header.name === "") {
    throw new Error(`${abs} needs a "name" in its YAML header.`);
  }
  if ("message" in header) {
    throw new Error(`${abs} has a "message" in its YAML header. The message is the Markdown body under the header.`);
  }
  if (header.memory_stores !== undefined) checkMemoryStores(header.memory_stores, abs);
  const payload = { ...header, message: body };
  checkSize(payload, `Deployment "${header.name}"`);
  return { kind: "deployment", name: header.name, path: abs, payload };
}

/** A Markdown file is a deployment when it is in a `deployments` folder or its header has a `schedule`. */
function isDeploymentFile(abs: string): boolean {
  if (basename(dirname(abs)) === "deployments") return true;
  try {
    return "schedule" in parseFrontmatter(readText(abs, abs), abs).header;
  } catch {
    return false;
  }
}

/**
 * The deployments at `path`: a deployment file, or a folder with deployment files in it or in its
 * `deployments` folder. A Markdown file in the folder itself counts when its header has a `schedule`
 * (or the folder is named `deployments`).
 */
export function loadDeployments(path: string): LoadedDeployment[] {
  const abs = resolve(path);
  if (!existsSync(abs)) throw new Error(`${abs} does not exist.`);
  if (statSync(abs).isFile()) return [loadDeployment(abs)];
  const files = (dir: string) =>
    existsSync(dir) && statSync(dir).isDirectory()
      ? readdirSync(dir).sort().filter((f) => extname(f).toLowerCase() === ".md").map((f) => join(dir, f))
      : [];
  const found = [...files(abs).filter(isDeploymentFile), ...files(join(abs, "deployments"))];
  if (found.length === 0) {
    throw new Error(`No deployments in ${abs}. Looked for .md files with a "schedule" in their header, and for deployments/*.md.`);
  }
  return found.map(loadDeployment);
}

const isYaml = (p: string) => [".yaml", ".yml"].includes(extname(p).toLowerCase());

/** A memory store definition: `memory/<name>.yaml` with `name` and an optional `description`. */
export function loadMemoryStore(path: string): LoadedMemoryStore {
  const abs = resolve(path);
  let data: unknown;
  try {
    data = YAML.parse(readText(abs, abs));
  } catch (err) {
    throw new Error(`${abs} is not valid YAML: ${(err as Error).message}`);
  }
  if (!data || typeof data !== "object" || Array.isArray(data)) {
    throw new Error(`${abs} must be a YAML mapping that describes one memory store.`);
  }
  const o = data as Record<string, unknown>;
  const unknown = Object.keys(o).filter((k) => k !== "name" && k !== "description");
  if (unknown.length) {
    throw new Error(`${abs} has an unknown key "${unknown[0]}". A memory store has only "name" and "description".`);
  }
  if (typeof o.name !== "string" || !STORE_NAME.test(o.name)) {
    throw new Error(
      `${abs} needs a "name" of lowercase letters, digits and -, starting with a letter or digit, at most 63 characters.`,
    );
  }
  if (o.description !== undefined && (typeof o.description !== "string" || o.description.length > 2000)) {
    throw new Error(`${abs}: "description" must be text of at most 2,000 characters.`);
  }
  const payload = { name: o.name, ...(o.description !== undefined ? { description: o.description as string } : {}) };
  return { kind: "memory_store", name: o.name, path: abs, payload };
}

/**
 * Find every definition at `path`: an agent folder, a manifest file, an
 * environment file, a memory store file, a deployment file, or a project folder. In a project
 * folder: `memory/*.yaml`, `environments/*.yaml`, `agents/<name>/agent.md`, child folders
 * `<name>/agent.md`, and `deployments/*.md`. Memory stores and environments come first, because
 * sessions of the agents may use them, and deployments last, because they name agents,
 * environments and stores.
 */
export function loadDefinitions(path: string): Definition[] {
  const abs = resolve(path);
  if (!existsSync(abs)) throw new Error(`${abs} does not exist.`);
  if (statSync(abs).isFile()) {
    if (isYaml(abs)) return [basename(dirname(abs)) === "memory" ? loadMemoryStore(abs) : loadEnvironment(abs)];
    if (extname(abs).toLowerCase() === ".md") {
      return [isDeploymentFile(abs) ? loadDeployment(abs) : loadAgent(abs)];
    }
    throw new Error(
      `${abs} is not an agent manifest or a deployment (.md), or an environment or memory store file (.yaml).`,
    );
  }
  if (existsSync(join(abs, "agent.md"))) return [loadAgent(abs)];

  const isDir = (p: string) => existsSync(p) && statSync(p).isDirectory();
  const children = (p: string) => (isDir(p) ? readdirSync(p).sort() : []);

  const defs: Definition[] = [];
  const memDir = join(abs, "memory");
  const stores = new Map<string, string>();
  for (const f of children(memDir)) {
    if (!isYaml(f)) continue;
    const store = loadMemoryStore(join(memDir, f));
    const prev = stores.get(store.name);
    if (prev) throw new Error(`Two memory stores are named "${store.name}": ${prev} and ${store.path}.`);
    stores.set(store.name, store.path);
    defs.push(store);
  }
  const envDir = join(abs, "environments");
  for (const f of children(envDir)) {
    if (isYaml(f)) defs.push(loadEnvironment(join(envDir, f)));
  }
  const agentDirs: string[] = [];
  for (const d of children(join(abs, "agents"))) {
    if (existsSync(join(abs, "agents", d, "agent.md"))) agentDirs.push(join(abs, "agents", d));
  }
  for (const d of children(abs)) {
    if (d === "agents" || d === "environments" || d === "deployments" || d === "memory") continue;
    if (isDir(join(abs, d)) && existsSync(join(abs, d, "agent.md"))) agentDirs.push(join(abs, d));
  }
  const agents = agentDirs.map((d) => loadAgent(d));
  const seen = new Map<string, string>();
  for (const a of agents) {
    const prev = seen.get(a.name);
    if (prev) throw new Error(`Two agents are named "${a.name}": ${prev} and ${a.manifestPath}.`);
    seen.set(a.name, a.manifestPath);
  }
  defs.push(...agents);
  const depDir = join(abs, "deployments");
  for (const f of children(depDir)) {
    if (extname(f).toLowerCase() === ".md") defs.push(loadDeployment(join(depDir, f)));
  }
  if (defs.length === 0) {
    const entries = children(abs).filter((e) => !e.startsWith("."));
    const found = entries.length ? `It contains: ${entries.slice(0, 12).join(", ")}${entries.length > 12 ? ", ..." : ""}.` : "It is empty.";
    throw new Error(
      `Nothing to apply in ${abs}. Looked for agent.md, <name>/agent.md, agents/<name>/agent.md, environments/*.yaml, memory/*.yaml and deployments/*.md. ${found}`,
    );
  }
  return defs;
}
