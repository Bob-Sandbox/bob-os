import { resolve } from "node:path";
import { buildPlan, redactEnv } from "../src/commands/local.js";
import { bundleFiles, composeArgs, composeProvider, legacyVolumeMap, overrideYaml, parseComposePs } from "../src/lib/compose.js";
import { environmentImages, stackNames } from "../src/lib/engine.js";

const BUNDLE = resolve(import.meta.dirname, "fixtures", "deploy");

describe("stack names", () => {
  it("keeps the names of the pre-0.2 stack", () => {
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
});

describe("compose", () => {
  it("builds the compose arguments of a stack", () => {
    expect(composeArgs("dev", ["compose.yaml", "compose.sandboxes.yaml"], ["up", "-d"])).toEqual([
      "compose", "-p", "dev", "--env-file", ".env", "-f", "compose.yaml", "-f", "compose.sandboxes.yaml", "up", "-d",
    ]);
  });

  it("names the provider behind podman compose", () => {
    expect(composeProvider('>>>> Executing external compose provider "/opt/homebrew/bin/docker-compose". Please see')).toBe("docker-compose");
    expect(composeProvider('>>>> Executing external compose provider "/usr/bin/podman-compose". <<<<')).toBe("podman-compose");
    expect(composeProvider("podman-compose version 1.2.0")).toBe("podman-compose");
    expect(composeProvider("???")).toBe("unknown");
  });

  it("copies the compose files of the bundle, not its .env files or README", () => {
    expect(bundleFiles(BUNDLE)).toEqual(["compose.sandboxes.yaml", "compose.yaml"]);
  });

  it("maps the bundle's volumes to the old volume names", () => {
    expect(legacyVolumeMap(BUNDLE, "dev")).toEqual({ pgdata: "dev-pgdata", checkpoints: "dev-checkpoints" });
    expect(overrideYaml({ pgdata: "dev-pgdata" })).toContain("volumes:\n  pgdata:\n    external: true\n    name: dev-pgdata\n");
  });

  it("reads compose ps from Docker Compose (array or lines) and podman-compose", () => {
    expect(parseComposePs('[{"Service":"server","Name":"b-server-1","State":"running","Health":"healthy"}]')).toEqual([
      { service: "server", name: "b-server-1", state: "running", health: "healthy" },
    ]);
    expect(parseComposePs('{"Service":"a","Name":"x","State":"exited"}\n{"Service":"b","Name":"y","State":"running"}').map((s) => s.service)).toEqual(["a", "b"]);
    expect(parseComposePs('[{"Names":["b_server_1"],"State":"running","Labels":{"com.docker.compose.service":"server"}}]')).toEqual([
      { service: "server", name: "b_server_1", state: "running", health: undefined },
    ]);
    expect(parseComposePs("")).toEqual([]);
  });

  it("never shows a secret of the .env in a plan", () => {
    const text = redactEnv({ BOBOS_API_TOKEN: "tok", BOBOS_VAULT_KEY: "key", POSTGRES_PASSWORD: "pw", BOBOS_PORT: "1" }, ["BOBOS_API_TOKEN"]);
    expect(text).toContain("BOBOS_API_TOKEN=<generated>");
    expect(text).toContain("BOBOS_VAULT_KEY=<kept>");
    expect(text).toContain("BOBOS_PORT=1");
    expect(text).not.toMatch(/tok\b|=key|=pw/);
  });
});

describe("buildPlan", () => {
  it("builds the sandbox (native or agno target) and the server from the repository root", () => {
    expect(buildPlan("podman", "/src", "0.2.0", "native")).toEqual([
      {
        image: "bobos-sandbox:0.2.0",
        argv: ["podman", "build", "-f", "/src/images/sandbox/Containerfile", "--target", "native", "--build-arg", "BOBOS_VERSION=0.2.0", "-t", "bobos-sandbox:0.2.0", "/src"],
      },
      {
        image: "bobos-server:0.2.0",
        argv: ["podman", "build", "-f", "/src/images/server/Containerfile", "--build-arg", "BOBOS_VERSION=0.2.0", "-t", "bobos-server:0.2.0", "/src"],
      },
    ]);
    expect(buildPlan("docker", "/src", "v", "agno")[0]!.argv).toContain("agno");
    expect(buildPlan("docker", "/src", "v", "agno")[0]!.image).toBe("bobos-sandbox:v-agno");
  });
});

describe("environmentImages", () => {
  it("finds only the stack's environment images", () => {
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
