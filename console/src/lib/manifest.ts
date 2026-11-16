/**
 * The agent manifest (`agent.md`) in the console: parse it into the apply payload, the same one
 * `bobos apply` sends, and rebuild it from a stored definition so that an agent can be edited
 * and applied again. The server stores only the compiled definition; the rebuilt manifest
 * compiles to the same definition.
 */

import YAML from "yaml";
import type { AgentPayload, Definition } from "./api";

export const MANIFEST = "agent.md";

export class ManifestError extends Error {}

/** Split Markdown with a YAML header into the header and the body (as the CLI does). */
export function parseFrontmatter(text: string, source = "agent.md"): { header: Record<string, unknown>; body: string } {
  const src = text.replace(/^﻿/, "");
  const m = /^---[ \t]*\r?\n([\s\S]*?)\r?\n---[ \t]*(?:\r?\n|$)/.exec(src);
  if (!m) throw new ManifestError(`${source} has no YAML header. It must start with a line "---" and the header must end with "---".`);
  let header: unknown;
  try {
    header = YAML.parse(m[1]);
  } catch (err) {
    throw new ManifestError(`${source} has an invalid YAML header: ${(err as Error).message}`);
  }
  if (header === null || header === undefined) header = {};
  if (typeof header !== "object" || Array.isArray(header)) {
    throw new ManifestError(`The YAML header of ${source} must be a mapping of keys to values.`);
  }
  return { header: header as Record<string, unknown>, body: src.slice(m[0].length).trim() };
}

function cleanPath(path: string): string {
  const parts: string[] = [];
  for (const part of path.trim().replace(/\\/g, "/").split("/")) {
    if (part === "" || part === ".") continue;
    if (part === "..") {
      if (!parts.length) throw new ManifestError(`The path "${path}" points outside the agent folder.`);
      parts.pop();
    } else parts.push(part);
  }
  if (!parts.length) throw new ManifestError(`The path "${path}" is empty.`);
  return parts.join("/");
}

/**
 * The apply payload from the editor: the text of agent.md and the other files of the agent
 * folder. Every file is sent, as `bobos apply` sends the whole folder; the server keeps the
 * files that the manifest does not name (rules/, hooks/). Without `requireName`, a header with
 * no name passes, for the form to ask for it.
 */
export function buildPayload(agentMd: string, files: Record<string, string>, requireName = true): AgentPayload {
  const { header, body } = parseFrontmatter(agentMd);
  if (requireName && (typeof header.name !== "string" || header.name === "")) throw new ManifestError('agent.md needs a "name" in its YAML header.');
  const out: Record<string, string> = {};
  for (const [path, text] of Object.entries(files)) {
    const clean = cleanPath(path);
    if (clean === MANIFEST) continue;
    if (clean in out) throw new ManifestError(`Two files have the path "${clean}".`);
    out[clean] = text;
  }
  return { manifest: header, instructions: body, files: out };
}

/** The manifest header that compiles to `definition`. */
export function headerFromDefinition(d: Definition): Record<string, unknown> {
  const h: Record<string, unknown> = { name: d.name };
  if (d.description) h.description = d.description;
  if (d.groups) h.groups = d.groups;
  if (d.mode) h.mode = d.mode;
  if (d.skills?.length) h.skills = d.skills.map((s) => `./skills/${s}`);
  if (d.subagents?.length) h.subagents = d.subagents.map((s) => `./agents/${s}.md`);
  if (d.files && "modes.yaml" in d.files) h.modes = "./modes.yaml";
  if (d.mcp_servers && Object.keys(d.mcp_servers).length) h.mcp_servers = d.mcp_servers;
  if (d.hooks && Object.keys(d.hooks).length) h.hooks = d.hooks;
  h.approval = d.approval || "ask";
  const limits: Record<string, number> = {};
  if (d.max_turns != null) limits.max_turns = d.max_turns;
  if (d.max_cost != null) limits.max_cost = d.max_cost;
  if (Object.keys(limits).length) h.limits = limits;
  if (d.secrets?.length) h.secrets = d.secrets;
  return h;
}

/** The text of agent.md for a stored definition: the YAML header and the instructions. */
export function manifestFromDefinition(d: Definition): string {
  const header = YAML.stringify(headerFromDefinition(d), { lineWidth: 0 }).trimEnd();
  const body = (d.instructions || "").trim();
  return `---\n${header}\n---\n${body ? `\n${body}\n` : ""}`;
}

/** The editable source of a stored agent: agent.md and the files of its folder. */
export function sourceFromDefinition(d: Definition): { agentMd: string; files: Record<string, string> } {
  return { agentMd: manifestFromDefinition(d), files: { ...(d.files || {}) } };
}

export const NEW_AGENT = `---
name: my-agent
description: What this agent does, in one sentence.

groups: [read, edit, execute]

approval: ask

limits:
  max_turns: 20
---

You are a helpful assistant. Describe the agent's role and how it works here.
`;

/** A starting file for a path, by kind. */
export function templateFor(path: string): string {
  const p = cleanPath(path);
  const skill = /^skills\/([^/]+)\/SKILL\.md$/.exec(p);
  if (skill) return `---\nname: ${skill[1]}\ndescription: When to use this skill.\n---\n\nThe steps of the skill.\n`;
  const sub = /^agents\/([^/]+)\.md$/.exec(p);
  if (sub) return `---\nname: ${sub[1]}\ndescription: What this subagent does.\n---\n\nThe subagent's instructions.\n`;
  if (p.startsWith("rules/")) return "A rule that is always active.\n";
  if (p.startsWith("hooks/") && p.endsWith(".sh")) return "#!/bin/sh\n# A hook script. Exit 0 to allow.\nexit 0\n";
  return "";
}

export { cleanPath };
