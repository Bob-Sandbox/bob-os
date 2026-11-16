import { describe, expect, it } from "vitest";
import { agentBody, agentChecks, agentFieldOf, agentText, modeChoices, withKey, withLimit } from "../src/lib/agentForm";
import { envFieldOf, environmentChecks, parseEnvironmentYaml, specYaml, withNetwork, withPackages, withSpecKey } from "../src/lib/environment";
import { agentExamples, environmentExamples } from "../src/lib/examples";
import { buildPayload, sourceFromDefinition } from "../src/lib/manifest";
import type { Definition } from "../src/lib/api";

describe("the bundled examples", () => {
  it("has the starter and each agent folder of examples/", () => {
    const ids = agentExamples().map((x) => x.id);
    expect(ids[0]).toBe("starter");
    expect(ids).toEqual(expect.arrayContaining(["hello", "pr-reviewer", "app-builder"]));
    expect(ids).not.toContain("scheduled");
  });

  it("reads an agent folder as bobos apply does: the files the header names", () => {
    const pr = agentExamples().find((x) => x.id === "pr-reviewer")!;
    expect(Object.keys(pr.files).sort()).toEqual([
      "agent.md", "agents/test-runner.md", "hooks/check-command.sh", "rules/style.md", "skills/review-checklist/SKILL.md",
    ]);
    expect(pr.payload.manifest.name).toBe("pr-reviewer");
  });

  it("has the starter and each environment file of examples/environments", () => {
    const envs = environmentExamples();
    expect(envs.map((x) => x.id)).toEqual(expect.arrayContaining(["starter", "python-dev", "node-gh"]));
    expect(envs.find((x) => x.id === "python-dev")!.spec).toMatchObject({ packages: { pip: ["pytest", "ruff"] } });
  });
});

describe("the agent form and agent.md", () => {
  it("makes the same payload from agent.md that it was made from, for every example", () => {
    for (const x of agentExamples()) {
      const again = buildPayload(agentText(x.payload), x.payload.files);
      expect(agentBody(again), x.id).toEqual(agentBody(x.payload));
    }
  });

  it("keeps a stored agent the same through the form: an edit with no change sends the same payload", () => {
    const d: Definition = {
      name: "pr-reviewer", description: "Reviews.", instructions: "You review.", groups: null, mode: null,
      skills: ["review-checklist"], subagents: [], mcp_servers: {}, hooks: {}, approval: "ask", max_turns: 5, max_cost: null,
      secrets: [], files: { "skills/review-checklist/SKILL.md": "# list" },
    };
    const src = sourceFromDefinition(d);
    const loaded = buildPayload(src.agentMd, src.files);
    expect(buildPayload(agentText(loaded), loaded.files)).toEqual(loaded);
    expect(loaded.manifest.groups).toBeUndefined(); // all groups, not a list of eight
  });

  it("adds a key in the order of the reference and removes it when it is empty", () => {
    const m = withKey({ name: "a", approval: "ask" }, "description", "About a.");
    expect(Object.keys(m)).toEqual(["name", "description", "approval"]);
    expect(withKey(m, "description", undefined)).toEqual({ name: "a", approval: "ask" });
    // A key the form does not know stays where it is.
    expect(Object.keys(withKey({ name: "a", skills: ["./s"] }, "groups", ["read"]))).toEqual(["name", "groups", "skills"]);
  });

  it("sets and removes the limits one by one", () => {
    const m = withLimit({ name: "a" }, "max_turns", 20);
    expect(m).toEqual({ name: "a", limits: { max_turns: 20 } });
    expect(withLimit(m, "max_turns", undefined)).toEqual({ name: "a" });
  });

  it("offers the built-in modes and the slugs of the modes file", () => {
    const p = { manifest: { name: "a", modes: "./modes.yaml" }, instructions: "", files: { "modes.yaml": "customModes:\n  - slug: review\n" } };
    expect(modeChoices(p)).toEqual(["agent", "plan", "ask", "review"]);
  });

  it("puts each server message next to its field", () => {
    // The messages of server/src/bobos_server/manifest.py.
    const cases: [string, string | undefined][] = [
      ["name is required: lowercase letters, digits and dashes, at most 63 characters", "name"],
      ["groups: unknown group 'net'; known groups: read, edit", "groups"],
      ["mode 'code' is not a mode of this agent; valid modes: agent, plan, ask", "mode"],
      ["modes: the file must be Bob's custom_modes.yaml format (a customModes list)", "files"],
      ["skills: './skills/x' has no SKILL.md in files", "files"],
      ["approval must be 'ask' or 'auto'", "approval"],
      ["limits.max_turns must be a positive integer", "max_turns"],
      ["limits.max_cost must be a positive number", "max_cost"],
      ["unknown manifest key: 'limits.max_time'", "limits"],
      ["secrets: 'token' must match [A-Z][A-Z0-9_]*", "secrets"],
      ["mcp_servers must be an object of server name -> definition", "mcp_servers"],
      ["hooks.PreToolUse[0].timeout must be a number of seconds, more than 0 and at most 600", "hooks"],
      ["the manifest body (instructions) is empty and no mode is set", "instructions"],
      ["unknown manifest key: 'model'", undefined],
    ];
    for (const [message, field] of cases) expect(agentFieldOf(message), message).toBe(field);
  });

  it("checks the name and the secret names before it asks the server", () => {
    expect(agentChecks({ manifest: { name: "Bad Name", secrets: ["ok_not"] }, instructions: "", files: {} })).toEqual({
      name: expect.stringMatching(/lowercase/), secrets: expect.stringMatching(/ok_not/),
    });
    expect(agentChecks({ manifest: { name: "" }, instructions: "", files: {} })).toEqual({});
  });
});

