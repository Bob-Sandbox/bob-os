import { randomBytes } from "node:crypto";
import { chmodSync, copyFileSync, existsSync, mkdirSync, readdirSync, readFileSync, unlinkSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { readEnvFile, writeEnvFile } from "./envfile.js";

export const DEFAULT_STACK = "bobos";
export const DEFAULT_PORT = 7700;

/** One Bob OS server that the CLI talks to. The token is never printed. */
export interface Server {
  name: string;
  url: string;
  token?: string;
  /** The project to work in (docs/PROJECTS.md section 10). None: the project of the token, or `default`. */
  project?: string;
}

/** `~/.bobos/config.json`: the servers and the name of the current one. No vault key. */
export interface Config {
  servers: Server[];
  current?: string;
}

const NAME_RE = /^[a-z0-9][a-z0-9-]*$/;

/** Stack names and server names: lowercase letters, digits and dashes. */
export function validateName(name: string, what = "stack"): string {
  if (!NAME_RE.test(name)) {
    throw new Error(`Invalid ${what} name "${name}". Use lowercase letters, digits and dashes.`);
  }
  return name;
}

/** The folder for CLI state. `BOBOS_HOME` overrides `~/.bobos`. */
export function bobosHome(env: NodeJS.ProcessEnv = process.env): string {
  return env.BOBOS_HOME || join(homedir(), ".bobos");
}

export function configPath(env: NodeJS.ProcessEnv = process.env): string {
  return join(bobosHome(env), "config.json");
}

/** The folder of one local stack: compose files and its `.env`. */
export function stackDir(stack: string, env: NodeJS.ProcessEnv = process.env): string {
  return join(bobosHome(env), "local", stack);
}

/** The server name of a local stack: `local` for the default stack, `local-<stack>` for others. */
export function localServerName(stack: string): string {
  return stack === DEFAULT_STACK ? "local" : `local-${stack}`;
}

function writePrivate(path: string, text: string): void {
  writeFileSync(path, text, { mode: 0o600 });
  // writeFileSync keeps the mode of an existing file; force 0600.
  chmodSync(path, 0o600);
}

function ensureHome(env: NodeJS.ProcessEnv): string {
  const dir = bobosHome(env);
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  return dir;
}

/** Read the config, migrating the pre-0.2 files first if there are any. */
export function loadConfig(env: NodeJS.ProcessEnv = process.env): Config {
  migrateOldConfig(env);
  const path = configPath(env);
  if (!existsSync(path)) return { servers: [] };
  let data: Partial<Config>;
  try {
    data = JSON.parse(readFileSync(path, "utf8"));
  } catch (err) {
    throw new Error(`Cannot read ${path}: ${(err as Error).message}`);
  }
  return { servers: Array.isArray(data.servers) ? data.servers : [], current: data.current || undefined };
}

export function saveConfig(config: Config, env: NodeJS.ProcessEnv = process.env): string {
  ensureHome(env);
  const path = configPath(env);
  const out: Config = { servers: config.servers, ...(config.current ? { current: config.current } : {}) };
  writePrivate(path, JSON.stringify(out, null, 2) + "\n");
  return path;
}

export function findServer(config: Config, name: string): Server | undefined {
  return config.servers.find((s) => s.name === name);
}

/** Add or replace a server by name. */
export function upsertServer(config: Config, server: Server): void {
  const i = config.servers.findIndex((s) => s.name === server.name);
  if (i >= 0) config.servers[i] = server;
  else config.servers.push(server);
}

/** A random API token. */
export function newToken(): string {
  return "bobos_" + randomBytes(32).toString("base64url");
}

/** A Fernet key: 32 random bytes, URL-safe base64 with padding. */
export function newFernetKey(): string {
  return randomBytes(32).toString("base64").replace(/\+/g, "-").replace(/\//g, "_");
}

/** A database password. */
export function newPassword(): string {
  return randomBytes(24).toString("base64url");
}

// -- Migration from the pre-0.2 config ---------------------------------------------------

/** The per-stack state that `bobos up` kept before 0.2. */
interface OldConfig {
  project?: string;
  api_url?: string;
  api_token?: string;
  vault_key?: string;
  db_password?: string;
  engine?: string;
  version?: string;
  port?: number;
  fake_bob?: boolean;
}

/** What one old stack became. */
export interface MigratedStack {
  stack: string;
  server: string;
  from: string;
  backup: string;
}

/** A marker in the stack folder: this stack was made by the old `bobos up` and must be taken over. */
export const LEGACY_MARKER = "legacy.json";

function isOldShape(data: unknown): data is OldConfig {
  return Boolean(data && typeof data === "object" && !("servers" in data) && ("api_url" in data || "api_token" in data));
}

/**
 * Move the pre-0.2 config into the new form, without losing anything:
 *
 * - `config.json` (the default stack) and each `config.<project>.json` become a server named
 *   `local` or `local-<project>`, with the old URL and token.
 * - The token, the vault key and the database password go into `~/.bobos/local/<stack>/.env`,
 *   so that `bobos local up` can take the old stack over with the same secrets.
 * - Each old file is kept as `<file>.bak` (mode 0600).
 *
 * Runs on every load and does nothing when there is nothing old.
 */
export function migrateOldConfig(env: NodeJS.ProcessEnv = process.env): MigratedStack[] {
  const home = bobosHome(env);
  if (!existsSync(home)) return [];
  const main = join(home, "config.json");
  const sources: { file: string; stack: string; data: OldConfig }[] = [];
  let mainData: unknown;
  if (existsSync(main)) {
    try {
      mainData = JSON.parse(readFileSync(main, "utf8"));
    } catch {
      mainData = undefined;
    }
    if (isOldShape(mainData)) sources.push({ file: main, stack: mainData.project || DEFAULT_STACK, data: mainData });
  }
  for (const f of readdirSync(home)) {
    const m = /^config\.([a-z0-9][a-z0-9-]*)\.json$/.exec(f);
    if (!m) continue;
    try {
      const data = JSON.parse(readFileSync(join(home, f), "utf8"));
      if (isOldShape(data)) sources.push({ file: join(home, f), stack: m[1]!, data });
    } catch {
      // Not ours to judge: leave a file that does not parse alone.
    }
  }
  if (sources.length === 0) return [];

  const config: Config = isOldShape(mainData) || mainData === undefined
    ? { servers: [] }
    : { servers: (mainData as Config).servers ?? [], current: (mainData as Config).current };
  const done: MigratedStack[] = [];
  for (const { file, stack, data } of sources) {
    const server = localServerName(stack);
    if (data.api_url && !findServer(config, server)) {
      upsertServer(config, { name: server, url: data.api_url.replace(/\/+$/, ""), token: data.api_token });
    }
    if (stack === DEFAULT_STACK && file === main && !config.current) config.current = server;
    writeLegacyStack(stack, data, env);
    const backup = `${file}.bak`;
    copyFileSync(file, backup);
    chmodSync(backup, 0o600);
    done.push({ stack, server, from: file, backup });
  }
  // The new config.json goes in place last, so that a crash leaves the old files readable.
  saveConfig(config, env);
  // The .bak copy is the backup of a per-project file; the original would be migrated again.
  for (const { from } of done) {
    if (from !== main) unlinkSync(from);
  }
  return done;
}

/** Write the old stack's secrets and settings into its new `.env`, and mark it for takeover. */
function writeLegacyStack(stack: string, old: OldConfig, env: NodeJS.ProcessEnv): void {
  const dir = stackDir(stack, env);
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  const envPath = join(dir, ".env");
  const current = readEnvFile(envPath);
  // Keys already in a newer .env win; the old config fills only what is missing.
  const fromOld: Record<string, string | undefined> = {
    COMPOSE_PROJECT_NAME: stack,
    BOBOS_API_TOKEN: old.api_token,
    BOBOS_VAULT_KEY: old.vault_key,
    POSTGRES_PASSWORD: old.db_password,
    BOBOS_PORT: old.port ? String(old.port) : undefined,
  };
  for (const [k, v] of Object.entries(fromOld)) {
    if (v !== undefined && current[k] === undefined) current[k] = v;
  }
  writeEnvFile(envPath, current);
  const marker = join(dir, LEGACY_MARKER);
  if (!existsSync(marker)) {
    writePrivate(
      marker,
      JSON.stringify({ stack, engine: old.engine ?? null, version: old.version ?? null, fake_bob: Boolean(old.fake_bob) }, null, 2) + "\n",
    );
  }
}
