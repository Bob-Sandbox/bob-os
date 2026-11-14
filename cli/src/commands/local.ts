import { spawn } from "node:child_process";
import { chmodSync, copyFileSync, existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { parse as parseYaml } from "yaml";
import chalk from "chalk";
import { Option, type Command } from "commander";
import { ApiClient } from "../lib/api.js";
import {
  DEFAULT_PORT,
  DEFAULT_STACK,
  findServer,
  LEGACY_MARKER,
  loadConfig,
  localServerName,
  newFernetKey,
  newPassword,
  newToken,
  saveConfig,
  stackDir,
  upsertServer,
} from "../lib/config.js";
import {
  bundleFiles,
  composeArgs,
  composeFiles,
  detectCompose,
  findBundle,
  parseComposePs,
  type ComposeTool,
} from "../lib/compose.js";
import { act, Exit, stackOf } from "../lib/context.js";
import {
  commands,
  egressBlock,
  engineRootless,
  engineSocket,
  environmentImages,
  hostAddresses,
  ROOTFUL_WARNING,
  run,
  runTee,
  sandboxImage,
  serverImage,
  stackNames,
} from "../lib/engine.js";
import { formatEnv, readEnvFile } from "../lib/envfile.js";
import { info, outputDetail, print, printJson, printWarning, reportMutation, wantsJson } from "../lib/output.js";
import { confirm } from "../lib/prompt.js";
import { cliVersion, findSourceRoot } from "../lib/source.js";

interface Health {
  status?: string;
  version?: string;
  sandbox_image?: string;
  engine?: string;
  database?: string;
}

/** The `.env` keys that hold secrets. Their values are never printed. */
export const SECRET_KEYS = ["BOBOS_API_TOKEN", "BOBOS_VAULT_KEY", "POSTGRES_PASSWORD"];

/** The CLI's own file in a stack folder: the engine that runs the stack. */
const STACK_FILE = "stack.json";

function step(msg: string): void {
  info(chalk.dim("· ") + msg);
}

/** One command of a plan. `cwd` is the stack folder for compose commands. */
export interface PlannedCommand {
  argv: string[];
  cwd?: string;
}

/**
 * Runs the changing steps of a `local` command, or only records them with `--dry-run`.
 * Read-only engine queries (inspect, ls, info) always run, so that the plan is exact.
 */
class Steps {
  commands: PlannedCommand[] = [];
  files: { path: string; content?: string; from?: string }[] = [];
  constructor(public dry: boolean) {}

  run(argv: string[], what: string, opts: { cwd?: string; env?: NodeJS.ProcessEnv; okToFail?: boolean } = {}): boolean {
    this.commands.push({ argv, ...(opts.cwd ? { cwd: opts.cwd } : {}) });
    if (this.dry) return true;
    const r = run(argv[0]!, argv.slice(1), { cwd: opts.cwd, env: opts.env });
    if (r.code !== 0) {
      if (opts.okToFail) return false;
      throw new Error(`${what} failed: ${(r.stderr.trim() || r.stdout.trim() || `exit ${r.code}`).slice(-2000)}`);
    }
    return true;
  }

  /** A long step whose output (pull and build progress) goes to stderr. */
  async visible(argv: string[], what: string, opts: { cwd?: string; env?: NodeJS.ProcessEnv } = {}): Promise<void> {
    this.commands.push({ argv, ...(opts.cwd ? { cwd: opts.cwd } : {}) });
    if (this.dry) return;
    const { code, output } = await runTee(argv[0]!, argv.slice(1), { cwd: opts.cwd, env: opts.env });
    if (code !== 0) {
      const hint = registryHint(output, argv[0]!);
      const tail = output.trim().split("\n").slice(-15).join("\n");
      throw new Error(`${what} failed (exit ${code}).${hint ? `\n${hint}` : ""}${tail ? `\n\n${tail}` : ""}`);
    }
  }

  write(path: string, content: string, opts: { display?: string; mode?: number } = {}): void {
    this.files.push({ path, content: opts.display ?? content });
    if (this.dry) return;
    mkdirSync(dirname(path), { recursive: true, mode: 0o700 });
    writeFileSync(path, content, { mode: opts.mode ?? 0o644 });
    if (opts.mode !== undefined) chmodSync(path, opts.mode);
  }

  copy(from: string, to: string): void {
    this.files.push({ path: to, from });
    if (this.dry) return;
    mkdirSync(dirname(to), { recursive: true, mode: 0o700 });
    copyFileSync(from, to);
  }
}

/** The next step when a registry refuses a pull: the images are private. */
export function registryHint(output: string, engine: string): string | undefined {
  if (!/\b(401|403)\b|denied|unauthorized|Requesting bearer token/i.test(output)) return undefined;
  return (
    `The registry refused the images: they are private. Log in with \`${engine === "sh" ? "podman" : engine} login ghcr.io\` ` +
    "and a token that has read:packages, or build them from source with `bobos local up --build`."
  );
}

/** `${NAME}`, `${NAME:-default}` and `${NAME:?message}` of compose, from the `.env` values. */
export function expandVars(text: string, vars: Record<string, string>): string {
  let out = text;
  for (let i = 0; i < 4 && out.includes("${"); i++) {
    out = out.replace(/\$\{([A-Za-z_][A-Za-z0-9_]*)(?:(:?[-?])([^}]*))?\}/g, (_m, name: string, op?: string, arg?: string) => {
      const v = vars[name];
      const unset = v === undefined || (op?.startsWith(":") && v === "");
      if (unset && op?.endsWith("-")) return arg ?? "";
      return v ?? "";
    });
  }
  return out;
}

