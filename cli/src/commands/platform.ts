import { createHash } from "node:crypto";
import { existsSync } from "node:fs";
import { join } from "node:path";
import chalk from "chalk";
import type { Command } from "commander";
import { ApiClient } from "../lib/api.js";
import {
  DEFAULT_PORT,
  DEFAULT_PROJECT,
  configPath,
  ensureConfig,
  loadConfig,
  saveConfig,
} from "../lib/config.js";
import { act, Exit, projectOf } from "../lib/context.js";
import {
  commands,
  databaseUrl,
  detectEngine,
  engineSocket,
  environmentImages,
  run,
  runVisible,
  nativeImage,
  sandboxImage,
  serverImage,
  stackNames,
  type EngineName,
  type ServerSpec,
} from "../lib/engine.js";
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

function step(msg: string): void {
  info(chalk.dim("· ") + msg);
}

function must(engine: string, args: string[], what: string, env?: NodeJS.ProcessEnv): string {
  const r = run(engine, args, { env });
  if (r.code !== 0) {
    throw new Error(`${what} failed: ${r.stderr.trim() || r.stdout.trim() || `exit ${r.code}`}`);
  }
  return r.stdout;
}

function exists(engine: string, args: string[]): boolean {
  return run(engine, args).code === 0;
}

function containerState(engine: string, name: string): { exists: boolean; running: boolean; labels: Record<string, string> } {
  const r = run(engine, commands.containerInspect(name));
  if (r.code !== 0) return { exists: false, running: false, labels: {} };
  try {
    const data = JSON.parse(r.stdout)[0];
    return {
      exists: true,
      running: data?.State?.Running === true,
      labels: data?.Config?.Labels ?? {},
    };
  } catch {
    return { exists: true, running: false, labels: {} };
  }
}

/** The images of a backend, in build order. Each later one builds on or uses the ones before it. */
export function imagePlan(
  version: string,
  backend: "native" | "agno" = "native",
): { kind: ImageKind; image: string; args: string[]; env?: Record<string, string> }[] {
  // images/sandbox/build.sh and images/server/build.sh take a full tag;
  // images/sandbox-native/build.sh takes the version and builds on bobos-sandbox:<version>.
  const base = { kind: "sandbox" as const, image: sandboxImage(version), args: [sandboxImage(version)] };
  if (backend === "agno") {
    const server = serverImage(version, "agno");
    return [base, { kind: "server", image: server, args: [server], env: { BOBOS_AGNO_PATCHES: "1" } }];
  }
  return [
    base,
    { kind: "sandbox-native", image: nativeImage(version), args: [version] },
    { kind: "server", image: serverImage(version), args: [serverImage(version)], env: { BOBOS_AGNO_PATCHES: "0" } },
  ];
}

type ImageKind = "sandbox" | "sandbox-native" | "server";

async function buildImage(
  engine: EngineName,
  root: string,
  kind: ImageKind,
  image: string,
  args: string[],
  extraEnv: Record<string, string> = {},
): Promise<number> {
  const script = join(root, "images", kind, "build.sh");
  if (!existsSync(script)) {
    throw new Error(`Cannot build the ${kind} image: ${script} does not exist.`);
  }
  step(`Building image ${image} with ${script}`);
  const start = Date.now();
  const code = await runVisible("sh", [script, ...args], {
    cwd: root,
    env: { ...process.env, ...extraEnv, BOBOS_ENGINE: engine },
  });
  if (code !== 0) throw new Error(`Building the ${kind} image failed (exit ${code}).`);
  const secs = (Date.now() - start) / 1000;
  step(`Built ${image} in ${secs.toFixed(0)}s`);
  return secs;
}

export async function waitForHealth(
  url: string,
  timeoutMs: number,
): Promise<Health | undefined> {
  const client = new ApiClient({ url });
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    try {
      const h = await client.get<Health>("/v1/health");
      if (h?.status === "ok") return h;
    } catch {
      // not up yet
    }
    await new Promise((r) => setTimeout(r, 1000));
  }
  return undefined;
}

