import { existsSync, mkdtempSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { egressBlock, hostAddresses } from "../src/lib/engine.js";
import { parseEnv } from "../src/lib/envfile.js";
import { runCli, tempHome } from "./helpers.js";
import { startMockServer, type MockServer } from "./mock-server.js";

/*
 * `bobos local` against a fake engine (tests/fake-engine) and the fixture bundle
 * (tests/fixtures/deploy). No test reaches a real container engine or the real ~/.bobos.
 */

const FAKE_ENGINE = resolve(import.meta.dirname, "fake-engine");
const BUNDLE = resolve(import.meta.dirname, "fixtures", "deploy");
const STACK = "bobos-cli-test";

let mock: MockServer;
beforeAll(async () => {
  mock = await startMockServer();
});
afterAll(() => mock.close());

function setup(extra: Record<string, string> = {}) {
  const home = tempHome();
  const log = join(mkdtempSync(join(tmpdir(), "bobos-engine-")), "engine.log");
  writeFileSync(log, "");
  const env: Record<string, string | undefined> = {
    BOBOS_HOME: home,
    BOBOS_ENGINE: "podman",
    BOBOS_DEPLOY_DIR: BUNDLE,
    PATH: `${FAKE_ENGINE}:${process.env.PATH}`,
    FAKE_ENGINE_LOG: log,
    BOBOS_ENGINE_SOCKET: undefined,
    BOBOS_API_URL: undefined,
    BOBOS_API_TOKEN: undefined,
    BOBOS_SERVER: undefined,
    BOBOS_STACK: undefined,
    BOBOS_PROJECT: undefined,
    BOBOS_PROJECT_NAME: undefined,
    BOBOS_SANDBOX_BACKEND: undefined,
    BOBOS_IMAGE_TAG: undefined,
    ...extra,
  };
  const calls = () => readFileSync(log, "utf8").trim().split("\n").filter(Boolean);
  const dir = join(home, "local", STACK);
  const cli = (args: string[], more: Record<string, string> = {}) => runCli(args, { env: { ...env, ...more } });
  return { env, home, dir, calls, cli, port: new URL(mock.url).port };
}

const compose = (...sub: string[]) =>
  `compose -p ${STACK} --env-file .env -f compose.yaml -f compose.sandboxes.yaml ${sub.join(" ")}`;

/** An old `bobos up` stack: its config file, as the pre-0.2 CLI wrote it. */
function writeOldConfig(home: string, port = 7799) {
  writeFileSync(
    join(home, `config.${STACK}.json`),
    JSON.stringify({ project: STACK, api_url: `http://127.0.0.1:${port}`, api_token: "bobos_oldtoken", vault_key: "b2xkLWtleS1vZi10aGUtb2xkLXN0YWNrLTAxMjM0NTY3OA==", db_password: "oldpw", engine: "podman", version: "0.1.0", port }),
    { mode: 0o600 },
  );
}

describe("bobos local up --dry-run", () => {
  it("prints the files and the commands, and changes nothing", async () => {
    const { dir, calls, cli } = setup();
    const r = await cli(["local", "up", "--stack", STACK, "--port", "7790", "--version", "0.2.0", "--dry-run"]);
    expect(r.code).toBe(0);
    const plan = JSON.parse(r.stdout);
    expect(plan).toMatchObject({ dry_run: true, stack: STACK, dir, engine: "podman", compose: "docker-compose", version: "0.2.0", takeover: null });
    expect(plan.files.map((f: any) => f.path)).toEqual([
      join(dir, "compose.sandboxes.yaml"), join(dir, "compose.yaml"), join(dir, ".env"), join(dir, "stack.json"),
    ]);
    expect(plan.commands).toEqual([
      { argv: ["podman", ...compose("up", "-d").split(" ")], cwd: dir },
    ]);
    const envText = plan.files.find((f: any) => f.path.endsWith(".env")).content;
    // This machine's own non-private addresses (none on a plain CI runner).
    const { BOBOS_EGRESS_BLOCK: block, ...written } = parseEnv(envText);
    expect(block).toBe(egressBlock("", hostAddresses()) || undefined);
    expect(written).toEqual({
      COMPOSE_PROJECT_NAME: STACK,
      BOBOS_VERSION: "0.2.0",
      BOBOS_API_TOKEN: "<generated>",
      BOBOS_VAULT_KEY: "<generated>",
      POSTGRES_PASSWORD: "<generated>",
      BOBOS_ENGINE_SOCKET: "/run/podman/podman.sock",
      BOBOS_BIND: "127.0.0.1",
      BOBOS_PORT: "7790",
      BOBOS_SANDBOX_BACKEND: "native",
      BOBOS_SERVER_IMAGE: "ghcr.io/bob-sandbox/bobos-server:${BOBOS_VERSION}",
      BOBOS_SANDBOX_IMAGE: "ghcr.io/bob-sandbox/bobos-sandbox:${BOBOS_VERSION}",
    });
    expect(plan.server).toEqual({ name: `local-${STACK}`, url: "http://127.0.0.1:7790", current: true });
    expect(existsSync(dir)).toBe(false);
    expect(calls().some((c) => / (pull|up|down)\b/.test(c) && c.startsWith("compose -p"))).toBe(false);
  });

  it("prints a readable plan in a table format", async () => {
    const { cli } = setup();
    const r = await cli(["local", "up", "--stack", STACK, "--dry-run", "-o", "table"]);
    expect(r.code).toBe(0);
    expect(r.stdout).toContain(`Plan for local stack "${STACK}" (nothing is changed):`);
    expect(r.stdout).toContain("BOBOS_VAULT_KEY=<generated>");
    expect(r.stdout).toContain(`podman ${compose("up", "-d")}`);
  });

  it("with --build builds with the scripts of images/ and does not pull", async () => {
    const { cli } = setup();
    const r = await cli(["local", "up", "--stack", STACK, "--build", "--version", "t1", "--dry-run"]);
    expect(r.code).toBe(0);
    const plan = JSON.parse(r.stdout);
    const root = resolve(import.meta.dirname, "..", "..");
    expect(plan.commands.map((c: any) => c.argv.join(" "))).toEqual([
      `sh ${root}/images/sandbox/build.sh bobos-sandbox:t1`,
      `sh ${root}/images/server/build.sh bobos-server:t1`,
      `podman ${compose("up", "-d")}`,
    ]);
    const e = parseEnv(plan.files.find((f: any) => f.path.endsWith(".env")).content);
    expect(e).toMatchObject({ BOBOS_SANDBOX_IMAGE: "bobos-sandbox:t1", BOBOS_SERVER_IMAGE: "bobos-server:t1" });
  });

  it("--backend agno needs --build: its sandbox image is not published", async () => {
    const { cli } = setup();
    const r = await cli(["local", "up", "--stack", STACK, "--backend", "agno", "--dry-run"]);
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/--backend agno --build/);
  });

  it("uses docker compose and Docker's socket with BOBOS_ENGINE=docker", async () => {
    const { cli } = setup({ BOBOS_ENGINE: "docker" });
    const plan = JSON.parse((await cli(["local", "up", "--stack", STACK, "--dry-run"])).stdout);
    expect(plan).toMatchObject({ engine: "docker", compose: "docker compose" });
    expect(plan.commands[0].argv[0]).toBe("docker");
    expect(plan.files.find((f: any) => f.path.endsWith(".env")).content).toContain("BOBOS_ENGINE_SOCKET=/var/run/docker.sock");
  });

  it("--project is no longer an alias of --stack", async () => {
    const { cli } = setup();
    expect((await cli(["up", "-p", STACK, "--dry-run"])).stderr).toMatch(/unknown option '-p'/);
    const r = await cli(["up", "--project", STACK, "--dry-run"]);
    expect(r.code).toBe(0);
    expect(r.stderr).not.toContain("--stack");
    expect(JSON.parse(r.stdout)).toMatchObject({ stack: "bobos" });
  });

  it("the environment variable BOBOS_PROJECT still names the stack, as in e2e/run.sh", async () => {
    const { cli, home } = setup();
    for (const args of [["local", "up", "--dry-run"], ["up", "--dry-run"]]) {
      const r = await cli(args, { BOBOS_PROJECT: STACK });
      expect(r.code).toBe(0);
      expect(JSON.parse(r.stdout)).toMatchObject({ stack: STACK, dir: join(home, "local", STACK) });
    }
    // BOBOS_PROJECT_NAME is the project of a call, not a stack.
    const n = await cli(["local", "up", "--dry-run"], { BOBOS_PROJECT_NAME: STACK });
    expect(JSON.parse(n.stdout)).toMatchObject({ stack: "bobos" });
  });
});

