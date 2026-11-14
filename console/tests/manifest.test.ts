import { describe, expect, it } from "vitest";
import YAML from "yaml";
import type { Definition } from "../src/lib/api";
import { environmentYaml, parseEnvironmentYaml } from "../src/lib/environment";
import { ManifestError, NEW_AGENT, buildPayload, headerFromDefinition, manifestFromDefinition, parseFrontmatter, sourceFromDefinition } from "../src/lib/manifest";

const definition: Definition = {
  name: "pr-reviewer",
  description: "Reviews pull requests.",
  instructions: "You review code.\n\nReport at most five findings.",
  groups: ["read", "execute", "skill", "subagent"],
  mode: null,
  skills: ["review-checklist"],
  subagents: ["test-runner"],
  mcp_servers: { github: { url: "https://mcp.example.com/github", headers: { Authorization: "Bearer ${GITHUB_TOKEN}" } } },
  hooks: { PreToolUse: [{ matcher: "execute_command", command: "./hooks/check-command.sh" }] },
  approval: "ask",
  max_turns: 50,
  max_cost: 20,
  secrets: ["GITHUB_TOKEN"],
  files: {
    "agents/test-runner.md": "---\nname: test-runner\n---\nRun tests.",
    "hooks/check-command.sh": "#!/bin/sh\nexit 0\n",
    "modes.yaml": "customModes: []\n",
    "rules/style.md": "Be short.",
    "skills/review-checklist/SKILL.md": "# checklist",
  },
};

describe("parseFrontmatter", () => {
  it("splits the header and trims the body, as the CLI does", () => {
    const { header, body } = parseFrontmatter("﻿---\nname: a\ngroups: [read]\n---\n\n  Hello\n\n");
    expect(header).toEqual({ name: "a", groups: ["read"] });
    expect(body).toBe("Hello");
  });

  it("refuses text without a header, and a header that is not a mapping", () => {
    expect(() => parseFrontmatter("no header")).toThrow(ManifestError);
    expect(() => parseFrontmatter("---\n- a\n---\nx")).toThrow(/mapping/);
    expect(() => parseFrontmatter("---\nname: [\n---\nx")).toThrow(/invalid YAML/);
  });
});

describe("buildPayload", () => {
  it("makes the apply payload from agent.md and the files", () => {
    const p = buildPayload(NEW_AGENT, { "./rules/a.md": "rule", "agent.md": "ignored" });
    expect(p.manifest.name).toBe("my-agent");
    expect(p.instructions).toMatch(/^You are a helpful assistant/);
    expect(p.files).toEqual({ "rules/a.md": "rule" });
  });

  it("needs a name and refuses paths outside the folder or twice", () => {
    expect(() => buildPayload("---\ndescription: x\n---\nhi", {})).toThrow(/name/);
    expect(() => buildPayload("---\nname: a\n---\nhi", { "../x": "" })).toThrow(/outside/);
    expect(() => buildPayload("---\nname: a\n---\nhi", { "a/b": "", "./a/b": "" })).toThrow(/Two files/);
  });
});

describe("manifest from a stored definition", () => {
  it("rebuilds the header with the paths that compile to the same skills, subagents and modes", () => {
    expect(headerFromDefinition(definition)).toEqual({
      name: "pr-reviewer",
      description: "Reviews pull requests.",
      groups: ["read", "execute", "skill", "subagent"],
      skills: ["./skills/review-checklist"],
      subagents: ["./agents/test-runner.md"],
      modes: "./modes.yaml",
      mcp_servers: definition.mcp_servers,
      hooks: definition.hooks,
      approval: "ask",
      limits: { max_turns: 50, max_cost: 20 },
      secrets: ["GITHUB_TOKEN"],
    });
  });

  it("round-trips: the rebuilt agent.md and files give back the same payload", () => {
    const { agentMd, files } = sourceFromDefinition(definition);
    const payload = buildPayload(agentMd, files);
    expect(payload.manifest).toEqual(headerFromDefinition(definition));
    expect(payload.instructions).toBe(definition.instructions);
    expect(payload.files).toEqual(definition.files);
  });

  it("leaves out empty parts", () => {
    const minimal: Definition = { ...definition, description: "", groups: null, skills: [], subagents: [], mcp_servers: {}, hooks: {}, max_turns: null, max_cost: null, secrets: [], files: {} };
    const text = manifestFromDefinition(minimal);
    expect(parseFrontmatter(text).header).toEqual({ name: "pr-reviewer", approval: "ask" });
    expect(text.endsWith("Report at most five findings.\n")).toBe(true);
  });
});

describe("environment YAML", () => {
  it("rebuilds the spec without the built image, and with a chosen base image only", () => {
    const env = {
      name: "py", description: "Python", image: "bobos-env-py:abc", base_image: "bobos-sandbox:0.1.0",
      packages: { apt: ["python3"], pip: [], npm: [] }, env: { A: "1" }, secrets: [], network: { mode: "open" as const, allow: [] },
      status: "ready" as const,
    };
    expect(YAML.parse(environmentYaml(env, "bobos-sandbox:0.1.0"))).toEqual({
      name: "py", description: "Python", packages: { apt: ["python3"] }, env: { A: "1" }, network: { mode: "open" },
    });
    expect(YAML.parse(environmentYaml({ ...env, base_image: "ubuntu:24.04" }, "bobos-sandbox:0.1.0")).image).toBe("ubuntu:24.04");
  });

  it("parses and checks environment YAML", () => {
    expect(parseEnvironmentYaml("name: a\nnetwork: {mode: open}")).toEqual({ name: "a", network: { mode: "open" } });
    expect(() => parseEnvironmentYaml("- a")).toThrow(/mapping/);
    expect(() => parseEnvironmentYaml("description: x")).toThrow(/name/);
  });
});