/** The images of the services of the compose files, with the `.env` values put in. */
export function composeImages(dir: string, files: string[], vars: Record<string, string>): string[] {
  const out = new Set<string>();
  for (const f of files) {
    const doc = parseYaml(readFileSync(join(dir, f), "utf8")) as { services?: Record<string, { image?: unknown }> } | null;
    for (const svc of Object.values(doc?.services ?? {})) {
      if (typeof svc?.image === "string") {
        const ref = expandVars(svc.image, vars);
        if (ref) out.add(ref);
      }
    }
  }
  return [...out];
}

/** The `.env` with the secret values replaced, for a plan. */
export function redactEnv(values: Record<string, string>, generated: string[]): string {
  const shown: Record<string, string> = {};
  for (const [k, v] of Object.entries(values)) {
    shown[k] = SECRET_KEYS.includes(k) ? (generated.includes(k) ? "<generated>" : "<kept>") : v;
  }
  return formatEnv(shown);
}

/** An image of a local build (no registry): it is replaced in `.env` when the stack pulls again. */
function isLocalImage(ref: string | undefined): boolean {
  return Boolean(ref && (ref.startsWith("localhost/") || !ref.split(":")[0]!.includes("/")));
}

/**
 * The published images, as `deploy/.env.example` writes them. Compose expands `${BOBOS_VERSION}`
 * from the same `.env`. The bundle needs both variables: podman-compose cannot expand a
 * variable inside the default of another one.
 */
export const PUBLISHED_IMAGES: Record<string, string> = {
  BOBOS_SERVER_IMAGE: "ghcr.io/bob-sandbox/bobos-server:${BOBOS_VERSION}",
  BOBOS_SANDBOX_IMAGE: "ghcr.io/bob-sandbox/bobos-sandbox:${BOBOS_VERSION}",
};

function readStackFile(dir: string): { engine?: string; legacy?: { engine?: string } } {
  const read = (f: string) => {
    try {
      return JSON.parse(readFileSync(join(dir, f), "utf8"));
    } catch {
      return undefined;
    }
  };
  return { engine: read(STACK_FILE)?.engine, legacy: read(LEGACY_MARKER) };
}

/** The compose tool of a stack: `BOBOS_ENGINE`, then the engine it ran on before. */
function composeOf(dir: string): ComposeTool {
  const s = readStackFile(dir);
  return detectCompose(s.engine ?? s.legacy?.engine ?? undefined);
}

/** Whether a container or network exists, and whether compose made it (by its labels). */
function inspect(engine: string, args: string[]): { exists: boolean; compose: boolean } {
  const r = run(engine, args);
  if (r.code !== 0) return { exists: false, compose: false };
  try {
    const d = JSON.parse(r.stdout)[0] ?? {};
    // Containers: Config.Labels. Docker networks: Labels. Podman networks: labels.
    const labels = d.Config?.Labels ?? d.Labels ?? d.labels ?? {};
    return { exists: true, compose: Object.keys(labels).some((k) => k.startsWith("com.docker.compose.") || k.startsWith("io.podman.compose.")) };
  } catch {
    return { exists: true, compose: false };
  }
}

