import type { Command } from "commander";
import { ApiClient, ApiError, type ApiTarget as BaseTarget } from "./api.js";
import { DEFAULT_STACK, findServer, loadConfig, localServerName, validateName } from "./config.js";
import { printError } from "./output.js";

/** Where API commands go, and the name to show for it. */
export interface ApiTarget extends BaseTarget {
  /** The server name, or `BOBOS_API_URL` when the environment gives the URL. */
  name: string;
}

/**
 * The stack named by `--stack`, then `BOBOS_STACK` or `BOBOS_PROJECT`, if any. `BOBOS_PROJECT`
 * keeps its old meaning, the stack, because the server and scripts use it so; the project of a
 * call is `BOBOS_PROJECT_NAME`.
 */
export function explicitStack(cmd: Command, env: NodeJS.ProcessEnv = process.env): string | undefined {
  const o = cmd.optsWithGlobals();
  const name = (o.stack as string | undefined) || env.BOBOS_STACK || env.BOBOS_PROJECT;
  return name ? validateName(name) : undefined;
}

/** The local stack of a `bobos local` command: the explicit one, or `bobos`. */
export function stackOf(cmd: Command, env: NodeJS.ProcessEnv = process.env): string {
  return explicitStack(cmd, env) ?? DEFAULT_STACK;
}

/**
 * The server of an API command:
 *
 * 1. `BOBOS_API_URL` (with `BOBOS_API_TOKEN`) overrides everything.
 * 2. `--server <name>` or `BOBOS_SERVER`.
 * 3. `--stack <name>`: the server of that local stack.
 * 4. The current server.
 *
 * `BOBOS_API_TOKEN` alone replaces the token of the chosen server. The project is `--project`,
 * else `BOBOS_PROJECT_NAME`, else the project of the server entry.
 */
export function resolveTarget(
  opts: { server?: string; stack?: string; project?: string },
  env: NodeJS.ProcessEnv = process.env,
): ApiTarget {
  const project = opts.project || env.BOBOS_PROJECT_NAME || undefined;
  if (env.BOBOS_API_URL) {
    return { url: env.BOBOS_API_URL.replace(/\/+$/, ""), token: env.BOBOS_API_TOKEN || undefined, name: "BOBOS_API_URL", project };
  }
  const config = loadConfig(env);
  const name = opts.server || env.BOBOS_SERVER || (opts.stack ? localServerName(opts.stack) : undefined) || config.current;
  if (!name) {
    throw new Error(
      "No Bob OS server is selected. Run `bobos local up` to start one on this machine, or `bobos login <url>` to connect to one.",
    );
  }
  const server = findServer(config, name);
  if (!server) {
    const hint = name.startsWith("local")
      ? `Run \`bobos local up${opts.stack && opts.stack !== DEFAULT_STACK ? ` --stack ${opts.stack}` : ""}\` first`
      : `Run \`bobos login <url> --name ${name}\` first`;
    throw new Error(`There is no server named "${name}". ${hint}, or see \`bobos servers list\`.`);
  }
  const token = env.BOBOS_API_TOKEN || server.token;
  if (!token) {
    throw new Error(`You are logged out of server "${name}". Run \`bobos login ${server.url} --name ${name}\`.`);
  }
  return { url: server.url.replace(/\/+$/, ""), token, name, project: project ?? server.project };
}

export function targetOf(cmd: Command): ApiTarget {
  const o = cmd.optsWithGlobals();
  return resolveTarget({ server: o.server as string | undefined, stack: explicitStack(cmd), project: o.project as string | undefined });
}

export function clientOf(cmd: Command): ApiClient {
  return new ApiClient(targetOf(cmd));
}

/** The flags that select the same server and project again, for hints such as `bobos --stack dev sessions ...`. */
export function targetFlag(cmd: Command): string {
  const o = cmd.optsWithGlobals();
  const project = o.project ? ` --project ${o.project}` : "";
  if (o.server) return ` --server ${o.server}${project}`;
  const stack = explicitStack(cmd);
  return `${stack ? ` --stack ${stack}` : ""}${project}`;
}

/** A failure that has already been reported, with the exit code to use. */
export class Exit extends Error {
  constructor(public code: number) {
    super(`exit ${code}`);
  }
}

/**
 * Wrap a command action: errors go to stderr with a non-zero exit code.
 * Exit 1 for user and API errors, 2 for system faults.
 */
export function act<A extends unknown[]>(
  fn: (...args: A) => Promise<void> | void,
): (...args: A) => Promise<void> {
  return async (...args: A) => {
    try {
      await fn(...args);
    } catch (err) {
      if (err instanceof Exit) {
        process.exitCode = err.code;
        return;
      }
      if ((err as { name?: string }).name === "AbortError") {
        process.exitCode = 130;
        return;
      }
      printError(err instanceof Error ? err.message : String(err));
      process.exitCode = err instanceof ApiError ? err.exitCode : 1;
    }
  };
}