describe("the environment form and its YAML", () => {
  it("makes the same spec from the YAML that it was made from, for every example", () => {
    for (const x of environmentExamples()) expect(parseEnvironmentYaml(specYaml(x.spec)), x.id).toEqual(x.spec);
  });

  it("removes an empty key and an empty package list", () => {
    let s = withPackages({ name: "e" }, "pip", ["pytest"]);
    expect(s).toEqual({ name: "e", packages: { pip: ["pytest"] } });
    s = withPackages(s, "pip", []);
    expect(s).toEqual({ name: "e" });
    expect(withSpecKey({ name: "e", description: "x" }, "description", "")).toEqual({ name: "e" });
  });

  it("writes the allow list only for a restricted network", () => {
    expect(withNetwork({ name: "e" }, "restricted", ["pypi.org"])).toEqual({ name: "e", network: { mode: "restricted", allow: ["pypi.org"] } });
    expect(withNetwork({ name: "e" }, "open", ["pypi.org"])).toEqual({ name: "e", network: { mode: "open" } });
  });

  it("puts each server message next to its field", () => {
    // The messages of server/src/bobos_server/environments.py.
    const cases: [string, string | undefined][] = [
      ["name is required: lowercase letters, digits and dashes", "name"],
      ["image must be an image reference such as registry/name:tag", "image"],
      ["image: the registry evil.io is not allowed here (BOBOS_ENV_REGISTRIES: ghcr.io)", "image"],
      ["packages.pip must be a list of package names", "packages.pip"],
      ["packages.npm: 'github:a/b' installs from a URL, a repository or a path; only index packages", "packages.npm"],
      ["unknown environment key: 'packages.cargo'", "packages"],
      ["env may not set BOBOS_X: names that start with BOBOS_ or LD_, and BOB_API_KEY, are reserved", "env"],
      ["secrets must be a list of names matching [A-Z][A-Z0-9_]*", "secrets"],
      ["network: Invalid allow entry 'x y': use host, host:port, a CIDR or cidr:port", "network"],
      ["unknown environment key: 'size'", undefined],
    ];
    for (const [message, field] of cases) expect(envFieldOf(message), message).toBe(field);
  });

  it("checks the name, the variable names and the secret names before it asks the server", () => {
    expect(environmentChecks({ name: "Bad", env: { "1X": "a" }, secrets: ["low"] })).toEqual({
      name: expect.any(String), env: expect.stringMatching(/1X/), secrets: expect.stringMatching(/low/),
    });
  });
});