function containerInfo(engine: string, name: string): { exists: boolean; compose: boolean } {
  return inspect(engine, commands.containerInspect(name));
}

/**
 * What `local up` finds of a stack that `bobos up` made before 0.2: plain containers and a
 * network with the names that the bundle uses too. They must go before compose can start.
 * The volumes (`<stack>-pgdata`, `<stack>-checkpoints`) also have the bundle's names, so
 * compose uses them as they are.
 */
export interface Takeover {
  containers: string[];
  network?: string;
  volumes: string[];
}

function findLegacy(engine: string, stack: string): Takeover | undefined {
  const n = stackNames(stack);
  const containers = [n.server, n.postgres].filter((c) => {
    const i = containerInfo(engine, c);
    return i.exists && !i.compose;
  });
  const net = inspect(engine, commands.networkExists(n.network));
  const network = net.exists && !net.compose ? n.network : undefined;
  if (containers.length === 0 && !network) return undefined;
  const volumes = [n.pgVolume, n.checkpointVolume].filter((v) => run(engine, commands.volumeExists(v)).code === 0);
  return { containers, ...(network ? { network } : {}), volumes };
}

export async function waitForHealth(url: string, timeoutMs: number, progress = true): Promise<Health | undefined> {
  const client = new ApiClient({ url });
  const start = Date.now();
  let last = start;
  while (Date.now() - start < timeoutMs) {
    try {
      const h = await client.get<Health>("/v1/health");
      if (h?.status === "ok") return h;
    } catch {
      // not up yet
    }
    if (progress && Date.now() - last >= 5000) {
      step(`Still waiting for the server (${Math.round((Date.now() - start) / 1000)}s)`);
      last = Date.now();
    }
    await new Promise((r) => setTimeout(r, 1000));
  }
  return undefined;
}

/**
 * The images of a `--build` from source, with the scripts of `images/` (see images/README.md).
 * The agno backend needs the agno sandbox target and the server with the Agno patches.
 */
export function buildPlan(
  root: string,
  version: string,
  backend: "native" | "agno",
): { argv: string[]; image: string; env: Record<string, string> }[] {
  const agno = backend === "agno";
  const sandbox = agno ? `${sandboxImage(version)}-agno` : sandboxImage(version);
  const server = serverImage(version, backend);
  return [
    { image: sandbox, argv: ["sh", join(root, "images", "sandbox", "build.sh"), sandbox], env: { BOBOS_SANDBOX_TARGET: agno ? "agno" : "native" } },
    { image: server, argv: ["sh", join(root, "images", "server", "build.sh"), server], env: { BOBOS_AGNO_PATCHES: agno ? "1" : "0" } },
  ];
}

interface UpOptions {
  port?: string;
  fakeBob?: boolean;
  backend?: string;
  version?: string;
  tag?: string;
  build?: boolean;
  pull?: boolean;
  timeout: string;
  dryRun?: boolean;
}

