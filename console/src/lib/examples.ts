/**
 * The repository's examples (`examples/`), bundled into the console as starting points for a
 * new agent or environment. Each agent example is read as `bobos apply` reads a folder.
 */

import type { AgentPayload } from "./api";
import { Tree, loadAgent, loadEnvironment, type FileTree } from "./folder";
import { MANIFEST, NEW_AGENT, buildPayload } from "./manifest";
import { NEW_ENVIRONMENT, parseEnvironmentYaml } from "./environment";

// The agent folders (examples/<name>/...) and the environment files. Not examples/scheduled,
// which holds deployments.
const agentFiles = import.meta.glob<string>(
  ["../../../examples/*/agent.md", "../../../examples/*/{skills,agents,rules,hooks}/**/*", "../../../examples/*/*.yaml"],
  { query: "?raw", import: "default", eager: true },
);
const environmentFiles = import.meta.glob<string>("../../../examples/environments/*.{yaml,yml}", { query: "?raw", import: "default", eager: true });

export interface AgentExample {
  /** The example's folder name, or "starter". */
  id: string;
  description: string;
  /** agent.md as written, and the other files the agent sends. */
  files: Record<string, string>;
  payload: AgentPayload;
}

export interface EnvironmentExample {
  id: string;
  description: string;
  text: string;
  spec: Record<string, unknown>;
}

const PREFIX = "../../../examples/";

function starterAgent(): AgentExample {
  const payload = buildPayload(NEW_AGENT, {});
  return { id: "starter", description: "A short agent.md to fill in.", files: { [MANIFEST]: NEW_AGENT }, payload };
}

/** The agent examples: the starter first, then each folder of examples/ with an agent.md. */
export function agentExamples(raw: Record<string, string> = agentFiles): AgentExample[] {
  const tree: FileTree = new Map();
  for (const [path, text] of Object.entries(raw)) tree.set(path.slice(PREFIX.length), new TextEncoder().encode(text));
  const dirs = [...tree.keys()].filter((p) => /^[^/]+\/agent\.md$/.test(p)).map((p) => p.split("/")[0]).sort();
  const t = new Tree(tree);
  return [starterAgent(), ...dirs.map((dir) => {
    const loaded = loadAgent(t, dir);
    const files = { [MANIFEST]: t.readText(loaded.manifestPath, loaded.manifestPath), ...loaded.payload.files };
    return { id: dir, description: String(loaded.payload.manifest.description ?? ""), files, payload: loaded.payload };
  })];
}

/** The environment examples: the starter first, then each file of examples/environments/. */
export function environmentExamples(raw: Record<string, string> = environmentFiles): EnvironmentExample[] {
  const tree: FileTree = new Map(Object.entries(raw).map(([p, text]) => [p.slice(PREFIX.length), new TextEncoder().encode(text)]));
  const t = new Tree(tree);
  const starter = { id: "starter", description: "A short environment file to fill in.", text: NEW_ENVIRONMENT, spec: parseEnvironmentYaml(NEW_ENVIRONMENT) };
  return [starter, ...[...tree.keys()].sort().map((path) => {
    const loaded = loadEnvironment(t, path);
    return { id: loaded.name, description: String(loaded.payload.description ?? ""), text: t.readText(path, path), spec: loaded.payload };
  })];
}
