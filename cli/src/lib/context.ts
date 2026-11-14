import type { Command } from "commander";
import { ApiClient, ApiError } from "./api.js";
import { DEFAULT_PROJECT, resolveApiTarget, validateProject } from "./config.js";
import { printError } from "./output.js";

/** The project from `--project`, then `BOBOS_PROJECT`, then the default. */
export function projectOf(cmd: Command): string {
  const opt = cmd.optsWithGlobals().project as string | undefined;
  return validateProject(opt || process.env.BOBOS_PROJECT || DEFAULT_PROJECT);
}

export function clientOf(cmd: Command): ApiClient {
  return new ApiClient(resolveApiTarget(projectOf(cmd)));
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