async function up(cmd: Command, opts: UpOptions, mode: "up" | "upgrade" = "up") {
  const stack = stackOf(cmd);
  const dir = stackDir(stack);
  const envPath = join(dir, ".env");
  if (mode === "upgrade" && !existsSync(join(dir, "compose.yaml")) && !existsSync(envPath)) {
    throw new Error(`There is no local stack "${stack}". Run \`bobos local up${stack === DEFAULT_STACK ? "" : ` --stack ${stack}`}\` first.`);
  }
  const steps = new Steps(Boolean(opts.dryRun));
  const bundle = findBundle();
  const tool = composeOf(dir);
  const existing = readEnvFile(envPath);

  // Settings: a flag wins, then what the stack has, then the defaults. An omitted flag never
  // changes an existing stack: the environment variables are defaults for a new stack only.
  const port = Number(opts.port ?? existing.BOBOS_PORT ?? DEFAULT_PORT);
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error(`Invalid port ${opts.port}.`);
  if (opts.tag && !opts.version) info("Note: --tag is now --version.");
  const version =
    mode === "upgrade"
      ? opts.version || cliVersion()
      : opts.version || opts.tag || existing.BOBOS_VERSION || process.env.BOBOS_IMAGE_TAG || cliVersion();
  if (!/^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$/.test(version)) throw new Error(`Invalid version "${version}".`);
  const backend = opts.backend || existing.BOBOS_SANDBOX_BACKEND || process.env.BOBOS_SANDBOX_BACKEND || "native";
  if (backend !== "native" && backend !== "agno") throw new Error(`Unknown backend "${backend}". Use native or agno.`);
  if (mode === "up" && existing.BOBOS_VERSION && !opts.version && existing.BOBOS_VERSION !== cliVersion()) {
    printWarning(`Stack "${stack}" runs version ${existing.BOBOS_VERSION}; this CLI is ${cliVersion()}. \`bobos local upgrade\` moves it.`);
  }

  // Existing data needs the secrets it was made with; an old stack's are in its migrated .env.
  const takeover = findLegacy(tool.bin, stack);
  const hadSecrets = Boolean(existing.POSTGRES_PASSWORD && existing.BOBOS_VAULT_KEY);
  const pgdata = stackNames(stack).pgVolume;
  if (!hadSecrets && run(tool.bin, commands.volumeExists(pgdata)).code === 0) {
    throw new Error(
      `Found the data of a Bob OS stack "${stack}" (${pgdata}), but not its database password and vault key. ` +
        `They were in the old ~/.bobos/config${stack === DEFAULT_STACK ? "" : `.${stack}`}.json. Restore that file and run this again.`,
    );
  }
  step(`Stack: ${stack}. Engine: ${tool.engine} (${tool.provider}). Port: ${port}. Version: ${version}.`);

  // 1. The .env: the secrets are made once and then kept.
  const values: Record<string, string> = { ...existing };
  const generated: string[] = [];
  const set = (k: string, v: string | undefined) => {
    if (v === undefined) delete values[k];
    else values[k] = v;
  };
  set("COMPOSE_PROJECT_NAME", stack);
  set("BOBOS_VERSION", version);
  for (const [k, make] of [["BOBOS_API_TOKEN", newToken], ["BOBOS_VAULT_KEY", newFernetKey], ["POSTGRES_PASSWORD", newPassword]] as const) {
    if (!values[k]) {
      values[k] = make();
      generated.push(k);
    }
  }
  set("BOBOS_ENGINE_SOCKET", engineSocket(tool.engine));
  // This machine's addresses that the sandbox firewall does not drop by itself (a VPN or public
  // address): refreshed on every `local up`, and the operator's own entries are kept.
  const block = egressBlock(values.BOBOS_EGRESS_BLOCK, hostAddresses());
  set("BOBOS_EGRESS_BLOCK", block || undefined);
  if (engineRootless(tool.engine) === false) printWarning(ROOTFUL_WARNING);
  values.BOBOS_BIND ??= "127.0.0.1";
  set("BOBOS_PORT", String(port));
  set("BOBOS_SANDBOX_BACKEND", backend);
  // --fake-bob switches fake Bob on, --no-fake-bob off; without either the stack keeps its setting.
  if (opts.fakeBob !== undefined) set("BOBOS_FAKE_BOB", opts.fakeBob ? "1" : undefined);

  // 2. Images built from source, or pulled for the version.
  if (opts.build) {
    const root = findSourceRoot();
    const built = buildPlan(root, version, backend);
    // Podman names a local build `localhost/<name>`; the server must use that name.
    const ref = (image: string) => run(tool.bin, commands.imageRef(image)).stdout.trim() || image;
    set("BOBOS_SANDBOX_IMAGE", built[0]!.image);
    set("BOBOS_SERVER_IMAGE", built[1]!.image);
    for (const b of built) {
      await steps.visible(b.argv, `Building ${b.image}`, { cwd: root, env: { ...process.env, ...b.env, BOBOS_ENGINE: tool.engine } });
    }
    if (!steps.dry) {
      set("BOBOS_SANDBOX_IMAGE", ref(built[0]!.image));
      set("BOBOS_SERVER_IMAGE", ref(built[1]!.image));
    }
  } else {
    // A stack keeps the images it has, also a local build. `local upgrade`, `--pull` or an
    // explicit `--version` move a local build back to the published images; a mirror stays.
    const toRegistry = mode === "upgrade" || Boolean(opts.pull || opts.version || opts.tag);
    for (const [k, v] of Object.entries(PUBLISHED_IMAGES)) {
      if (!values[k] || (toRegistry && isLocalImage(values[k]))) set(k, v);
    }
    if (backend === "agno" && values.BOBOS_SANDBOX_IMAGE === PUBLISHED_IMAGES.BOBOS_SANDBOX_IMAGE) {
      throw new Error("The agno backend has no published sandbox image. Use `--backend agno --build` from a source checkout.");
    }
  }

  // A failed attempt must not break a working stack: the .env goes back to what it was.
  const previousEnv = existsSync(envPath) ? readFileSync(envPath, "utf8") : undefined;
  const url = `http://127.0.0.1:${port}`;
  const serverName = localServerName(stack);
  const config = loadConfig();
  const makeCurrent = !config.current || config.current === serverName;
  let health: Health | undefined;
  try {
    // 3. The stack folder: the bundle of this CLI and the .env.
    for (const f of bundleFiles(bundle)) steps.copy(join(bundle, f), join(dir, f));
    steps.write(envPath, formatEnv(values), { display: redactEnv(values, generated), mode: 0o600 });
    steps.write(join(dir, STACK_FILE), JSON.stringify({ engine: tool.engine }, null, 2) + "\n");

    // 4. Images: `local upgrade` and `--pull` pull them all. Otherwise only an image that is
    //    not on this machine is pulled; a local build that is missing must be built again.
    //    They come first, so a failed pull leaves a running stack as it is.
    const files = composeFiles(steps.dry ? bundle : dir);
    const compose = (sub: string[]) => [tool.bin, ...composeArgs(stack, files, sub)];
    if (!opts.build && (mode === "upgrade" || opts.pull)) {
      if (!steps.dry) step(`Pulling the images of version ${version}`);
      await steps.visible(compose(["pull"]), "Pulling the images", { cwd: dir });
    } else {
      const builtNow = opts.build ? [values.BOBOS_SERVER_IMAGE, values.BOBOS_SANDBOX_IMAGE] : [];
      for (const ref of composeImages(bundle, composeFiles(bundle), values)) {
        if (builtNow.includes(ref) || run(tool.bin, ["image", "inspect", ref]).code === 0) continue;
        if (isLocalImage(ref)) {
          throw new Error(
            `The image ${ref} of this stack is not on this machine. Build it again with \`bobos local up --build\`, or use the published images with \`--pull\`.`,
          );
        }
        if (!steps.dry) step(`Pulling ${ref}`);
        await steps.visible([tool.bin, "pull", ref], `Pulling ${ref}`);
      }
    }

    // 5. Take the old stack over, now that the images are here: its containers and network go,
    //    because compose uses the same names. Its volumes stay, and compose uses them.
    if (takeover) {
      for (const c of takeover.containers) {
        if (!steps.dry) step(`Stopping the old container ${c}`);
        steps.run([tool.bin, ...commands.stop(c)], `Stopping ${c}`, { okToFail: true });
        steps.run([tool.bin, ...commands.remove(c)], `Removing ${c}`);
      }
      if (takeover.network) steps.run([tool.bin, ...commands.networkRemove(takeover.network)], "Removing the old network", { okToFail: true });
      if (takeover.volumes.length > 0 && !steps.dry) step(`Keeping the old volumes ${takeover.volumes.join(", ")}`);
    }
    if (!steps.dry) step("Starting the stack (Postgres, migrate, server)");
    await steps.visible(compose(["up", "-d"]), "Starting the stack", { cwd: dir });

    if (steps.dry) {
      const plan = {
        dry_run: true,
        stack,
        dir,
        engine: tool.engine,
        compose: tool.provider,
        version,
        takeover: takeover ?? null,
        files: steps.files,
        commands: steps.commands,
        server: { name: serverName, url, current: makeCurrent },
      };
      if (wantsJson(cmd)) printJson(plan);
      else printPlan(plan);
      return;
    }

    // 6. Health, then the server entry.
    step(`Waiting for ${url}/v1/health`);
    health = await waitForHealth(url, Number(opts.timeout) * 1000);
    if (!health) {
      const logs = run(tool.bin, composeArgs(stack, files, ["logs", "--tail", "30", "server"]), { cwd: dir });
      throw new Error(
        `The server did not report healthy in ${opts.timeout} seconds. Last log lines of the server:\n${(logs.stdout + logs.stderr).trim()}`,
      );
    }
  } catch (err) {
    if (!steps.dry && previousEnv !== undefined) {
      writeFileSync(envPath, previousEnv, { mode: 0o600 });
      chmodSync(envPath, 0o600);
      info(chalk.dim("· The stack's .env is as it was before this attempt."));
    }
    throw err;
  }
  if (!health) return;
  upsertServer(config, { name: serverName, url, token: values.BOBOS_API_TOKEN });
  if (makeCurrent) config.current = serverName;
  saveConfig(config);

  if (wantsJson(cmd)) {
    printJson({ stack, server: serverName, url, engine: tool.engine, compose: tool.provider, version, dir, takeover: Boolean(takeover), current: makeCurrent, health });
    return;
  }
  const s = config.current === serverName ? "" : ` --server ${serverName}`;
  print(chalk.green(mode === "upgrade" ? `Bob OS "${stack}" runs version ${health.version ?? version} at ${url}.` : `Bob OS is running at ${url} (server "${serverName}").`));
  if (mode === "upgrade") return;
  print("");
  print("Next:");
  print(`  bobos${s} secrets set BOB_API_KEY        store your Bob API key in the vault`);
  print(`  bobos${s} apply ./my-agent               create an agent from its folder`);
  print(`  bobos${s} sessions start <agent> --message "..."`);
}

