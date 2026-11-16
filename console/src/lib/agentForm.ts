/**
 * The agent form: it edits the apply payload (`manifest`, `instructions`, `files`) directly, so
 * keys that the form does not show (skills, subagents, modes, unknown keys) pass through, and
 * the form and agent.md are two views of the same agent.
 */

import YAML from "yaml";
import type { AgentPayload } from "./api";
import { MANIFEST } from "./manifest";

/** The tool groups of a Bob mode, with what each one allows (manifest.GROUPS on the server). */
export const GROUPS: { id: string; hint: string }[] = [
  { id: "read", hint: "Read files" },
  { id: "edit", hint: "Change files" },
  { id: "execute", hint: "Run commands" },
  { id: "mcp", hint: "Use MCP servers" },
  { id: "skill", hint: "Use skills" },
  { id: "todo", hint: "Keep a to-do list" },
  { id: "subagent", hint: "Start subagents" },
  { id: "mode", hint: "Switch modes" },
];

/** Bob Shell's built-in modes. */
export const BUILTIN_MODES = ["agent", "plan", "ask"];

/** The header keys in the order of the reference; a key that the form adds goes in this order. */
const KEY_ORDER = ["name", "description", "groups", "mode", "skills", "subagents", "modes", "mcp_servers", "hooks", "approval", "limits", "secrets"];

const NAME = /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$/;
const SECRET = /^[A-Z][A-Z0-9_]*$/;

export const blankAgent = (): AgentPayload => ({ manifest: { name: "" }, instructions: "", files: {} });

/** The header with `key` set, or without it when `value` is undefined. A new key goes in reference order. */
export function withKey(m: Record<string, unknown>, key: string, value: unknown): Record<string, unknown> {
  if (value === undefined) {
    const { [key]: _gone, ...rest } = m;
    void _gone;
    return rest;
  }
  if (key in m) return { ...m, [key]: value };
  const at = KEY_ORDER.indexOf(key);
  const out: Record<string, unknown> = {};
  let placed = false;
  for (const [k, v] of Object.entries(m)) {
    if (!placed && KEY_ORDER.indexOf(k) > at) {
      out[key] = value;
      placed = true;
    }
    out[k] = v;
  }
  if (!placed) out[key] = value;
  return out;
}

/** The limits header with one limit set or removed; undefined when no limit is left. */
export function withLimit(m: Record<string, unknown>, key: "max_turns" | "max_cost", value: unknown): Record<string, unknown> {
  const limits = m.limits && typeof m.limits === "object" && !Array.isArray(m.limits) ? (m.limits as Record<string, unknown>) : {};
  const next = withKey(limits, key, value);
  return withKey(m, "limits", Object.keys(next).length ? next : undefined);
}

export const asList = (v: unknown): string[] => (Array.isArray(v) ? v.map(String) : []);
export const asText = (v: unknown): string => (typeof v === "string" ? v : v == null ? "" : String(v));
export const limitOf = (m: Record<string, unknown>, key: string): unknown =>
  m.limits && typeof m.limits === "object" ? (m.limits as Record<string, unknown>)[key] : undefined;

/** agent.md for the payload: the YAML header and the instructions. */
export function agentText(p: AgentPayload): string {
  const header = YAML.stringify(p.manifest, { lineWidth: 0 }).trimEnd();
  const body = p.instructions.trim();
  return `---\n${header}\n---\n${body ? `\n${body}\n` : ""}`;
}

/** The files of the File view: agent.md and the agent's other files. */
export const agentFileMap = (p: AgentPayload): Record<string, string> => ({ [MANIFEST]: agentText(p), ...p.files });

/** The payload to send: the instructions trimmed, as `bobos apply` reads them. */
export const agentBody = (p: AgentPayload): AgentPayload => ({ ...p, instructions: p.instructions.trim() });

/** Whether the agent can start without instructions: a start mode is set. */
export const hasMode = (p: AgentPayload) => typeof p.manifest.mode === "string" && !!p.manifest.mode;

/** The modes the agent can start in: built-in modes and the slugs of its modes file. */
export function modeChoices(p: AgentPayload): string[] {
  const path = asText(p.manifest.modes).replace(/^\.\//, "");
  const slugs: string[] = [];
  if (path && p.files[path]) {
    try {
      const parsed = YAML.parse(p.files[path]) as { customModes?: { slug?: unknown }[] } | null;
      for (const m of parsed?.customModes ?? []) if (typeof m?.slug === "string") slugs.push(m.slug);
    } catch {
      // The server reports a modes file that does not parse.
    }
  }
  return [...new Set([...BUILTIN_MODES, ...slugs])];
}

export type AgentField =
  | "name" | "description" | "instructions" | "groups" | "mode" | "approval"
  | "max_turns" | "max_cost" | "limits" | "secrets" | "mcp_servers" | "hooks" | "files";

/** The server's messages (manifest.py) start with the key they are about. */
const AGENT_FIELDS: [RegExp, AgentField][] = [
  [/^name\b/, "name"],
  [/^description\b/, "description"],
  [/^instructions\b|^the manifest body/, "instructions"],
  [/^groups\b/, "groups"],
  [/^(skills|subagents|modes|files)\b/, "files"],
  [/^mode\b/, "mode"],
  [/^approval\b/, "approval"],
  [/^limits\.max_turns\b/, "max_turns"],
  [/^limits\.max_cost\b/, "max_cost"],
  [/^limits\b|^unknown manifest key: 'limits\./, "limits"],
  [/^secrets\b/, "secrets"],
  [/^mcp_servers\b/, "mcp_servers"],
  [/^hooks\b|^unknown manifest key: 'hooks\./, "hooks"],
];

/** The field a server message is about, or undefined when the form has no field for it. */
export function agentFieldOf(message: string): AgentField | undefined {
  return AGENT_FIELDS.find(([re]) => re.test(message))?.[1];
}

/** The checks the form makes before it asks the server: the server makes them again. */
export function agentChecks(p: AgentPayload): Partial<Record<AgentField, string>> {
  const out: Partial<Record<AgentField, string>> = {};
  const name = asText(p.manifest.name).trim();
  if (name && !NAME.test(name)) out.name = "Use 1 to 63 lowercase letters, digits and dashes. Start and end with a letter or a digit.";
  const bad = asList(p.manifest.secrets).find((s) => !SECRET.test(s));
  if (bad) out.secrets = `${bad} is not a secret name: use capital letters, digits and _, and start with a letter.`;
  return out;
}

export const validName = (p: AgentPayload) => NAME.test(asText(p.manifest.name));