describe("bobos local up", () => {
  it("writes the stack folder, runs compose, waits for health, and adds the current server", async () => {
    const { calls, cli, dir, home, port } = setup();
    const r = await cli(["local", "up", "--stack", STACK, "--port", port, "--fake-bob", "--version", "0.2.0"]);
    expect(r.code).toBe(0);
    const out = JSON.parse(r.stdout);
    expect(out).toMatchObject({ stack: STACK, server: `local-${STACK}`, url: `http://127.0.0.1:${port}`, version: "0.2.0", takeover: false, current: true, health: { status: "ok" } });
    expect(r.stderr).toContain(`· Stack: ${STACK}. Engine: podman (docker-compose). Port: ${port}. Version: 0.2.0.`);

    const c = calls();
    expect(c).toContain("compose version");
    expect(c).toContain(compose("up", "-d"));
    // Every image is on the (fake) engine: it checks each one and pulls none.
    expect(c).toContain("image inspect ghcr.io/bob-sandbox/bobos-server:0.2.0");
    expect(c).toContain("image inspect docker.io/library/postgres:17");
    expect(c.some((x) => / pull\b|^pull /.test(x))).toBe(false);
    expect(c.some((x) => /^(run|rm|stop|volume (create|rm)|network (create|rm))\b/.test(x))).toBe(false);

    const envPath = join(dir, ".env");
    expect(statSync(envPath).mode & 0o777).toBe(0o600);
    const e = parseEnv(readFileSync(envPath, "utf8"));
    expect(e).toMatchObject({ COMPOSE_PROJECT_NAME: STACK, BOBOS_VERSION: "0.2.0", BOBOS_PORT: port, BOBOS_FAKE_BOB: "1", BOBOS_ENGINE_SOCKET: "/run/podman/podman.sock" });
    expect(e.BOBOS_API_TOKEN).toMatch(/^bobos_[A-Za-z0-9_-]{43}$/);
    expect(Buffer.from(e.BOBOS_VAULT_KEY!, "base64url")).toHaveLength(32);
    expect(e.POSTGRES_PASSWORD!.length).toBeGreaterThan(20);
    expect(readFileSync(join(dir, "compose.yaml"), "utf8")).toBe(readFileSync(join(BUNDLE, "compose.yaml"), "utf8"));
    expect(existsSync(join(dir, ".env.example"))).toBe(false);

    const config = JSON.parse(readFileSync(join(home, "config.json"), "utf8"));
    expect(config).toEqual({ servers: [{ name: `local-${STACK}`, url: `http://127.0.0.1:${port}`, token: e.BOBOS_API_TOKEN }], current: `local-${STACK}` });
    for (const secret of [e.BOBOS_API_TOKEN!, e.BOBOS_VAULT_KEY!, e.POSTGRES_PASSWORD!]) {
      expect(r.stdout + r.stderr).not.toContain(secret);
    }

    // A second run without flags keeps the secrets and every setting, also fake Bob
    // (regression: a later `local up` switched fake Bob off).
    const again = await cli(["local", "up", "--stack", STACK, "--version", "0.2.0"]);
    expect(again.code).toBe(0);
    const e2 = parseEnv(readFileSync(envPath, "utf8"));
    expect(e2.BOBOS_API_TOKEN).toBe(e.BOBOS_API_TOKEN);
    expect(e2.BOBOS_VAULT_KEY).toBe(e.BOBOS_VAULT_KEY);
    expect(e2.POSTGRES_PASSWORD).toBe(e.POSTGRES_PASSWORD);
    expect(e2.BOBOS_PORT).toBe(port);
    expect(e2.BOBOS_FAKE_BOB).toBe("1");
    expect(e2.BOBOS_SANDBOX_BACKEND).toBe("native");

    // `local upgrade` keeps it too; only --no-fake-bob switches it off.
    expect((await cli(["local", "upgrade", "--stack", STACK, "--version", "0.2.0"])).code).toBe(0);
    expect(parseEnv(readFileSync(envPath, "utf8")).BOBOS_FAKE_BOB).toBe("1");
    expect((await cli(["local", "up", "--stack", STACK, "--no-fake-bob", "--version", "0.2.0"])).code).toBe(0);
    expect(parseEnv(readFileSync(envPath, "utf8")).BOBOS_FAKE_BOB).toBeUndefined();
    expect((await cli(["local", "up", "--stack", STACK, "--version", "0.2.0"])).code).toBe(0);
    expect(parseEnv(readFileSync(envPath, "utf8")).BOBOS_FAKE_BOB).toBeUndefined();
  });

  it("never changes the backend or the port of an existing stack without a flag", async () => {
    const { cli, dir, port } = setup();
    expect((await cli(["local", "up", "--stack", STACK, "--port", port, "--version", "0.2.0"])).code).toBe(0);
    const envPath = join(dir, ".env");
    const e = parseEnv(readFileSync(envPath, "utf8"));
    e.BOBOS_SANDBOX_BACKEND = "agno";
    e.BOBOS_SANDBOX_IMAGE = "localhost/bobos-sandbox:0.2.0-agno";
    writeFileSync(envPath, Object.entries(e).map(([k, v]) => `${k}=${v}`).join("\n") + "\n");
    // The environment variable is a default for a new stack only.
    const r = await cli(["local", "up", "--stack", STACK], { BOBOS_SANDBOX_BACKEND: "native" });
    expect(r.code).toBe(0);
    const e2 = parseEnv(readFileSync(envPath, "utf8"));
    expect(e2.BOBOS_SANDBOX_BACKEND).toBe("agno");
    expect(e2.BOBOS_PORT).toBe(port);
  });

  it("does not make a local stack current when another server is current", async () => {
    const { cli, home, port } = setup();
    writeFileSync(join(home, "config.json"), JSON.stringify({ servers: [{ name: "prod", url: "https://b.example.com", token: "t" }], current: "prod" }));
    const r = await cli(["local", "up", "--stack", STACK, "--port", port]);
    expect(r.code).toBe(0);
    expect(JSON.parse(readFileSync(join(home, "config.json"), "utf8")).current).toBe("prod");
  });
});