function specHash(spec: ServerSpec): string {
  return createHash("sha256").update(JSON.stringify(spec)).digest("hex").slice(0, 16);
}

async function up(
  cmd: Command,
  opts: { port: string; build?: boolean; rebuild?: boolean; fakeBob?: boolean; timeout: string; tag?: string; backend: string },
) {
  const project = projectOf(cmd);
  const port = Number(opts.port);
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error(`Invalid port ${opts.port}.`);
  const { config, created } = ensureConfig(project, port);
  const engine = detectEngine(config.engine);
  const version = opts.tag || process.env.BOBOS_IMAGE_TAG || cliVersion();
  if (!/^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$/.test(version)) throw new Error(`Invalid image tag "${version}".`);
  const backend = opts.backend || process.env.BOBOS_SANDBOX_BACKEND || "native";
  if (backend !== "native" && backend !== "agno") throw new Error(`Unknown backend "${backend}". Use native or agno.`);
  const names = stackNames(project);
  step(`Engine: ${engine}. Project: ${project}. Port: ${port}.`);

  // 1. Images: sandbox, then sandbox-native on top of it, then the server.
  for (const { kind, image, args, env } of imagePlan(version, backend)) {
    const present = exists(engine, commands.imageExists(image));
    if (opts.rebuild || (!present && opts.build !== false)) {
      await buildImage(engine, findSourceRoot(), kind, image, args, env);
    } else if (!present) {
      throw new Error(`Image ${image} does not exist. Run \`bobos up\` without --no-build to build it.`);
    } else {
      step(`Image ${image} exists`);
    }
  }

  // 2. Network and volumes.
  if (!exists(engine, commands.networkExists(names))) {
    step(`Creating network ${names.network}`);
    must(engine, commands.networkCreate(names, project), "Creating the network");
  }
  for (const v of [names.pgVolume, names.checkpointVolume]) {
    if (!exists(engine, commands.volumeExists(v))) {
      step(`Creating volume ${v}`);
      must(engine, commands.volumeCreate(v, project), `Creating volume ${v}`);
    }
  }

  // The token and the key are kept before anything uses them.
  config.engine = engine;
  config.version = version;
  config.fake_bob = opts.fakeBob ? true : undefined;
  const path = saveConfig(config);
  if (created) step(`Created API token and vault key in ${path}`);

  const secretEnv = {
    ...process.env,
    POSTGRES_PASSWORD: config.db_password,
    BOBOS_API_TOKEN: config.api_token,
    BOBOS_VAULT_KEY: config.vault_key,
    BOBOS_DATABASE_URL: databaseUrl(project, config.db_password),
  };

  // 3. Postgres.
  const pg = containerState(engine, names.postgres);
  if (!pg.exists) {
    step(`Starting ${names.postgres}`);
    must(engine, commands.postgresRun(project), "Starting Postgres", secretEnv);
  } else if (!pg.running) {
    step(`Starting ${names.postgres}`);
    must(engine, commands.start(names.postgres), "Starting Postgres");
  }
  const pgEnd = Date.now() + 60_000;
  while (run(engine, commands.postgresReady(project)).code !== 0) {
    if (Date.now() > pgEnd) throw new Error(`Postgres in ${names.postgres} did not get ready in 60 seconds.`);
    await new Promise((r) => setTimeout(r, 1000));
  }

  // 4. Server. Recreated only when its settings change; it holds no state.
  const spec: ServerSpec = {
    project,
    port,
    version,
    socket: engineSocket(engine),
    dbPassword: config.db_password,
    fakeBob: opts.fakeBob,
    serverEngine: engine === "podman" ? "podman-remote" : "docker",
    backend,
    // The engine's own name for the image (`localhost/...` on Podman).
    sandboxRef:
      run(engine, commands.imageRef(backend === "native" ? nativeImage(version) : sandboxImage(version))).stdout.trim() ||
      undefined,
  };
  // A rebuilt image keeps its tag; its id makes the server be replaced too.
  const imageId = run(engine, ["image", "inspect", "--format", "{{.Id}}", serverImage(version, backend)]).stdout.trim();
  const hash = specHash({ ...spec, imageId } as ServerSpec);
  const srv = containerState(engine, names.server);
  if (srv.exists && srv.labels["bobos.spec"] !== hash) {
    step(`Replacing ${names.server} (its settings or its image changed)`);
    must(engine, commands.remove(names.server), "Removing the old server");
  }
  const srvNow = containerState(engine, names.server);
  if (!srvNow.exists) {
    step(`Starting ${names.server} on 127.0.0.1:${port} (${backend} sandboxes${opts.fakeBob ? ", fake Bob" : ""})`);
    const args = commands.serverRun(spec);
    args.splice(args.length - 1, 0, "--label", `bobos.spec=${hash}`);
    must(engine, args, "Starting the server", secretEnv);
  } else if (!srvNow.running) {
    step(`Starting ${names.server}`);
    must(engine, commands.start(names.server), "Starting the server");
  }

  // 5. Health.
  step(`Waiting for ${config.api_url}/v1/health`);
  const health = await waitForHealth(config.api_url, Number(opts.timeout) * 1000);
  if (!health) {
    const logs = run(engine, ["logs", "--tail", "30", names.server]);
    throw new Error(
      `The server did not report healthy in ${opts.timeout} seconds. Last log lines of ${names.server}:\n${(logs.stdout + logs.stderr).trim()}`,
    );
  }

  if (wantsJson(cmd)) {
    printJson({ project, api_url: config.api_url, engine, version, health, config: path });
    return;
  }
  const p = project === DEFAULT_PROJECT ? "" : ` --project ${project}`;
  print(chalk.green(`Bob OS is running at ${config.api_url}.`));
  print("");
  print("Next:");
  print(`  bobos${p} secrets set BOB_API_KEY        store your Bob API key in the vault`);
  print(`  bobos${p} apply ./my-agent               create an agent from its folder`);
  print(`  bobos${p} sessions start <agent> --message "..."`);
}

