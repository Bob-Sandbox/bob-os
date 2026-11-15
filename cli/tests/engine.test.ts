import { resolve } from "node:path";
import { buildPlan, redactEnv } from "../src/commands/local.js";
import { bundleFiles, composeArgs, composeFiles, composeProvider, parseComposePs } from "../src/lib/compose.js";
import { egressBlock, environmentImages, stackNames } from "../src/lib/engine.js";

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

  it("names both compose files on the command line (podman-compose ignores COMPOSE_FILE)", () => {
    expect(composeFiles(BUNDLE)).toEqual(["compose.yaml", "compose.sandboxes.yaml"]);
    expect(composeFiles("/nonexistent")).toEqual(["compose.yaml"]);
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
  it("builds the sandbox and the server with the scripts of images/", () => {
    expect(buildPlan("/src", "0.2.0", "native")).toEqual([
      { image: "bobos-sandbox:0.2.0", argv: ["sh", "/src/images/sandbox/build.sh", "bobos-sandbox:0.2.0"], env: { BOBOS_SANDBOX_TARGET: "native" } },
      { image: "bobos-server:0.2.0", argv: ["sh", "/src/images/server/build.sh", "bobos-server:0.2.0"], env: { BOBOS_AGNO_PATCHES: "0" } },
    ]);
  });

  it("builds the agno sandbox target and the patched server for the agno backend", () => {
    expect(buildPlan("/src", "v", "agno")).toEqual([
      { image: "bobos-sandbox:v-agno", argv: ["sh", "/src/images/sandbox/build.sh", "bobos-sandbox:v-agno"], env: { BOBOS_SANDBOX_TARGET: "agno" } },
      { image: "bobos-server:v-agno", argv: ["sh", "/src/images/server/build.sh", "bobos-server:v-agno"], env: { BOBOS_AGNO_PATCHES: "1" } },
    ]);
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

describe("egress block list", () => {
  it("adds this machine's addresses that the firewall does not drop, and keeps the operator's entries", () => {
    const addresses = ["192.168.1.20", "10.0.0.5", "9.12.34.56", "172.20.1.1", "100.64.3.4", "203.0.114.7", "not-ip"];
    expect(egressBlock("", addresses)).toBe("9.12.34.56,203.0.114.7");
    expect(egressBlock(undefined, ["192.168.1.20"])).toBe("");
    // Operator entries stay first; an address already listed is not added again.
    expect(egressBlock("198.51.99.0/24, 9.12.34.56", addresses)).toBe("198.51.99.0/24,9.12.34.56,203.0.114.7");
    expect(egressBlock("9.12.34.56/32", ["9.12.34.56"])).toBe("9.12.34.56/32");
  });
});
