import { existsSync, mkdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import {
  configPath,
  loadConfig,
  localServerName,
  newFernetKey,
  saveConfig,
  stackDir,
  validateName,
} from "../src/lib/config.js";
import { resolveTarget } from "../src/lib/context.js";
import { parseEnv } from "../src/lib/envfile.js";
import { tempHome } from "./helpers.js";

const OLD_DEFAULT = {
  project: "bobos",
  api_url: "http://127.0.0.1:7700",
  api_token: "bobos_oldtoken",
  vault_key: "b2xkLXZhdWx0LWtleS0wMTIzNDU2Nzg5MDEyMzQ1Njc4OTA=",
  db_password: "oldpw",
  engine: "podman",
  version: "0.1.0",
  port: 7700,
};

const mode = (p: string) => statSync(p).mode & 0o777;

describe("config", () => {
  it("saves servers and the current one with mode 0600, and never a vault key", () => {
    const env = { BOBOS_HOME: tempHome() };
    const path = saveConfig({ servers: [{ name: "prod", url: "https://b.example.com", token: "t" }], current: "prod" }, env);
    expect(path).toBe(configPath(env));
    expect(mode(path)).toBe(0o600);
    expect(loadConfig(env)).toEqual({ servers: [{ name: "prod", url: "https://b.example.com", token: "t" }], current: "prod" });
    expect(readFileSync(path, "utf8")).not.toMatch(/vault/);
  });

  it("names local servers after the stack", () => {
    expect(localServerName("bobos")).toBe("local");
    expect(localServerName("dev")).toBe("local-dev");
  });

  it("makes a valid Fernet key", () => {
    const key = newFernetKey();
    expect(key).toMatch(/^[A-Za-z0-9_-]{43}=$/);
    expect(Buffer.from(key, "base64url")).toHaveLength(32);
  });

  it("validates names", () => {
    expect(validateName("bobos-cli-test")).toBe("bobos-cli-test");
    expect(() => validateName("Bad Name")).toThrow(/Invalid stack name/);
  });
});

describe("migration of the pre-0.2 config", () => {
  it("turns the old config.json into the server `local`, moves its secrets into the stack's .env, and keeps a backup", () => {
    const home = tempHome();
    const env = { BOBOS_HOME: home };
    writeFileSync(join(home, "config.json"), JSON.stringify(OLD_DEFAULT), { mode: 0o600 });

    const config = loadConfig(env);
    expect(config).toEqual({ servers: [{ name: "local", url: "http://127.0.0.1:7700", token: "bobos_oldtoken" }], current: "local" });
    expect(readFileSync(join(home, "config.json"), "utf8")).not.toMatch(/vault_key|oldpw/);

    const backup = join(home, "config.json.bak");
    expect(JSON.parse(readFileSync(backup, "utf8"))).toEqual(OLD_DEFAULT);
    expect(mode(backup)).toBe(0o600);

    const envFile = join(stackDir("bobos", env), ".env");
    expect(mode(envFile)).toBe(0o600);
    expect(parseEnv(readFileSync(envFile, "utf8"))).toEqual({
      COMPOSE_PROJECT_NAME: "bobos",
      BOBOS_API_TOKEN: "bobos_oldtoken",
      BOBOS_VAULT_KEY: OLD_DEFAULT.vault_key,
      POSTGRES_PASSWORD: "oldpw",
      BOBOS_PORT: "7700",
    });
    const marker = JSON.parse(readFileSync(join(stackDir("bobos", env), "legacy.json"), "utf8"));
    expect(marker).toMatchObject({ stack: "bobos", engine: "podman", version: "0.1.0" });

    // A second load changes nothing.
    expect(loadConfig(env)).toEqual(config);
  });

  it("turns each old config.<project>.json into `local-<project>` and does not make it current", () => {
    const home = tempHome();
    const env = { BOBOS_HOME: home };
    writeFileSync(join(home, "config.dev.json"), JSON.stringify({ ...OLD_DEFAULT, project: "dev", api_url: "http://127.0.0.1:7711/", api_token: "tdev", port: 7711 }));

    expect(loadConfig(env)).toEqual({ servers: [{ name: "local-dev", url: "http://127.0.0.1:7711", token: "tdev" }] });
    expect(existsSync(join(home, "config.dev.json"))).toBe(false);
    expect(JSON.parse(readFileSync(join(home, "config.dev.json.bak"), "utf8")).api_token).toBe("tdev");
    const e = parseEnv(readFileSync(join(stackDir("dev", env), ".env"), "utf8"));
    expect(e).toMatchObject({ COMPOSE_PROJECT_NAME: "dev", BOBOS_API_TOKEN: "tdev", BOBOS_PORT: "7711" });
  });

  it("migrates an old per-project file next to an already-new config.json, and keeps what is there", () => {
    const home = tempHome();
    const env = { BOBOS_HOME: home };
    saveConfig({ servers: [{ name: "prod", url: "https://b.example.com", token: "p" }], current: "prod" }, env);
    writeFileSync(join(home, "config.dev.json"), JSON.stringify({ ...OLD_DEFAULT, project: "dev", api_url: "http://127.0.0.1:7711", api_token: "tdev" }));
    expect(loadConfig(env)).toEqual({
      servers: [{ name: "prod", url: "https://b.example.com", token: "p" }, { name: "local-dev", url: "http://127.0.0.1:7711", token: "tdev" }],
      current: "prod",
    });
    expect(existsSync(join(home, "config.json.bak"))).toBe(false);
  });

  it("leaves an already-new config alone", () => {
    const home = tempHome();
    const env = { BOBOS_HOME: home };
    saveConfig({ servers: [{ name: "local", url: "http://127.0.0.1:7700", token: "t" }], current: "local" }, env);
    const before = readFileSync(join(home, "config.json"), "utf8");
    loadConfig(env);
    expect(readFileSync(join(home, "config.json"), "utf8")).toBe(before);
    expect(existsSync(join(home, "local"))).toBe(false);
  });

  it("keeps secrets that a newer .env already has", () => {
    const home = tempHome();
    const env = { BOBOS_HOME: home };
    mkdirSync(stackDir("bobos", env), { recursive: true });
    writeFileSync(join(stackDir("bobos", env), ".env"), "BOBOS_VAULT_KEY=newer\n");
    writeFileSync(join(home, "config.json"), JSON.stringify(OLD_DEFAULT));
    loadConfig(env);
    const e = parseEnv(readFileSync(join(stackDir("bobos", env), ".env"), "utf8"));
    expect(e.BOBOS_VAULT_KEY).toBe("newer");
    expect(e.POSTGRES_PASSWORD).toBe("oldpw");
  });
});

describe("resolveTarget", () => {
  const setup = () => {
    const env: Record<string, string> = { BOBOS_HOME: tempHome() };
    saveConfig({
      servers: [
        { name: "local", url: "http://127.0.0.1:7700", token: "tl" },
        { name: "local-dev", url: "http://127.0.0.1:7711", token: "td" },
        { name: "prod", url: "https://b.example.com/", token: "tp" },
        { name: "out", url: "https://o.example.com" },
      ],
      current: "prod",
    }, env);
    return env;
  };

  it("uses the current server, then --stack, then --server and BOBOS_SERVER", () => {
    const env = setup();
    expect(resolveTarget({}, env)).toEqual({ name: "prod", url: "https://b.example.com", token: "tp" });
    expect(resolveTarget({ stack: "dev" }, env).name).toBe("local-dev");
    expect(resolveTarget({ stack: "bobos" }, env).name).toBe("local");
    expect(resolveTarget({ server: "local", stack: "dev" }, env).name).toBe("local");
    expect(resolveTarget({}, { ...env, BOBOS_SERVER: "local-dev" }).token).toBe("td");
  });

  it("lets BOBOS_API_URL and BOBOS_API_TOKEN override everything", () => {
    const env = setup();
    expect(resolveTarget({ server: "local" }, { ...env, BOBOS_API_URL: "http://h:1/", BOBOS_API_TOKEN: "t" })).toEqual({ name: "BOBOS_API_URL", url: "http://h:1", token: "t" });
    expect(resolveTarget({}, { ...env, BOBOS_API_TOKEN: "t" })).toEqual({ name: "prod", url: "https://b.example.com", token: "t" });
  });

  it("explains a missing server, a missing selection and a logout", () => {
    const env = setup();
    expect(() => resolveTarget({ server: "nope" }, env)).toThrow(/bobos login <url> --name nope/);
    expect(() => resolveTarget({ stack: "other" }, env)).toThrow(/bobos local up --stack other/);
    expect(() => resolveTarget({ server: "out" }, env)).toThrow(/logged out of server "out"/);
    expect(() => resolveTarget({}, { BOBOS_HOME: tempHome() })).toThrow(/bobos local up.*bobos login <url>/);
  });
});
