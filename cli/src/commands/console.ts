import { spawn } from "node:child_process";
import type { Command } from "commander";
import { resolveApiTarget } from "../lib/config.js";
import { act, projectOf } from "../lib/context.js";
import { info, print, printJson } from "../lib/output.js";

/**
 * The console URL with the API token in the fragment. A browser never sends the fragment to a
 * server, so the token stays out of server logs, proxies and the Referer header.
 */
export function consoleUrl(apiUrl: string, token: string): string {
  return `${apiUrl.replace(/\/+$/, "")}/console/#token=${encodeURIComponent(token)}`;
}

function openBrowser(url: string): Promise<boolean> {
  const [cmd, args] =
    process.platform === "darwin" ? ["open", [url]]
    : process.platform === "win32" ? ["cmd", ["/c", "start", "", url]]
    : ["xdg-open", [url]];
  return new Promise((resolve) => {
    const child = spawn(cmd, args as string[], { stdio: "ignore", detached: true });
    child.on("error", () => resolve(false));
    child.on("spawn", () => {
      child.unref();
      resolve(true);
    });
  });
}

async function consoleCommand(cmd: Command, opts: { print?: boolean }) {
  const target = resolveApiTarget(projectOf(cmd));
  if (!target.token) {
    throw new Error("No API token for this stack. Run `bobos up` first, or set BOBOS_API_TOKEN.");
  }
  const url = consoleUrl(target.url, target.token);
  if (opts.print) {
    // The plain URL, so that `$(bobos console --print)` works; --json gives an object.
    if (cmd.optsWithGlobals().json) printJson({ url });
    else print(url);
    return;
  }
  info(`Opening the Bob OS console at ${target.url}/console/`);
  if (!(await openBrowser(url))) {
    info("Could not open a browser. Open this URL (it contains the API token; do not share it):");
    print(url);
  }
}

export function registerConsole(program: Command): void {
  program
    .command("console")
    .description("Open the Bob OS web console in your browser, signed in with this stack's API token")
    .option("--print", "print the URL (with the token) instead of opening a browser")
    .action(act(async (opts, cmd: Command) => consoleCommand(cmd, opts)));
}