describe("images, pulls and failed attempts", () => {
  const SERVER = "ghcr.io/bob-sandbox/bobos-server:0.2.0";

  /** A stack as `local up --build` leaves it: its .env names the local images. */
  async function builtStack() {
    const s = setup();
    expect((await s.cli(["local", "up", "--stack", STACK, "--port", s.port, "--version", "0.2.0"])).code).toBe(0);
    const envPath = join(s.dir, ".env");
    const e = parseEnv(readFileSync(envPath, "utf8"));
    e.BOBOS_SERVER_IMAGE = "localhost/bobos-server:0.2.0";
    e.BOBOS_SANDBOX_IMAGE = "localhost/bobos-sandbox:0.2.0";
    writeFileSync(envPath, Object.entries(e).map(([k, v]) => `${k}=${v}`).join("\n") + "\n");
    return { ...s, envPath };
  }

  it("a stack built from source keeps its local images on a later up, and pulls nothing", async () => {
    const { cli, envPath, calls } = await builtStack();
    const before = calls().length;
    const r = await cli(["local", "up", "--stack", STACK]);
    expect(r.code).toBe(0);
    const e = parseEnv(readFileSync(envPath, "utf8"));
    expect(e).toMatchObject({ BOBOS_SERVER_IMAGE: "localhost/bobos-server:0.2.0", BOBOS_SANDBOX_IMAGE: "localhost/bobos-sandbox:0.2.0" });
    const c = calls().slice(before);
    expect(c).toContain("image inspect localhost/bobos-server:0.2.0");
    expect(c.some((x) => / pull\b|^pull /.test(x))).toBe(false);
  });

  it("--pull, --version and upgrade move a local build back to the published images", async () => {
    const { cli } = await builtStack();
    for (const args of [["--pull"], ["--version", "0.2.0"]]) {
      const plan = JSON.parse((await cli(["local", "up", "--stack", STACK, ...args, "--dry-run"])).stdout);
      const e = parseEnv(plan.files.find((f: any) => f.path.endsWith(".env")).content);
      expect(e.BOBOS_SERVER_IMAGE).toBe("ghcr.io/bob-sandbox/bobos-server:${BOBOS_VERSION}");
      expect(plan.commands.some((x: any) => x.argv.at(-1) === "pull")).toBe(args[0] === "--pull");
    }
    const up = JSON.parse((await cli(["local", "upgrade", "--stack", STACK, "--dry-run"])).stdout);
    expect(parseEnv(up.files.find((f: any) => f.path.endsWith(".env")).content).BOBOS_SANDBOX_IMAGE).toBe("ghcr.io/bob-sandbox/bobos-sandbox:${BOBOS_VERSION}");
    expect(up.commands.map((x: any) => x.argv.at(-1))).toEqual(["pull", "-d"]);
  });

  it("pulls only the images that are not on this machine", async () => {
    const { cli, dir } = setup({ FAKE_MISSING_IMAGES: "docker.io/library/postgres:17" });
    const plan = JSON.parse((await cli(["local", "up", "--stack", STACK, "--version", "0.2.0", "--dry-run"])).stdout);
    expect(plan.commands).toEqual([
      { argv: ["podman", "pull", "docker.io/library/postgres:17"] },
      { argv: ["podman", ...compose("up", "-d").split(" ")], cwd: dir },
    ]);
  });

  it("says to build again when a local image of the stack is gone", async () => {
    const { cli } = await builtStack();
    const r = await cli(["local", "up", "--stack", STACK], { FAKE_MISSING_IMAGES: "localhost/bobos-server:0.2.0" });
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/localhost\/bobos-server:0.2.0 of this stack is not on this machine.*--build.*--pull/);
  });

  it("explains a pull that the registry refuses, above the original error", async () => {
    const { cli } = setup({ FAKE_MISSING_IMAGES: SERVER, FAKE_PULL_DENIED: "1" });
    const r = await cli(["local", "up", "--stack", STACK, "--version", "0.2.0"]);
    expect(r.code).toBe(1);
    // The engine's own output streams first; the CLI's error comes after it.
    const err = r.stderr.slice(r.stderr.indexOf("Error: Pulling"));
    expect(err).toMatch(/Pulling ghcr.io\/bob-sandbox\/bobos-server:0.2.0 failed \(exit 125\)/);
    expect(err).toMatch(/they are private. Log in with `podman login ghcr.io` and a token that has read:packages, or build them from source with `bobos local up --build`/);
    expect(err.indexOf("read:packages")).toBeLessThan(err.indexOf("403 (Forbidden)"));
  });

  it("explains a refused pull of `local upgrade` too", async () => {
    const { cli, port } = setup();
    await cli(["local", "up", "--stack", STACK, "--port", port]);
    const r = await cli(["local", "upgrade", "--stack", STACK], { FAKE_PULL_DENIED: "1" });
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/podman login ghcr.io/);
  });

  it("a failed up leaves the .env as it was", async () => {
    const { cli, dir, port } = setup();
    expect((await cli(["local", "up", "--stack", STACK, "--port", port])).code).toBe(0);
    const envPath = join(dir, ".env");
    const before = readFileSync(envPath, "utf8");
    const attempts: Record<string, string>[] = [{ FAKE_UP_FAIL: "1" }, { FAKE_PULL_DENIED: "1" }];
    for (const more of attempts) {
      const r = await cli(["local", "up", "--stack", STACK, "--port", "7781", "--fake-bob", "--pull"], more);
      expect(r.code).toBe(1);
      expect(r.stderr).toContain("The stack's .env is as it was before this attempt.");
      expect(readFileSync(envPath, "utf8")).toBe(before);
      expect(statSync(envPath).mode & 0o777).toBe(0o600);
    }
  });
});

