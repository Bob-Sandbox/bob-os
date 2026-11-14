import { spawn, spawnSync } from "node:child_process";
import { networkInterfaces } from "node:os";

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
 * Run a command with its output shown on stderr, and keep the end of that output, so that a
 * failure can be explained.
 */
export function runTee(
  bin: string,
  args: string[],
  opts: { env?: NodeJS.ProcessEnv; cwd?: string } = {},
): Promise<{ code: number; output: string }> {
  return new Promise((resolvePromise) => {
    let output = "";
    const keep = (d: Buffer) => {
      process.stderr.write(d);
      output = (output + d.toString("utf8")).slice(-16_000);
    };
    const child = spawn(bin, args, { env: opts.env ?? process.env, cwd: opts.cwd, stdio: ["ignore", "pipe", "pipe"] });
    child.stdout.on("data", keep);
    child.stderr.on("data", keep);
    child.on("error", (err) => resolvePromise({ code: 127, output: err.message }));
    child.on("close", (code) => resolvePromise({ code: code ?? 1, output }));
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

/** Whether the engine runs rootless; undefined when it cannot be told. */
export function engineRootless(engine: EngineName): boolean | undefined {
  if (engine === "podman") {
    const r = run("podman", ["info", "--format", "{{.Host.Security.Rootless}}"]);
    const v = r.stdout.trim();
    return r.code === 0 && (v === "true" || v === "false") ? v === "true" : undefined;
  }
  const r = run("docker", ["info", "--format", "{{json .SecurityOptions}}"]);
  return r.code === 0 ? r.stdout.includes("rootless") : undefined;
}

export const ROOTFUL_WARNING =
  "The container engine runs as root (rootful). The Bob OS server holds the engine socket, so a process " +
  "that takes over the server container controls the engine, and every container on this machine, as root. " +
  "Use rootless Podman where that matters (see docs/operate/deploy.md).";

/**
 * IPv4 ranges that every sandbox firewall drops already (bobos_sandbox.egress BLOCKED_V4): an
 * address in them needs no entry in BOBOS_EGRESS_BLOCK.
 */
const BLOCKED_V4 = [
  "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12",
  "192.0.0.0/24", "192.0.2.0/24", "192.168.0.0/16", "198.18.0.0/15", "198.51.100.0/24",
  "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4",
];

function ipv4Number(address: string): number | undefined {
  const parts = address.split(".");
  if (parts.length !== 4 || !parts.every((p) => /^[0-9]{1,3}$/.test(p) && Number(p) < 256)) return undefined;
  return parts.reduce((n, p) => n * 256 + Number(p), 0);
}

function inCidr(address: string, cidr: string): boolean {
  const [base, bits] = cidr.split("/");
  const a = ipv4Number(address);
  const b = ipv4Number(base!);
  if (a === undefined || b === undefined) return false;
  const size = 2 ** (32 - Number(bits));
  return Math.floor(a / size) === Math.floor(b / size);
}

/**
 * The value of BOBOS_EGRESS_BLOCK: the operator's entries, plus this machine's IPv4 addresses
 * that are not loopback and not in a range that the firewall drops anyway (a VPN or public
 * address, which a sandbox could otherwise reach in open mode).
 */
export function egressBlock(current: string | undefined, addresses: string[]): string {
  const entries = (current ?? "").split(",").map((e) => e.trim()).filter(Boolean);
  for (const a of addresses) {
    if (ipv4Number(a) === undefined || BLOCKED_V4.some((c) => inCidr(a, c))) continue;
    if (!entries.includes(a) && !entries.includes(`${a}/32`)) entries.push(a);
  }
  return entries.join(",");
}

/** The IPv4 addresses of this machine's network interfaces, loopback excluded. */
export function hostAddresses(): string[] {
  return Object.values(networkInterfaces())
    .flat()
    .filter((i) => i && i.family === "IPv4" && !i.internal)
    .map((i) => i!.address);
}

/** Names of the resources of one stack that the CLI handles itself (not through compose). */
export interface StackNames {
  /** The network of a pre-0.2 stack. */
  network: string;
  /** Volumes of a pre-0.2 stack; a taken-over stack keeps using them. */
  pgVolume: string;
  checkpointVolume: string;
  /** Containers of a pre-0.2 stack. */
  postgres: string;
  server: string;
  /** Sandboxes, their networks and their volumes, created by the server. */
  sandboxPrefix: string;
  /** Created by the runtime on first use. */
  sandboxNetwork: string;
}

export function stackNames(stack: string): StackNames {
  return {
    network: stack,
    pgVolume: `${stack}-pgdata`,
    checkpointVolume: `${stack}-checkpoints`,
    postgres: `${stack}-postgres`,
    server: `${stack}-server`,
    sandboxPrefix: `${stack}-sbx-`,
    sandboxNetwork: `${stack}-sbx-net`,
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

/** Image names of a `--build` from source, as the build scripts in `images/` tag them. */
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

/** Argument lists for the engine steps that the CLI runs itself. */
export const commands = {
  volumeExists: (name: string) => ["volume", "inspect", name],
  listImages: () => ["image", "ls", "--format", "{{.Repository}}:{{.Tag}}"],
  imageRemove: (image: string) => ["rmi", image],
  imageRef: (image: string) => ["image", "inspect", "--format", "{{index .RepoTags 0}}", image],
  containerInspect: (name: string) => ["container", "inspect", name],
  stop: (name: string) => ["stop", "-t", "30", name],
  remove: (name: string) => ["rm", "-f", name],
  volumeRemove: (name: string) => ["volume", "rm", name],
  networkExists: (name: string) => ["network", "inspect", name],
  networkRemove: (name: string) => ["network", "rm", "-f", name],
  /** Sandboxes of this stack, created by the server: `<stack>-sbx-<hex>`. */
  listSandboxes: (n: StackNames) => [
    "ps", "-a", "--filter", `name=^${n.sandboxPrefix}`, "--format", "{{.Names}}",
  ],
  /** Sandbox networks: agno's `<stack>-sbx-net` and native per-turn `<stack>-sbx-*-net`. */
  listSandboxNetworks: (n: StackNames) => [
    "network", "ls", "--filter", `name=^${n.sandboxPrefix}`, "--format", "{{.Name}}",
  ],
  /** Their volumes: agno `-workspace`/`-runtime`, native `-work`/`-home`. */
  listSandboxVolumes: (n: StackNames) => [
    "volume", "ls", "--filter", `name=^${n.sandboxPrefix}`, "--format", "{{.Name}}",
  ],
};
