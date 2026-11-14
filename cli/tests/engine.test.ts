import { imagePlan } from "../src/commands/platform.js";
import { commands, databaseUrl, environmentImages, SERVER_SECRET_VARS, stackNames } from "../src/lib/engine.js";

describe("engine commands", () => {
  it("uses the CONTRACTS names for the default project", () => {
    expect(stackNames("bobos")).toEqual({
      network: "bobos",
      pgVolume: "bobos-pgdata",
      checkpointVolume: "bobos-checkpoints",
      postgres: "bobos-postgres",
      server: "bobos-server",
      sandboxPrefix: "bobos-sbx-",
      sandboxNetwork: "bobos-sbx-net",
    });
  });

  it("prefixes every resource with the project", () => {
    const n = stackNames("bobos-cli-test");
    expect(Object.values(n).every((v) => v.startsWith("bobos-cli-test"))).toBe(true);
  });

  it("builds the server command without secret values on the command line", () => {
    const args = commands.serverRun({
      project: "bobos-cli-test",
      port: 7711,
      version: "0.1.0",
      socket: "/run/podman/podman.sock",
      dbPassword: "s3cret",
      fakeBob: true,
      serverEngine: "podman-remote",
      backend: "native",
      sandboxRef: "localhost/bobos-sandbox-native:0.1.0",
    });
    const line = args.join(" ");
    expect(args.slice(0, 2)).toEqual(["run", "-d"]);
    expect(line).toContain("--name bobos-cli-test-server");
    expect(line).toContain("--network bobos-cli-test");
    expect(line).toContain("-p 127.0.0.1:7711:7700");
    expect(line).toContain("-v /run/podman/podman.sock:/var/run/docker.sock");
    expect(line).toContain("-v bobos-cli-test-checkpoints:/var/lib/bobos/checkpoints");
    expect(line).toContain("-e DOCKER_HOST=unix:///var/run/docker.sock");
    expect(line).toContain("-e BOBOS_SANDBOX_IMAGE=localhost/bobos-sandbox-native:0.1.0");
    expect(line).toContain("-e BOBOS_SANDBOX_BACKEND=native");
    expect(line).toContain("-e BOBOS_ENGINE=podman-remote");
    expect(line).toContain("-e CONTAINER_HOST=unix:///var/run/docker.sock");
    expect(line).toContain("-e BOBOS_FAKE_BOB=1");
    for (const v of SERVER_SECRET_VARS) {
      const i = args.indexOf(v);
      expect(i).toBeGreaterThan(0);
      expect(args[i - 1]).toBe("-e");
    }
    expect(line).not.toContain("s3cret");
    expect(args.at(-1)).toBe("bobos-server:0.1.0");
  });

  it("builds the Postgres command with the password from the environment", () => {
    const args = commands.postgresRun("bobos");
    expect(args).toContain("docker.io/library/postgres:17");
    expect(args).toContain("bobos-pgdata:/var/lib/postgresql/data");
    expect(args).toContain("POSTGRES_PASSWORD");
    expect(args.join(" ")).not.toMatch(/-p /);
  });

  it("points the database URL at the Postgres container", () => {
    expect(databaseUrl("bobos", "pw")).toBe("postgresql://bobos:pw@bobos-postgres:5432/bobos");
  });
});

describe("imagePlan", () => {
  it("builds sandbox, then sandbox-native on it, then the server, with each script's arguments", () => {
    expect(imagePlan("t1")).toEqual([
      { kind: "sandbox", image: "bobos-sandbox:t1", args: ["bobos-sandbox:t1"] },
      { kind: "sandbox-native", image: "bobos-sandbox-native:t1", args: ["t1"] },
      { kind: "server", image: "bobos-server:t1", args: ["bobos-server:t1"], env: { BOBOS_AGNO_PATCHES: "0" } },
    ]);
    expect(imagePlan("t1", "agno")).toEqual([
      { kind: "sandbox", image: "bobos-sandbox:t1", args: ["bobos-sandbox:t1"] },
      { kind: "server", image: "bobos-server:t1-agno", args: ["bobos-server:t1-agno"], env: { BOBOS_AGNO_PATCHES: "1" } },
    ]);
  });

  it("falls back to the plain sandbox image name for the agno backend", () => {
    const args = commands.serverRun({
      project: "p", port: 1, version: "v", socket: "/s", dbPassword: "x", serverEngine: "docker", backend: "agno",
    });
    expect(args).toContain("BOBOS_SANDBOX_IMAGE=bobos-sandbox:v");
    expect(args).toContain("BOBOS_SANDBOX_BACKEND=agno");
    expect(args.at(-1)).toBe("bobos-server:v-agno");
  });
});

describe("environmentImages", () => {
  it("finds only the project's environment images", () => {
    const listed = [
      "localhost/bobos-cli-test-env-python-dev:2735af45c43d",
      "bobos-cli-test-env-node:abc",
      "localhost/bobos-env-python-dev:1",
      "localhost/bobos-sandbox:0.1.0",
      "localhost/bobos-cli-test-server:1",
      "<none>:<none>",
      "",
    ];
    expect(environmentImages("bobos-cli-test", listed)).toEqual([
      "localhost/bobos-cli-test-env-python-dev:2735af45c43d",
      "bobos-cli-test-env-node:abc",
    ]);
    expect(environmentImages("bobos", listed)).toEqual(["localhost/bobos-env-python-dev:1"]);
  });
});
