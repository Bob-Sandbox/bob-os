import { spawn, spawnSync } from "node:child_process";

export type EngineName = "podman" | "docker";

export interface RunResult {
  code: number;
  stdout: string;
  stderr: string;
}

/** Run an engine command and capture its output. Never uses a shell. */
export function run(
  bin: string,
  args: string[],
  opts: { env?: NodeJS.ProcessEnv; cwd?: string } = {},
): RunResult {
  const r = spawnSync(bin, args, {
    encoding: "utf8",
    env: opts.env ?? process.env,
    cwd: opts.cwd,
    maxBuffer: 64 * 1024 * 1024,
  });
  if (r.error) {
    return { code: 127, stdout: "", stderr: r.error.message };
  }
  return { code: r.status ?? 1, stdout: r.stdout ?? "", stderr: r.stderr ?? "" };
}

/** Run a command with its output shown on stderr (for long builds). */
export function runVisible(
  bin: string,
  args: string[],
  opts: { env?: NodeJS.ProcessEnv; cwd?: string } = {},
): Promise<number> {
  return new Promise((resolvePromise) => {
    const child = spawn(bin, args, {
      env: opts.env ?? process.env,
      cwd: opts.cwd,
      stdio: ["ignore", process.stderr, process.stderr],
    });
    child.on("error", () => resolvePromise(127));
    child.on("close", (code) => resolvePromise(code ?? 1));
  });
}

/**
 * Pick the container engine. `BOBOS_ENGINE` or a stored choice wins. Otherwise
 * Podman first, then Docker. A `docker` that is a shim for Podman counts as Podman.
 */
export function detectEngine(preferred?: string): EngineName {
  const choice = (process.env.BOBOS_ENGINE || preferred || "").toLowerCase();
  if (choice) {
    if (choice !== "podman" && choice !== "docker") {
      throw new Error(`Unknown engine "${choice}". Use podman or docker.`);
    }
    if (run(choice, ["version", "--format", "json"]).code !== 0) {
      throw new Error(`The ${choice} engine does not answer. Is it installed and running?`);
    }
    return choice;
  }
  if (run("podman", ["version", "--format", "json"]).code === 0) return "podman";
  const d = run("docker", ["version", "--format", "json"]);
  if (d.code === 0) return /podman/i.test(d.stdout) ? "podman" : "docker";
  throw new Error(
    "No container engine answers. Install Podman or Docker and start it (for Podman on macOS: `podman machine start`).",
  );
}

/**
 * The engine socket path as the server container must mount it. For Podman
 * this is the path inside the Podman machine, not on the macOS host.
 */