function printPlan(plan: { stack: string; dir: string; takeover: Takeover | null; files: { path: string; content?: string; from?: string }[]; commands: PlannedCommand[]; server: { name: string; url: string; current: boolean } }) {
  print(chalk.bold(`Plan for local stack "${plan.stack}" (nothing is changed):`));
  if (plan.takeover) {
    print("");
    print(`Takes over the old stack: removes ${[...plan.takeover.containers, ...(plan.takeover.network ? [`network ${plan.takeover.network}`] : [])].join(", ")}; keeps the volumes ${plan.takeover.volumes.join(", ") || "(none)"}.`);
  }
  print("");
  print("Files:");
  for (const f of plan.files) print(`  ${f.path}${f.from ? chalk.dim(` (from ${f.from})`) : ""}`);
  const env = plan.files.find((f) => f.path.endsWith(".env"));
  if (env?.content) {
    print("");
    print(chalk.dim(".env:"));
    print(env.content.trimEnd().split("\n").map((l) => `  ${l}`).join("\n"));
  }
  print("");
  print("Commands:");
  for (const c of plan.commands) print(`  ${c.cwd ? chalk.dim(`(in ${c.cwd}) `) : ""}${c.argv.join(" ")}`);
  print("");
  print(`Server: ${plan.server.name} · ${plan.server.url}${plan.server.current ? " (current)" : ""}`);
}

