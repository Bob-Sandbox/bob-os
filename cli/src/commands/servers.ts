import type { Command } from "commander";
import { ApiClient, ApiError } from "../lib/api.js";
import { findServer, loadConfig, saveConfig, upsertServer, validateName } from "../lib/config.js";
import { act } from "../lib/context.js";
import { outputList, reportMutation } from "../lib/output.js";
import { hiddenInput, readStdin } from "../lib/prompt.js";

/** True for a host name or address that never leaves this machine. */
export function isLoopback(host: string): boolean {
  const h = host.replace(/^\[|\]$/g, "").toLowerCase();
  return h === "localhost" || h.endsWith(".localhost") || h === "::1" || /^127(\.\d{1,3}){3}$/.test(h);
}

/**
 * Check a server URL for `login`. Only http and https; plain http only to this machine,
 * unless `insecure`, because the token would cross the network in clear text.
 */
export function checkLoginUrl(raw: string, insecure = false): string {
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    throw new Error(`"${raw}" is not a URL. Give the full address, for example https://bobos.example.com.`);
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") throw new Error(`Use an http or https URL, not ${url.protocol}.`);
  if (url.username || url.password) throw new Error("The URL must not contain a user name or password.");
  if (url.search || url.hash) throw new Error("The URL must not contain a query or a fragment.");
  if (url.protocol === "http:" && !isLoopback(url.hostname) && !insecure) {
    throw new Error(
      `${url.host} is not on this machine, and plain http would send the token unencrypted. Use https, or add --insecure if you accept that.`,
    );
  }
  return url.toString().replace(/\/+$/, "");
}

/** A server name from the URL's host: `bobos.example.com` → `bobos-example-com`. */
export function nameFromUrl(url: string): string {
  const n = new URL(url).host.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
  return n || "server";
}

/** The token from stdin (`--token-stdin`) or a hidden prompt. Never an argument. */
async function readToken(fromStdin?: boolean): Promise<string> {
  let token: string;
  if (fromStdin) token = await readStdin();
  else if (process.stdin.isTTY) token = await hiddenInput("API token (input is hidden): ");
  else throw new Error("No terminal to ask for the token. Pipe it in with --token-stdin.");
  token = token.trim();
  if (!token) throw new Error("The token is empty.");
  return token;
}

/**
 * Check that the server answers and takes the token: `/v1/status`, or for a server from before
 * 0.2, `/v1/health` (no auth) and then an authenticated read.
 */
export async function verifyServer(url: string, token: string): Promise<{ version?: string }> {
  const client = new ApiClient({ url, token });
  const refused = (err: unknown) =>
    err instanceof ApiError && (err.status === 401 || err.status === 403)
      ? new Error(`The server at ${url} refused the token. Nothing was saved.`)
      : err;
  try {
    return await client.get<{ version?: string }>("/v1/status");
  } catch (err) {
    if (!(err instanceof ApiError) || err.status !== 404) throw refused(err);
  }
  const health = await client.get<{ status?: string; version?: string }>("/v1/health");
  if (health?.status !== "ok") throw new Error(`The server at ${url} is not healthy. Nothing was saved.`);
  try {
    await client.get("/v1/agents");
  } catch (err) {
    throw refused(err);
  }
  return health;
}

async function login(cmd: Command, rawUrl: string, opts: { name?: string; tokenStdin?: boolean; insecure?: boolean }) {
  const url = checkLoginUrl(rawUrl, opts.insecure);
  const name = validateName(opts.name ?? nameFromUrl(url), "server");
  const token = await readToken(opts.tokenStdin);
  const info = await verifyServer(url, token);
  const config = loadConfig();
  upsertServer(config, { name, url, token });
  config.current = name;
  saveConfig(config);
  reportMutation(
    cmd,
    { name, url, current: true, version: info.version ?? null },
    `Logged in to ${url} as server "${name}"${info.version ? ` (version ${info.version})` : ""}. It is now the current server.`,
  );
}

async function logout(cmd: Command, name: string | undefined) {
  const config = loadConfig();
  const n = name ?? config.current;
  if (!n) throw new Error("No server is current. Name the server: `bobos logout <name>`.");
  const s = findServer(config, n);
  if (!s) throw new Error(`There is no server named "${n}". See \`bobos servers list\`.`);
  delete s.token;
  saveConfig(config);
  reportMutation(cmd, { name: n, logged_out: true }, `Logged out of "${n}": its token is removed. \`bobos login ${s.url} --name ${n}\` logs in again.`);
}

export function registerServers(program: Command): void {
  program
    .command("login <url>")
    .description("Connect to a Bob OS server. The token comes from a hidden prompt or from stdin")
    .option("--name <name>", "the name of the server (default: from the host name)")
    .option("--token-stdin", "read the token from stdin")
    .option("--insecure", "allow plain http to a host that is not this machine")
    .action(act(async (url: string, opts, cmd: Command) => login(cmd, url, opts)));

  program
    .command("logout [name]")
    .description("Remove the token of a server (default: the current one)")
    .action(act(async (name: string | undefined, _opts, cmd: Command) => logout(cmd, name)));

  const servers = program.command("servers").description("The Bob OS servers that this CLI knows");

  servers
    .command("list")
    .description("List the servers; * marks the current one")
    .action(
      act(async (_opts, cmd: Command) => {
        const config = loadConfig();
        // Never the token: only whether there is one.
        const rows = config.servers.map((s) => ({
          name: s.name,
          url: s.url,
          current: s.name === config.current,
          logged_in: Boolean(s.token),
        }));
        await outputList(cmd, { servers: rows, current: config.current ?? null }, {
          rows,
          columns: ["", "NAME", "URL", "LOGGED IN"],
          keys: ["current", "name", "url", "logged_in"],
          hints: {
            current: { format: (v) => (v ? "*" : "") },
            name: { protected: true },
            logged_in: { format: (v) => (v ? "yes" : "no") },
          },
        });
      }),
    );

  servers
    .command("use <name>")
    .description("Make a server the current one")
    .action(
      act(async (name: string, _opts, cmd: Command) => {
        const config = loadConfig();
        if (!findServer(config, name)) throw new Error(`There is no server named "${name}". See \`bobos servers list\`.`);
        config.current = name;
        saveConfig(config);
        reportMutation(cmd, { name, current: true }, `"${name}" is now the current server.`);
      }),
    );

  servers
    .command("remove <name>")
    .description("Forget a server. A local stack keeps running; `bobos local up` adds it again")
    .action(
      act(async (name: string, _opts, cmd: Command) => {
        const config = loadConfig();
        if (!findServer(config, name)) throw new Error(`There is no server named "${name}". See \`bobos servers list\`.`);
        config.servers = config.servers.filter((s) => s.name !== name);
        if (config.current === name) config.current = undefined;
        saveConfig(config);
        reportMutation(cmd, { name, removed: true }, `Removed server "${name}".${config.current ? "" : " No server is current now: `bobos servers use <name>` picks one."}`);
      }),
    );
}