export function engineSocket(engine: EngineName): string {
  if (process.env.BOBOS_ENGINE_SOCKET) return process.env.BOBOS_ENGINE_SOCKET;
  if (engine === "podman") {
    const r = run("podman", ["info", "--format", "{{.Host.RemoteSocket.Path}}"]);
    const path = r.stdout.trim().replace(/^unix:\/\//, "");
    if (r.code === 0 && path) return path;
    return "/run/podman/podman.sock";
  }
  return "/var/run/docker.sock";
}

/** Names of every resource of one stack. The default project gives the CONTRACTS names. */
export interface StackNames {
  network: string;
  pgVolume: string;
  checkpointVolume: string;
  postgres: string;
  server: string;
  sandboxPrefix: string;
  /** Created by the runtime on first use. */
  sandboxNetwork: string;
}

export function stackNames(project: string): StackNames {
  return {
    network: project,
    pgVolume: `${project}-pgdata`,
    checkpointVolume: `${project}-checkpoints`,
    postgres: `${project}-postgres`,
    server: `${project}-server`,
    sandboxPrefix: `${project}-sbx-`,
    sandboxNetwork: `${project}-sbx-net`,
  };
}

/**
 * The environment images that the server of `project` built: `<project>-env-<name>:<hash>`.
 * Podman lists them as `localhost/<repo>:<tag>`.
 */
export function environmentImages(project: string, listed: string[]): string[] {
  const prefix = `${project}-env-`;
  return listed
    .map((l) => l.trim())
    .filter((l) => {
      const repo = l.replace(/^localhost\//, "").split(":")[0];
      return repo.startsWith(prefix) && !l.endsWith(":<none>");
    });
}

export const SERVER_PORT_IN_CONTAINER = 7700;
export const CHECKPOINT_DIR = "/var/lib/bobos/checkpoints";
export const POSTGRES_IMAGE = "docker.io/library/postgres:17";

export function nativeImage(version: string): string {
  return `bobos-sandbox-native:${version}`;
}
/** The agno backend needs a server built with the Agno patches, tagged `<version>-agno`. */
export function serverImage(version: string, backend: "native" | "agno" = "native"): string {
  return backend === "agno" ? `bobos-server:${version}-agno` : `bobos-server:${version}`;
}
export function sandboxImage(version: string): string {
  return `bobos-sandbox:${version}`;
}

export interface ServerSpec {
  project: string;
  port: number;
  version: string;
  socket: string;
  dbPassword: string;
  fakeBob?: boolean;
  /** The engine CLI that the server uses inside its container. */
  serverEngine: "podman-remote" | "docker";
  backend: "native" | "agno";
  /**
   * The sandbox image as the engine names it. Podman stores local builds as
   * `localhost/<name>`, and the server must use that name.
   */
  sandboxRef?: string;
}

/**
 * Environment variables for the server container that hold secrets. They are
 * passed as `-e NAME` and set in the engine client's environment, so that the
 * values never appear on a command line.
 */
export const SERVER_SECRET_VARS = ["BOBOS_API_TOKEN", "BOBOS_VAULT_KEY", "BOBOS_DATABASE_URL"];

export function databaseUrl(project: string, password: string): string {
  return `postgresql://bobos:${password}@${stackNames(project).postgres}:5432/bobos`;
}

/** Argument lists for each engine step of CONTRACTS section 1. */
export const commands = {
  networkExists: (n: StackNames) => ["network", "inspect", n.network],
  networkCreate: (n: StackNames, project: string) => [
    "network", "create", "--label", `bobos.project=${project}`, n.network,
  ],
  volumeExists: (name: string) => ["volume", "inspect", name],
  volumeCreate: (name: string, project: string) => [
    "volume", "create", "--label", `bobos.project=${project}`, name,
  ],
  imageExists: (image: string) => ["image", "inspect", image],
  listImages: () => ["image", "ls", "--format", "{{.Repository}}:{{.Tag}}"],
  imageRemove: (image: string) => ["rmi", image],
  imageRef: (image: string) => ["image", "inspect", "--format", "{{index .RepoTags 0}}", image],
  containerInspect: (name: string) => ["container", "inspect", name],
  start: (name: string) => ["start", name],
  stop: (name: string) => ["stop", "-t", "10", name],
  remove: (name: string) => ["rm", "-f", name],
  volumeRemove: (name: string) => ["volume", "rm", name],
  networkRemove: (name: string) => ["network", "rm", "-f", name],
  /** Sandboxes of this stack, created by the server: `<project>-sbx-<hex>`. */
  listSandboxes: (n: StackNames) => [
    "ps", "-a", "--filter", `name=^${n.sandboxPrefix}`, "--format", "{{.Names}}",
  ],
  /** Sandbox networks: agno's `<project>-sbx-net` and native per-turn `<project>-sbx-*-net`. */
  listSandboxNetworks: (n: StackNames) => [
    "network", "ls", "--filter", `name=^${n.sandboxPrefix}`, "--format", "{{.Name}}",
  ],
  /** Their volumes: agno `-workspace`/`-runtime`, native `-work`/`-home`. */
  listSandboxVolumes: (n: StackNames) => [
    "volume", "ls", "--filter", `name=^${n.sandboxPrefix}`, "--format", "{{.Name}}",
  ],
  postgresRun: (project: string) => {
    const n = stackNames(project);
    return [
      "run", "-d",
      "--name", n.postgres,
      "--network", n.network,
      "--label", `bobos.project=${project}`,
      "--restart", "unless-stopped",
      "-v", `${n.pgVolume}:/var/lib/postgresql/data`,
      "-e", "POSTGRES_USER=bobos",
      "-e", "POSTGRES_DB=bobos",
      "-e", "POSTGRES_PASSWORD",
      POSTGRES_IMAGE,
    ];
  },
  postgresReady: (project: string) => [
    "exec", stackNames(project).postgres, "pg_isready", "-U", "bobos", "-d", "bobos",
  ],
  serverRun: (s: ServerSpec) => {
    const n = stackNames(s.project);
    const args = [
      "run", "-d",
      "--name", n.server,
      "--network", n.network,
      "--label", `bobos.project=${s.project}`,
      "--restart", "unless-stopped",
      "-p", `127.0.0.1:${s.port}:${SERVER_PORT_IN_CONTAINER}`,
      "-v", `${s.socket}:/var/run/docker.sock`,
      "-v", `${n.checkpointVolume}:${CHECKPOINT_DIR}`,
      "--security-opt", "label=disable",
      "-e", "DOCKER_HOST=unix:///var/run/docker.sock",
      "-e", "CONTAINER_HOST=unix:///var/run/docker.sock",
      "-e", `BOBOS_ENGINE=${s.serverEngine}`,
      "-e", `BOBOS_SANDBOX_BACKEND=${s.backend}`,
      "-e", `BOBOS_SANDBOX_IMAGE=${s.sandboxRef ?? (s.backend === "native" ? nativeImage(s.version) : sandboxImage(s.version))}`,
      "-e", `BOBOS_CHECKPOINT_DIR=${CHECKPOINT_DIR}`,
      "-e", `BOBOS_PROJECT=${s.project}`,
    ];
    for (const v of SERVER_SECRET_VARS) args.push("-e", v);
    if (s.fakeBob) args.push("-e", "BOBOS_FAKE_BOB=1");
    args.push(serverImage(s.version, s.backend));
    return args;
  },
};