async function down(cmd: Command, opts: { volumes?: boolean; yes?: boolean }) {
  const stack = stackOf(cmd);
  const dir = stackDir(stack);
  const tool = composeOf(dir);
  const engine = tool.bin;
  const names = stackNames(stack);

  if (opts.volumes && !opts.yes) {
    if (!process.stdin.isTTY) {
      throw new Error("--volumes deletes all agents, sessions and secrets. Add --yes to confirm.");
    }
    const ok = await confirm(`Delete all data of the stack "${stack}"? All its agents, sessions and secrets are lost.`);
    if (!ok) throw new Exit(1);
  }

  const hasCompose = existsSync(join(dir, "compose.yaml"));
  if (hasCompose) {
    const files = composeFiles(dir);
    step(`Stopping the stack "${stack}"`);
    const r = run(engine, composeArgs(stack, files, ["down", ...(opts.volumes ? ["--volumes"] : [])]), { cwd: dir });
    if (r.code !== 0) throw new Error(`Stopping the stack failed: ${(r.stderr.trim() || r.stdout.trim()).slice(-2000)}`);
  }

  // Engine filters differ (regex or substring), so check the prefix here too.
  const ofStack = (args: string[]) =>
    run(engine, args).stdout.split("\n").map((x) => x.trim()).filter((x) => x.startsWith(names.sandboxPrefix));
  // The sandboxes, and the containers of an old stack that was never taken over.
  const legacy = [names.server, names.postgres].filter((c) => containerInfo(engine, c).exists);
  for (const name of [...legacy, ...ofStack(commands.listSandboxes(names))]) {
    step(`Removing ${name}`);
    const r = run(engine, commands.remove(name));
    if (r.code !== 0) throw new Error(`Removing ${name} failed: ${r.stderr.trim()}`);
  }
  for (const net of [...new Set([...ofStack(commands.listSandboxNetworks(names)), names.sandboxNetwork]), names.network]) {
    if (run(engine, commands.networkExists(net)).code === 0 && run(engine, commands.networkRemove(net)).code === 0) {
      step(`Removed network ${net}`);
    }
  }
  if (opts.volumes) {
    // Compose may leave volumes that it did not create (those of a taken-over stack).
    for (const v of [names.pgVolume, names.checkpointVolume, ...ofStack(commands.listSandboxVolumes(names))]) {
      if (run(engine, commands.volumeExists(v)).code === 0) {
        step(`Removing volume ${v}`);
        const r = run(engine, commands.volumeRemove(v));
        if (r.code !== 0) throw new Error(`Removing volume ${v} failed: ${r.stderr.trim()}`);
      }
    }
    for (const image of environmentImages(stack, run(engine, commands.listImages()).stdout.split("\n"))) {
      const r = run(engine, commands.imageRemove(image));
      if (r.code === 0) step(`Removed environment image ${image}`);
      else printWarning(`Could not remove image ${image}: ${r.stderr.trim()}`);
    }
    rmSync(join(dir, LEGACY_MARKER), { force: true });
  }
  reportMutation(
    cmd,
    { stack, stopped: true, volumes_removed: Boolean(opts.volumes) },
    opts.volumes
      ? `Bob OS "${stack}" is stopped and its data is deleted.`
      : `Bob OS "${stack}" is stopped. Its data is kept; \`bobos local up\` starts it again.`,
  );
}

