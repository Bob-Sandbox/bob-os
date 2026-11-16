import type { Command } from "commander";
import { ApiClient, ApiError } from "../lib/api.js";
import { findServer, loadConfig, saveConfig, upsertServer, validateName } from "../lib/config.js";
import { act, targetOf } from "../lib/context.js";
import { outputDetail, outputList, reportMutation } from "../lib/output.js";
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

/** The identity of a call: `GET /v1/me` (docs/PROJECTS.md section 2). */
export interface Me {
  project: string;
  role: string;
  member: { id: string; name: string };
  /** True only for the installation key. */
  installation: boolean;
  /** `installation` for the installation key and admin keys, `project` for a member key. An older server does not send it. */
  scope?: "installation" | "project";
}

/** The token works in any project: the installation key or an admin key. */
export function anyProject(me: Me): boolean {
  return me.scope ? me.scope === "installation" : me.installation;
}

/** `GET /v1/me`, or undefined for a server from before projects, which has no such route. */
export async function getMe(client: ApiClient): Promise<Me | undefined> {
  try {
    return await client.get<Me>("/v1/me");
  } catch (err) {
    if (err instanceof ApiError && err.status === 404 && err.code !== "project_not_found") return undefined;
    throw err;
  }
}

async function login(cmd: Command, rawUrl: string, opts: { name?: string; tokenStdin?: boolean; insecure?: boolean }) {
  const url = checkLoginUrl(rawUrl, opts.insecure);
  const name = validateName(opts.name ?? nameFromUrl(url), "server");
  const token = await readToken(opts.tokenStdin);
  const info = await verifyServer(url, token);
  const asked = (cmd.optsWithGlobals().project as string | undefined) || process.env.BOBOS_PROJECT_NAME || undefined;
  let me: Me | undefined;
  try {
    me = await getMe(new ApiClient({ url, token, project: asked }));
  } catch (err) {
    throw new Error(`${(err as Error).message} Nothing was saved.`);
  }
  // A member key stores its project. The installation key and an admin key store one only when it was asked for.
  const project = me && !anyProject(me) ? me.project : asked;
  const config = loadConfig();
  upsertServer(config, { name, url, token, ...(project ? { project } : {}) });
  config.current = name;
  saveConfig(config);
  reportMutation(
    cmd,
    { name, url, current: true, version: info.version ?? null, project: me?.project ?? null, role: me?.role ?? null, member: me?.member.name ?? null },
    `Logged in to ${url} as server "${name}"${info.version ? ` (version ${info.version})` : ""}.` +
      (me ? ` Project ${me.project}, role ${me.role}, member ${me.member.name}.` : "") +
      " It is now the current server.",
  );
}

async function whoami(cmd: Command) {
  const target = targetOf(cmd);
  const me = await getMe(new ApiClient(target));
  if (!me) throw new Error(`The server at ${target.url} has no projects: it is older than this CLI.`);
  outputDetail(cmd, me as unknown as Record<string, unknown>, {
    labels: ["Server", "Project", "Role", "Member", "Key"],
    keys: ["server", "project", "role", "member", "key"],
    display: {
      server: `${target.name} · ${target.url}`,
      project: me.project,
      role: me.role,
      member: me.member.name,
      key: me.installation ? "the installation key" : anyProject(me) ? `an admin key (${me.member.id})` : `a key of the project (${me.member.id})`,
    },
  });
}

/** `projects use`: store the project on the current server entry. */
export async function useProject(cmd: Command, project: string) {
  const target = targetOf(cmd);
  if (target.name === "BOBOS_API_URL") {
    throw new Error("BOBOS_API_URL is set, so there is no server entry to store the project on. Set BOBOS_PROJECT_NAME instead.");
  }
  const client = new ApiClient({ ...target, project: undefined });
  const me = await getMe(client);
  if (!me) throw new Error(`The server at ${target.url} has no projects: it is older than this CLI.`);
  if (!anyProject(me) && me.project !== project) {
    throw new Error(`The token of server "${target.name}" is a key of the project ${me.project}. A project key works only in its own project.`);
  }
  // Checks that the project exists, with the server's message if it does not.
  if (anyProject(me)) {
    const p = await client.get<{ archived?: boolean }>(`/v1/projects/${encodeURIComponent(project)}`);
    if (p?.archived) throw new Error(`The project ${project} is archived. Nothing was stored.`);
  }
  const config = loadConfig();
  const server = findServer(config, target.name)!;
  server.project = project;
  saveConfig(config);
  reportMutation(cmd, { server: target.name, project }, `Server "${target.name}" now works in the project ${project}.`);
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
    .command("whoami")
    .description("Show the server, the project, the role and the member name")
    .action(act(async (_opts, cmd: Command) => whoami(cmd)));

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