describe("takeover of a stack from the old `bobos up`", () => {
  it("plans to remove the old containers and to start compose on the old volumes, with the old secrets", async () => {
    const { cli, home, dir } = setup({ FAKE_LEGACY: "1" });
    writeOldConfig(home);
    const r = await cli(["local", "up", "--stack", STACK, "--version", "0.2.0", "--dry-run"]);
    expect(r.code).toBe(0);
    const plan = JSON.parse(r.stdout);
    expect(plan.takeover).toEqual({
      containers: [`${STACK}-server`, `${STACK}-postgres`],
      network: STACK,
      volumes: [`${STACK}-pgdata`, `${STACK}-checkpoints`],
    });
    // The bundle uses the old names for the volumes, so compose uses them as they are.
    expect(plan.commands).toEqual([
      { argv: ["podman", "stop", "-t", "30", `${STACK}-server`] },
      { argv: ["podman", "rm", "-f", `${STACK}-server`] },
      { argv: ["podman", "stop", "-t", "30", `${STACK}-postgres`] },
      { argv: ["podman", "rm", "-f", `${STACK}-postgres`] },
      { argv: ["podman", "network", "rm", "-f", STACK] },
      { argv: ["podman", ...compose("up", "-d").split(" ")], cwd: dir },
    ]);
    expect(plan.files.some((f: any) => f.path.endsWith("override.yaml"))).toBe(false);
    // The secrets come from the old config: kept, not generated.
    const e = parseEnv(plan.files.find((f: any) => f.path.endsWith(".env")).content);
    expect(e).toMatchObject({ BOBOS_API_TOKEN: "<kept>", BOBOS_VAULT_KEY: "<kept>", POSTGRES_PASSWORD: "<kept>", BOBOS_PORT: "7799" });
  });

  it("takes it over: same volumes, same token, same vault key, same database password", async () => {
    const { cli, home, dir, calls, port } = setup({ FAKE_LEGACY: "1" });
    writeOldConfig(home, Number(port));
    const r = await cli(["local", "up", "--stack", STACK, "--version", "0.2.0"]);
    expect(r.code).toBe(0);
    expect(JSON.parse(r.stdout)).toMatchObject({ takeover: true, server: `local-${STACK}` });
    const e = parseEnv(readFileSync(join(dir, ".env"), "utf8"));
    expect(e).toMatchObject({ BOBOS_API_TOKEN: "bobos_oldtoken", BOBOS_VAULT_KEY: "b2xkLWtleS1vZi10aGUtb2xkLXN0YWNrLTAxMjM0NTY3OA==", POSTGRES_PASSWORD: "oldpw" });
    const c = calls();
    expect(c.indexOf(`rm -f ${STACK}-postgres`)).toBeLessThan(c.findIndex((x) => x.endsWith(" up -d")));
    expect(c.some((x) => x.startsWith("volume rm") || x.startsWith("volume create"))).toBe(false);
    expect(existsSync(join(home, `config.${STACK}.json.bak`))).toBe(true);
    const config = JSON.parse(readFileSync(join(home, "config.json"), "utf8"));
    expect(config.servers).toEqual([{ name: `local-${STACK}`, url: `http://127.0.0.1:${port}`, token: "bobos_oldtoken" }]);
  });

  it("a refused pull leaves the old containers running", async () => {
    const { cli, home, calls, port } = setup({ FAKE_LEGACY: "1", FAKE_PULL_DENIED: "1" });
    writeOldConfig(home, Number(port));
    for (const args of [["upgrade"], ["up", "--pull"]]) {
      const r = await cli(["local", ...args, "--stack", STACK]);
      expect(r.code).toBe(1);
      expect(r.stderr).toMatch(/podman login ghcr.io/);
    }
    const c = calls();
    expect(c.some((x) => x.endsWith(" pull"))).toBe(true);
    expect(c.some((x) => /^(stop|rm|network rm)\b/.test(x))).toBe(false);
  });

  it("refuses when the old data is there but its secrets are not", async () => {
    const { cli, calls } = setup({ FAKE_LEGACY: "1" });
    const r = await cli(["local", "up", "--stack", STACK]);
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/database password and vault key/);
    expect(calls().some((x) => x.startsWith("rm") || x.endsWith(" up -d"))).toBe(false);
  });

  it("does not take over a stack that compose made, though it has the same names", async () => {
    const { cli, port } = setup();
    const first = await cli(["local", "up", "--stack", STACK, "--port", port]);
    expect(first.code).toBe(0);
    const again = await cli(["local", "up", "--stack", STACK, "--dry-run"], { FAKE_LEGACY: "compose" });
    expect(again.code).toBe(0);
    const plan = JSON.parse(again.stdout);
    expect(plan.takeover).toBeNull();
    expect(plan.commands.some((x: any) => x.argv.includes("rm") || x.argv.includes("stop"))).toBe(false);
  });
});