async function status(cmd: Command) {
  const stack = stackOf(cmd);
  const dir = stackDir(stack);
  const env = readEnvFile(join(dir, ".env"));
  const server = findServer(loadConfig(), localServerName(stack));
  const url = server?.url ?? (env.BOBOS_PORT ? `http://127.0.0.1:${env.BOBOS_PORT}` : null);
  let tool: ComposeTool | undefined;
  let engineError: string | undefined;
  try {
    tool = composeOf(dir);
  } catch (err) {
    engineError = (err as Error).message;
  }
  let services: ReturnType<typeof parseComposePs> = [];
  if (tool && existsSync(join(dir, "compose.yaml"))) {
    const files = composeFiles(dir);
    const r = run(tool.bin, composeArgs(stack, files, ["ps", "--all", "--format", "json"]), { cwd: dir });
    if (r.code === 0) services = parseComposePs(r.stdout);
  }
  let health: Health | undefined;
  let healthError: string | undefined;
  if (url) {
    try {
      health = await new ApiClient({ url }).get<Health>("/v1/health");
    } catch (err) {
      healthError = (err as Error).message;
    }
  }
  const result = {
    stack,
    dir: existsSync(dir) ? dir : null,
    server: server?.name ?? null,
    url,
    engine: tool?.engine ?? null,
    compose: tool?.provider ?? null,
    version: env.BOBOS_VERSION ?? null,
    services,
    health: health ?? null,
  };
  outputDetail(cmd, result, {
    labels: ["Stack", "Folder", "Server", "Engine", "Version", ...services.map((s) => s.service), "Health"],
    keys: ["stack", "dir", "server", "engine", "version", ...services.map((s) => `svc:${s.service}`), "health"],
    display: {
      stack,
      dir: result.dir ?? "none (run `bobos local up`)",
      server: server ? `${server.name} · ${server.url}` : url,
      engine: tool ? `${tool.engine} (${tool.provider})` : engineError,
      version: result.version,
      ...Object.fromEntries(services.map((s) => [`svc:${s.service}`, `${s.state}${s.health ? ` (${s.health})` : ""}`])),
      health: health ? `${health.status} (database ${health.database}, engine ${health.engine}, version ${health.version})` : healthError,
    },
  });
  if (!health || health.status !== "ok") throw new Exit(1);
}

