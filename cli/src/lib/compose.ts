import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { basename, dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { parse as parseYaml } from "yaml";
import { detectEngine, run, type EngineName } from "./engine.js";

/** The compose tool: `podman compose` (with its provider) or `docker compose`. */
export interface ComposeTool {
  engine: EngineName;
  /** The program to run: `podman` or `docker`. */
  bin: string;
  /** What runs the compose file: `docker-compose`, `podman-compose` or `docker compose`. */
  provider: string;
}

/**
 * Find the compose tool. `BOBOS_ENGINE` or the stack's stored engine wins; otherwise
 * `podman compose` first, then `docker compose`.
 */
export function detectCompose(preferred?: string): ComposeTool {
  const engine = detectEngine(preferred);
  if (engine === "podman") {
    const r = run("podman", ["compose", "version"]);
    if (r.code !== 0) {
      throw new Error(
        "`podman compose` does not work. It needs a compose provider: install podman-compose or docker-compose. " +
          `(${(r.stderr || r.stdout).trim().split("\n")[0] ?? ""})`,
      );
    }
    return { engine, bin: "podman", provider: composeProvider(r.stdout + "\n" + r.stderr) };
  }
  const r = run("docker", ["compose", "version"]);
  if (r.code !== 0) throw new Error("`docker compose` does not work. Install the Docker Compose plugin.");
  return { engine, bin: "docker", provider: "docker compose" };
}

/** The provider behind `podman compose`, from the output of `podman compose version`. */
export function composeProvider(output: string): string {
  const m = /external compose provider "([^"]+)"/.exec(output);
  if (m) return basename(m[1]!);
  if (/podman-compose/i.test(output)) return "podman-compose";
  if (/docker compose|docker-compose/i.test(output)) return "docker-compose";
  return "unknown";
}

/** The compose arguments for one stack. The command runs in the stack folder. */
export function composeArgs(stack: string, files: string[], sub: string[]): string[] {
  return ["compose", "-p", stack, "--env-file", ".env", ...files.flatMap((f) => ["-f", f]), ...sub];
}

/** The files of a stack folder that compose reads, in order. */
export function composeFiles(dir: string, opts: { sandboxes: boolean; override: boolean }): string[] {
  const files = ["compose.yaml"];
  if (opts.sandboxes && existsSync(join(dir, "compose.sandboxes.yaml"))) files.push("compose.sandboxes.yaml");
  if (opts.override) files.push(OVERRIDE_FILE);
  return files;
}

export const OVERRIDE_FILE = "compose.override.yaml";

/**
 * The deployment bundle that this CLI carries. `BOBOS_DEPLOY_DIR` wins (tests, development).
 * A built CLI has it next to its code (`dist/deploy`); from source, the repository's `deploy/`.
 */
export function findBundle(env: NodeJS.ProcessEnv = process.env): string {
  if (env.BOBOS_DEPLOY_DIR) {
    const dir = resolve(env.BOBOS_DEPLOY_DIR);
    if (!existsSync(join(dir, "compose.yaml"))) throw new Error(`BOBOS_DEPLOY_DIR=${dir} has no compose.yaml.`);
    return dir;
  }
  let dir = dirname(fileURLToPath(import.meta.url));
  for (;;) {
    if (existsSync(join(dir, "deploy", "compose.yaml"))) return join(dir, "deploy");
    const parent = dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  throw new Error("This CLI has no deployment bundle (deploy/compose.yaml). Reinstall the CLI, or set BOBOS_DEPLOY_DIR.");
}

/** The files of the bundle that a stack folder gets: everything but `.env` files and the README. */
export function bundleFiles(bundle: string, sub = ""): string[] {
  const out: string[] = [];
  for (const f of readdirSync(join(bundle, sub)).sort()) {
    const rel = sub ? join(sub, f) : f;
    if (statSync(join(bundle, rel)).isDirectory()) out.push(...bundleFiles(bundle, rel));
    else if (!/^\.env/.test(f) && f !== "README.md") out.push(rel);
  }
  return out;
}

/**
 * The named volumes of the bundle's compose file that a pre-0.2 stack has data in, mapped to
 * the old volume names: `pgdata` → `<stack>-pgdata`, `checkpoints` → `<stack>-checkpoints`.
 */
export function legacyVolumeMap(bundle: string, stack: string): Record<string, string> {
  const doc = parseYaml(readFileSync(join(bundle, "compose.yaml"), "utf8")) as { volumes?: Record<string, unknown> } | null;
  const declared = Object.keys(doc?.volumes ?? {});
  const out: Record<string, string> = {};
  for (const v of ["pgdata", "checkpoints"]) if (declared.includes(v)) out[v] = `${stack}-${v}`;
  return out;
}

/** The override file that points compose at the old volumes, so their data stays in use. */
export function overrideYaml(volumes: Record<string, string>): string {
  const lines = [
    "# Written by the bobos CLI. This stack was made by `bobos up` before 0.2;",
    "# its data stays in the old volumes. Do not remove this file while they hold data.",
    "volumes:",
  ];
  for (const [k, name] of Object.entries(volumes)) lines.push(`  ${k}:`, "    external: true", `    name: ${name}`);
  return lines.join("\n") + "\n";
}

/** One service of `compose ps --format json`, from Docker Compose or podman-compose. */
export interface ServiceState {
  service: string;
  name: string;
  state: string;
  health?: string;
}

export function parseComposePs(text: string): ServiceState[] {
  const t = text.trim();
  if (!t) return [];
  let rows: Record<string, any>[];
  try {
    const data = JSON.parse(t);
    rows = Array.isArray(data) ? data : [data];
  } catch {
    rows = t.split("\n").filter((l) => l.trim().startsWith("{")).map((l) => JSON.parse(l));
  }
  return rows.map((r) => ({
    service: r.Service ?? r.Labels?.["com.docker.compose.service"] ?? "",
    name: r.Name ?? (Array.isArray(r.Names) ? r.Names[0] : r.Names) ?? "",
    state: String(r.State ?? r.Status ?? "").toLowerCase(),
    health: r.Health || undefined,
  }));
}