async function down(cmd: Command, opts: { volumes?: boolean; yes?: boolean }) {
  const project = projectOf(cmd);
  const config = loadConfig(project);
  const engine = detectEngine(config?.engine);
  const names = stackNames(project);

  if (opts.volumes && !opts.yes) {
    if (!process.stdin.isTTY) {
      throw new Error("--volumes deletes all agents, sessions and secrets. Add --yes to confirm.");
    }
    const ok = await confirm(
      `Delete volumes ${names.pgVolume} and ${names.checkpointVolume}? All agents, sessions and secrets of "${project}" are lost.`,
    );
    if (!ok) throw new Exit(1);
  }

  // Engine filters differ (regex or substring), so check the prefix here too.
  const ofStack = (args: string[]) =>
    run(engine, args).stdout.split("\n").map((x) => x.trim()).filter((x) => x.startsWith(names.sandboxPrefix));
  const sandboxes = ofStack(commands.listSandboxes(names));
  for (const name of [names.server, ...sandboxes, names.postgres]) {
    if (containerState(engine, name).exists) {
      step(`Removing ${name}`);
      must(engine, commands.remove(name), `Removing ${name}`);
    }
  }
  for (const net of [...new Set([...ofStack(commands.listSandboxNetworks(names)), names.sandboxNetwork]), names.network]) {
    if (exists(engine, ["network", "inspect", net])) {
      const r = run(engine, commands.networkRemove(net));
      if (r.code === 0) step(`Removed network ${net}`);
    }
  }
  if (opts.volumes) {
    const sandboxVolumes = ofStack(commands.listSandboxVolumes(names));
    for (const v of [names.pgVolume, names.checkpointVolume, ...sandboxVolumes]) {
      if (exists(engine, commands.volumeExists(v))) {
        step(`Removing volume ${v}`);
        must(engine, commands.volumeRemove(v), `Removing volume ${v}`);
      }
    }
    for (const image of environmentImages(project, run(engine, commands.listImages()).stdout.split("\n"))) {
      const r = run(engine, commands.imageRemove(image));
      if (r.code === 0) step(`Removed environment image ${image}`);
      else printWarning(`Could not remove image ${image}: ${r.stderr.trim()}`);
    }
  }
  reportMutation(
    cmd,
    { project, stopped: true, volumes_removed: Boolean(opts.volumes) },
    opts.volumes
      ? `Bob OS "${project}" is stopped and its data is deleted.`
      : `Bob OS "${project}" is stopped. Its data is kept; \`bobos up\` starts it again.`,
  );
}