async function logs(cmd: Command, service: string | undefined, opts: { follow?: boolean; tail?: string }) {
  const stack = stackOf(cmd);
  const dir = stackDir(stack);
  if (!existsSync(join(dir, "compose.yaml"))) throw new Error(`There is no local stack "${stack}". Run \`bobos local up\` first.`);
  const tool = composeOf(dir);
  const files = composeFiles(dir);
  const sub = ["logs", ...(opts.follow ? ["-f"] : []), ...(opts.tail ? ["--tail", opts.tail] : []), ...(service ? [service] : [])];
  const code = await new Promise<number>((res) => {
    const child = spawn(tool.bin, composeArgs(stack, files, sub), { cwd: dir, stdio: "inherit" });
    child.on("error", () => res(127));
    child.on("close", (c) => res(c ?? 1));
  });
  if (code !== 0 && code !== 130) throw new Exit(code);
}

function addUpOptions(c: Command): Command {
  return c
    .option("--port <port>", `port on 127.0.0.1 for the API (default: the stack's port, else ${DEFAULT_PORT})`)
    .option("--version <version>", "image version (default: the stack's version, else the CLI version)")
    .option("--build", "developer flag: build the images from the source checkout (BOBOS_SOURCE) instead of pulling them")
    .option("--pull", "pull the images again, also those on this machine; a local build goes back to the published images")
    .option("--fake-bob", "developer flag: run sessions with the runtime's fake Bob (no credits); the stack keeps it")
    .option("--no-fake-bob", "switch fake Bob off again")
    .option("--backend <backend>", "developer flag: sandbox backend, native or agno (default: the stack's backend, else native)")
    .addOption(new Option("--tag <version>", "old name of --version").hideHelp())
    .option("--timeout <seconds>", "how long to wait for the server", "180")
    .option("--dry-run", "print the plan (files and commands) and change nothing");
}

export function registerLocal(program: Command): void {
  const local = program.command("local").description("Run Bob OS on this machine with the deployment bundle (podman compose or docker compose)");

  addUpOptions(local.command("up").description("Start a local stack: pull the images, start it, wait for health, add it as a server"))
    .action(act(async (opts, cmd: Command) => up(cmd, opts)));

  local
    .command("down")
    .description("Stop a local stack. Keeps the data: the database, the checkpoints, the session volumes and the environment images")
    .option("--volumes", "also delete the data: the database, the checkpoints, the session volumes and the environment images")
    .option("-y, --yes", "do not ask for confirmation")
    .action(act(async (opts, cmd: Command) => down(cmd, opts)));

  local
    .command("status")
    .description("Show the containers and the health of a local stack")
    .action(act(async (_opts, cmd: Command) => status(cmd)));

  local
    .command("logs [service]")
    .description("Show the logs of a local stack, or of one service (postgres, migrate, server)")
    .option("-f, --follow", "follow the logs")
    .option("--tail <lines>", "only the last lines")
    .action(act(async (service: string | undefined, opts, cmd: Command) => logs(cmd, service, opts)));

  local
    .command("upgrade")
    .description("Pull a newer version, run the database migration and restart the server. Data is kept")
    .option("--version <version>", "the version to move to (default: the CLI version)")
    .option("--timeout <seconds>", "how long to wait for the server", "180")
    .option("--dry-run", "print the plan (files and commands) and change nothing")
    .action(act(async (opts, cmd: Command) => up(cmd, opts, "upgrade")));

  local
    .command("path")
    .description("Print the folder of a local stack (its compose files and .env)")
    .action(
      act(async (_opts, cmd: Command) => {
        const stack = stackOf(cmd);
        const dir = stackDir(stack);
        if (wantsJson(cmd)) printJson({ stack, dir });
        else print(dir);
      }),
    );

  // Aliases from before 0.2.
  addUpOptions(program.command("up").description("Alias of `bobos local up`")).action(act(async (opts, cmd: Command) => up(cmd, opts)));
  program
    .command("down")
    .description("Alias of `bobos local down`")
    .option("--volumes", "also delete the data")
    .option("-y, --yes", "do not ask for confirmation")
    .action(act(async (opts, cmd: Command) => down(cmd, opts)));
}