describe("bobos local down, status, path, upgrade", () => {
  it("down stops the stack and the sandboxes, and keeps the data", async () => {
    const { cli, calls, port } = setup();
    await cli(["local", "up", "--stack", STACK, "--port", port]);
    const r = await cli(["down", "--stack", STACK]);
    expect(r.code).toBe(0);
    expect(JSON.parse(r.stdout)).toMatchObject({ stack: STACK, stopped: true, volumes_removed: false });
    const c = calls();
    expect(c).toContain(compose("down"));
    expect(c).toContain(`rm -f ${STACK}-sbx-sesn_1-1`);
    expect(c).toContain(`network rm -f ${STACK}-sbx-sesn_1-1-net`);
    expect(c.join("\n")).not.toMatch(/bobos-sbx-sesn_2/);
    expect(c.some((x) => x.startsWith("volume rm") || x.startsWith("rmi"))).toBe(false);
  });

  it("down --volumes removes the old volumes, the session volumes and the environment images", async () => {
    const { cli, calls, home, port, dir } = setup({ FAKE_LEGACY: "1" });
    writeOldConfig(home, Number(port));
    await cli(["local", "up", "--stack", STACK]);
    const r = await cli(["local", "down", "--stack", STACK, "--volumes", "--yes"]);
    expect(r.code).toBe(0);
    const c = calls();
    expect(c).toContain(compose("down", "--volumes"));
    for (const v of [`${STACK}-pgdata`, `${STACK}-checkpoints`, `${STACK}-sbx-sesn_1-work`, `${STACK}-sbx-sesn_1-home`]) {
      expect(c).toContain(`volume rm ${v}`);
    }
    expect(c).toContain(`rmi localhost/${STACK}-env-python-dev:2735af45c43d`);
    expect(c.join("\n")).not.toMatch(/bobos-env-other|bobos-sandbox:0.1.0|bobos-sbx-sesn_2/);
    expect(existsSync(join(dir, "legacy.json"))).toBe(false);
  });

  it("down --volumes refuses without --yes when it cannot ask", async () => {
    const { cli, calls } = setup();
    const r = await cli(["local", "down", "--stack", STACK, "--volumes"]);
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/Add --yes/);
    expect(calls().some((x) => x.startsWith("rm") || x.startsWith("volume rm") || x.endsWith("down --volumes"))).toBe(false);
  });

  it("status shows the services and the health; path prints the folder", async () => {
    const { cli, port, dir } = setup();
    await cli(["local", "up", "--stack", STACK, "--port", port]);
    const s = await cli(["local", "status", "--stack", STACK]);
    expect(s.code).toBe(0);
    expect(JSON.parse(s.stdout)).toMatchObject({
      stack: STACK, dir, server: `local-${STACK}`, engine: "podman", compose: "docker-compose",
      services: [{ service: "postgres", state: "running", health: "healthy" }, { service: "server", state: "running" }],
      health: { status: "ok" },
    });
    expect((await cli(["local", "path", "--stack", STACK, "-o", "table"])).stdout).toBe(`${dir}\n`);
  });

  it("upgrade needs a stack, and moves the version", async () => {
    const { cli, port, dir } = setup();
    expect((await cli(["local", "upgrade", "--stack", STACK])).stderr).toMatch(/no local stack/);
    await cli(["local", "up", "--stack", STACK, "--port", port, "--version", "0.2.0"]);
    const r = await cli(["local", "upgrade", "--stack", STACK, "--version", "0.5.12", "--dry-run"]);
    expect(r.code).toBe(0);
    const plan = JSON.parse(r.stdout);
    expect(plan.version).toBe("0.5.12");
    expect(plan.commands.map((c: any) => c.argv.at(-1))).toEqual(["pull", "-d"]);
    expect(parseEnv(plan.files.find((f: any) => f.path.endsWith(".env")).content)).toMatchObject({ BOBOS_VERSION: "0.5.12", BOBOS_PORT: port, BOBOS_API_TOKEN: "<kept>" });
    expect(parseEnv(readFileSync(join(dir, ".env"), "utf8")).BOBOS_VERSION).toBe("0.2.0");
  });
});
