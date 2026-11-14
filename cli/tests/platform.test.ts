import { readFileSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { runCli, tempHome } from "./helpers.js";
import { startMockServer, type MockServer } from "./mock-server.js";

const FAKE_ENGINE = resolve(import.meta.dirname, "fake-engine");

let mock: MockServer;
beforeAll(async () => {
  mock = await startMockServer();
});
afterAll(() => mock.close());

function setup() {
  const home = tempHome();
  const log = join(home, "engine.log");
  writeFileSync(log, "");
  const port = new URL(mock.url).port;
  const env = {
    BOBOS_HOME: home,
    BOBOS_ENGINE: "podman",
    PATH: `${FAKE_ENGINE}:${process.env.PATH}`,
    FAKE_ENGINE_LOG: log,
  };
  const calls = () => readFileSync(log, "utf8").trim().split("\n");
  return { env, port, calls };
}

describe("bobos up and down with a fake engine", () => {
  it("up keeps stdout pure JSON when piped and puts progress on stderr", async () => {
    const { env, port, calls } = setup();
    const r = await runCli(["up", "-p", "bobos-cli-test", "--port", port, "--fake-bob", "--tag", "t1"], { env });
    expect(r.code).toBe(0);
    const out = JSON.parse(r.stdout);
    expect(out).toMatchObject({ project: "bobos-cli-test", version: "t1", health: { status: "ok" } });
    expect(r.stderr).toContain("· Engine: podman. Project: bobos-cli-test.");
    expect(r.stderr).toContain("Starting bobos-cli-test-server");
    const server = calls().find((c) => c.startsWith("run -d --name bobos-cli-test-server"))!;
    expect(server).toContain("BOBOS_SANDBOX_BACKEND=native");
    expect(server).toContain("BOBOS_SANDBOX_IMAGE=localhost/bobos-sandbox-native:t1");
    expect(server).toContain("BOBOS_FAKE_BOB=1");
    expect(server.endsWith("bobos-server:t1")).toBe(true);
    const cfg = JSON.parse(readFileSync(join(env.BOBOS_HOME, "config.bobos-cli-test.json"), "utf8"));
    expect(server).not.toContain(cfg.api_token);
    expect(server).not.toContain(cfg.vault_key);
  });

  it("up builds a missing image with the repository script, with the build output on stderr", async () => {
    const { env, port, calls } = setup();
    const r = await runCli(["up", "-p", "bobos-cli-test", "--port", port, "--tag", "t2"], {
      env: { ...env, FAKE_MISSING_IMAGE: "bobos-server:t2" },
    });
    expect(r.code).toBe(0);
    expect(() => JSON.parse(r.stdout)).not.toThrow();
    expect(r.stdout).not.toContain("STEP");
    expect(r.stderr).toContain("Building image bobos-server:t2");
    expect(r.stderr).toContain("STEP 1/1: FROM fake");
    const build = calls().find((c) => c.startsWith("build"))!;
    expect(build).toContain("--tag bobos-server:t2");
  });

  it("down removes only the project's containers and networks, and keeps data", async () => {
    const { env, calls } = setup();
    const r = await runCli(["down", "-p", "bobos-cli-test"], { env });
    expect(r.code).toBe(0);
    expect(JSON.parse(r.stdout)).toMatchObject({ stopped: true, volumes_removed: false });
    const c = calls();
    expect(c).toContain("rm -f bobos-cli-test-sbx-sesn_1-1");
    expect(c).toContain("network rm -f bobos-cli-test-sbx-sesn_1-1-net");
    expect(c).toContain("network rm -f bobos-cli-test");
    expect(c.join("\n")).not.toMatch(/bobos-sbx-sesn_2/);
    expect(c.some((x) => x.startsWith("volume rm") || x.startsWith("rmi"))).toBe(false);
  });

  it("down --volumes also removes the project's volumes and environment images", async () => {
    const { env, calls } = setup();
    const r = await runCli(["down", "-p", "bobos-cli-test", "--volumes", "--yes"], { env });
    expect(r.code).toBe(0);
    const c = calls();
    for (const v of ["bobos-cli-test-pgdata", "bobos-cli-test-checkpoints", "bobos-cli-test-sbx-sesn_1-work", "bobos-cli-test-sbx-sesn_1-home"]) {
      expect(c).toContain(`volume rm ${v}`);
    }
    expect(c).toContain("rmi localhost/bobos-cli-test-env-python-dev:2735af45c43d");
    expect(c.join("\n")).not.toMatch(/bobos-env-other|bobos-sandbox:0.1.0|bobos-sbx-sesn_2/);
  });

  it("down --volumes refuses without --yes when it cannot ask", async () => {
    const { env, calls } = setup();
    const r = await runCli(["down", "-p", "bobos-cli-test", "--volumes"], { env });
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/Add --yes/);
    expect(calls().some((x) => x.startsWith("rm") || x.startsWith("volume rm"))).toBe(false);
  });
});
