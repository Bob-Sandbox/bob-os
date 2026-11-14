import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { consoleUrl } from "../src/commands/console.js";
import { runCli, tempHome } from "./helpers.js";

describe("bobos console", () => {
  it("puts the token in the URL fragment, never in the query", () => {
    const url = consoleUrl("http://127.0.0.1:7730/", "bobos_a+b/c");
    expect(url).toBe("http://127.0.0.1:7730/console/#token=bobos_a%2Bb%2Fc");
    expect(new URL(url).search).toBe("");
  });

  it("--print prints the URL of the project's stack with its token", async () => {
    const home = tempHome();
    writeFileSync(join(home, "config.dev.json"), JSON.stringify({ project: "dev", api_url: "http://127.0.0.1:7730", api_token: "bobos_tok", port: 7730 }));
    const r = await runCli(["--project", "dev", "console", "--print"], { env: { BOBOS_HOME: home, BOBOS_API_URL: undefined, BOBOS_API_TOKEN: undefined } });
    expect(r.code).toBe(0);
    expect(r.stdout).toBe("http://127.0.0.1:7730/console/#token=bobos_tok\n");
    const j = await runCli(["--project", "dev", "--json", "console", "--print"], { env: { BOBOS_HOME: home, BOBOS_API_URL: undefined, BOBOS_API_TOKEN: undefined } });
    expect(JSON.parse(j.stdout)).toEqual({ url: "http://127.0.0.1:7730/console/#token=bobos_tok" });
  });

  it("uses BOBOS_API_URL and BOBOS_API_TOKEN", async () => {
    const r = await runCli(["console", "--print"], { env: { BOBOS_HOME: tempHome(), BOBOS_API_URL: "http://h:1", BOBOS_API_TOKEN: "t" } });
    expect(r.stdout.trim()).toBe("http://h:1/console/#token=t");
  });

  it("fails without a stack or a token", async () => {
    const r = await runCli(["console", "--print"], { env: { BOBOS_HOME: tempHome(), BOBOS_API_URL: undefined, BOBOS_API_TOKEN: undefined } });
    expect(r.code).toBe(1);
    expect(r.stderr).toMatch(/bobos up/);
    const n = await runCli(["console", "--print"], { env: { BOBOS_HOME: tempHome(), BOBOS_API_URL: "http://h:1", BOBOS_API_TOKEN: undefined } });
    expect(n.code).toBe(1);
    expect(n.stderr).toMatch(/No API token/);
  });
});