async function status(cmd: Command) {
  const project = projectOf(cmd);
  const config = loadConfig(project);
  const names = stackNames(project);
  let engine: EngineName | undefined;
  let engineError: string | undefined;
  try {
    engine = detectEngine(config?.engine);
  } catch (err) {
    engineError = (err as Error).message;
  }
  const containers: Record<string, string> = {};
  if (engine) {
    for (const name of [names.postgres, names.server]) {
      const s = containerState(engine, name);
      containers[name] = !s.exists ? "absent" : s.running ? "running" : "stopped";
    }
  }
  let health: Health | undefined;
  let healthError: string | undefined;
  if (config) {
    try {
      health = await new ApiClient({ url: config.api_url }).get<Health>("/v1/health");
    } catch (err) {
      healthError = (err as Error).message;
    }
  }
  const result = {
    project,
    config: config ? configPath(project) : null,
    api_url: config?.api_url ?? null,
    engine: engine ?? null,
    containers,
    health: health ?? null,
  };
  const containerNames = Object.keys(containers);
  outputDetail(cmd, result, {
    labels: ["Project", "Config", "API", "Engine", ...containerNames, "Health", "Version", "Sandbox image"],
    keys: ["project", "config", "api", "engine", ...containerNames.map((n) => `container:${n}`), "health", "version", "sandbox_image"],
    display: {
      project,
      config: result.config ?? "none (run `bobos up`)",
      api: result.api_url,
      engine: engine ?? engineError,
      ...Object.fromEntries(Object.entries(containers).map(([k, v]) => [`container:${k}`, v])),
      health: health ? `${health.status} (database ${health.database}, engine ${health.engine})` : healthError,
      version: health?.version,
      sandbox_image: health?.sandbox_image,
    },
  });
  if (!health || health.status !== "ok") throw new Exit(1);
}

export function registerPlatform(program: Command): void {
  program
    .command("up")
    .description("Start Bob OS on this machine")
    .option("--port <port>", "port on 127.0.0.1 for the API", String(DEFAULT_PORT))
    .option("--no-build", "do not build missing images")
    .option("--rebuild", "build the images even if they exist")
    .option("--fake-bob", "developer flag: run sessions with the runtime's fake Bob (no credits)")
    .option("--backend <backend>", "developer flag: sandbox backend, native or agno (default: BOBOS_SANDBOX_BACKEND, else native)")
    .option("--tag <version>", "developer flag: image version tag (default: BOBOS_IMAGE_TAG, or the CLI version)")
    .option("--timeout <seconds>", "how long to wait for the server", "120")
    .action(act(async (opts, cmd: Command) => up(cmd, opts)));

  program
    .command("down")
    .description(
      "Stop Bob OS on this machine. Removes the server, Postgres, the sandboxes and the networks of the project. Keeps the data: the database, the checkpoints, the session volumes and the environment images",
    )
    .option("--volumes", "also delete the data: the database and checkpoint volumes, the session volumes and the environment images")
    .option("-y, --yes", "do not ask for confirmation")
    .action(act(async (opts, cmd: Command) => down(cmd, opts)));

  program
    .command("status")
    .description("Check Bob OS on this machine")
    .action(act(async (_opts, cmd: Command) => status(cmd)));
}

