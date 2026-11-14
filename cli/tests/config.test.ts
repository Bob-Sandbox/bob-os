import { statSync } from "node:fs";
import { join } from "node:path";
import {
  configPath,
  ensureConfig,
  loadConfig,
  newFernetKey,
  resolveApiTarget,
  saveConfig,
  validateProject,
} from "../src/lib/config.js";
import { tempHome } from "./helpers.js";

describe("config", () => {
  it("uses config.json for the default project and config.<name>.json for others", () => {
    const env = { BOBOS_HOME: "/x" };
    expect(configPath("bobos", env)).toBe(join("/x", "config.json"));
    expect(configPath("bobos-cli-test", env)).toBe(join("/x", "config.bobos-cli-test.json"));
  });

  it("saves with mode 0600 and keeps the secrets on the next run", () => {
    const env = { BOBOS_HOME: tempHome() };
    const first = ensureConfig("p1", 7711, env);
    expect(first.created).toBe(true);
    const path = saveConfig(first.config, env);
    expect(statSync(path).mode & 0o777).toBe(0o600);
    const second = ensureConfig("p1", 7712, env);
    expect(second.created).toBe(false);
    expect(second.config.api_token).toBe(first.config.api_token);
    expect(second.config.vault_key).toBe(first.config.vault_key);
    expect(second.config.api_url).toBe("http://127.0.0.1:7712");
    expect(loadConfig("p1", env)?.api_url).toBe("http://127.0.0.1:7711");
  });

  it("makes a valid Fernet key", () => {
    const key = newFernetKey();
    expect(key).toMatch(/^[A-Za-z0-9_-]{43}=$/);
    expect(Buffer.from(key, "base64url")).toHaveLength(32);
  });

  it("resolves the API from the config, and env vars override it", () => {
    const env: Record<string, string> = { BOBOS_HOME: tempHome() };
    expect(() => resolveApiTarget("bobos", env)).toThrow(/Run `bobos up` first/);
    expect(() => resolveApiTarget("other", env)).toThrow(/bobos up --project other/);
    const { config } = ensureConfig("bobos", 7700, env);
    saveConfig(config, env);
    expect(resolveApiTarget("bobos", env)).toEqual({ url: "http://127.0.0.1:7700", token: config.api_token });
    env.BOBOS_API_URL = "http://h:1/";
    env.BOBOS_API_TOKEN = "t";
    expect(resolveApiTarget("bobos", env)).toEqual({ url: "http://h:1", token: "t" });
  });

  it("validates project names", () => {
    expect(validateProject("bobos-cli-test")).toBe("bobos-cli-test");
    expect(() => validateProject("Bad Name")).toThrow(/Invalid project/);
  });
});
