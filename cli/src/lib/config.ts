import { randomBytes } from "node:crypto";
import { chmodSync, existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

export const DEFAULT_PROJECT = "bobos";
export const DEFAULT_PORT = 7700;

/** The CLI state for one stack. Secrets in here are never printed. */
export interface Config {
  project: string;
  api_url: string;
  api_token: string;
  vault_key: string;
  db_password: string;
  engine?: string;
  version?: string;
  port: number;
  fake_bob?: boolean;
}

const PROJECT_RE = /^[a-z0-9][a-z0-9-]*$/;

export function validateProject(name: string): string {
  if (!PROJECT_RE.test(name)) {
    throw new Error(
      `Invalid project name "${name}". Use lowercase letters, digits and dashes.`,
    );
  }
  return name;
}

/** The folder for CLI state. `BOBOS_HOME` overrides `~/.bobos`. */
export function bobosHome(env: NodeJS.ProcessEnv = process.env): string {
  return env.BOBOS_HOME || join(homedir(), ".bobos");
}

/** `config.json` for the default project, `config.<project>.json` for others. */
export function configPath(project: string, env: NodeJS.ProcessEnv = process.env): string {
  const file = project === DEFAULT_PROJECT ? "config.json" : `config.${project}.json`;
  return join(bobosHome(env), file);
}

export function loadConfig(
  project: string,
  env: NodeJS.ProcessEnv = process.env,
): Config | undefined {
  const path = configPath(project, env);
  if (!existsSync(path)) return undefined;
  try {
    return JSON.parse(readFileSync(path, "utf8")) as Config;
  } catch (err) {
    throw new Error(`Cannot read ${path}: ${(err as Error).message}`);
  }
}

export function saveConfig(config: Config, env: NodeJS.ProcessEnv = process.env): string {
  const dir = bobosHome(env);
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  const path = configPath(config.project, env);
  writeFileSync(path, JSON.stringify(config, null, 2) + "\n", { mode: 0o600 });
  // writeFileSync keeps the mode of an existing file; force 0600.
  chmodSync(path, 0o600);
  return path;
}

/** A random API token. */
export function newToken(): string {
  return "bobos_" + randomBytes(32).toString("base64url");
}

/** A Fernet key: 32 random bytes, URL-safe base64 with padding. */
export function newFernetKey(): string {
  return randomBytes(32).toString("base64").replace(/\+/g, "-").replace(/\//g, "_");
}

/**
 * Load the config for `project`, or make a new one with fresh secrets.
 * An existing token and vault key are always kept: the database depends on them.
 */
export function ensureConfig(
  project: string,
  port: number,
  env: NodeJS.ProcessEnv = process.env,
): { config: Config; created: boolean } {
  const existing = loadConfig(project, env);
  if (existing) {
    return {
      config: { ...existing, project, port, api_url: `http://127.0.0.1:${port}` },
      created: false,
    };
  }
  return {
    config: {
      project,
      port,
      api_url: `http://127.0.0.1:${port}`,
      api_token: newToken(),
      vault_key: newFernetKey(),
      db_password: randomBytes(24).toString("base64url"),
    },
    created: true,
  };
}

export interface ApiTarget {
  url: string;
  token?: string;
}

/**
 * Where API commands go. `BOBOS_API_URL` and `BOBOS_API_TOKEN` override the
 * config file, so that a script can talk to any server.
 */
export function resolveApiTarget(
  project: string,
  env: NodeJS.ProcessEnv = process.env,
): ApiTarget {
  const config = loadConfig(project, env);
  const url = env.BOBOS_API_URL || config?.api_url;
  if (!url) {
    const flag = project === DEFAULT_PROJECT ? "" : ` --project ${project}`;
    throw new Error(
      `Bob OS is not set up for project "${project}". Run \`bobos up${flag}\` first, or set BOBOS_API_URL.`,
    );
  }
  return { url: url.replace(/\/+$/, ""), token: env.BOBOS_API_TOKEN || config?.api_token };
}
