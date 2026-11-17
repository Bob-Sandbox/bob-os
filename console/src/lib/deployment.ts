/** The new-deployment form: its checks, its presets, its time zones and its apply body. */

import type { Deployment, MemoryAttachment, NewDeployment } from "./api";
import { DEFAULT_PUSH, PUSH_RULES, type PushRule } from "./git";
import { attachmentsBody } from "./memory";

/** The server's rule for a deployment name (`manifest.NAME`). */
const NAME = /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$/;

/** Why the name is not valid, or undefined when it is (or is still empty). */
export function nameError(name: string): string | undefined {
  if (!name || NAME.test(name)) return undefined;
  return "Use 1 to 63 lowercase letters, digits and dashes. Start and end with a letter or a digit.";
}

export const CRON_PRESETS: { label: string; cron: string }[] = [
  { label: "Every hour", cron: "0 * * * *" },
  { label: "Every day 09:00", cron: "0 9 * * *" },
  { label: "Weekdays 09:00", cron: "0 9 * * 1-5" },
  { label: "Mondays 09:00", cron: "0 9 * * 1" },
];

/** The browser's time zone, or UTC. */
export function browserZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

/** The offset of a zone at a moment, such as "UTC−6", "UTC+5:30" or "UTC". */
export function utcOffset(zone: string, at: Date = new Date()): string {
  try {
    const part = new Intl.DateTimeFormat("en-US", { timeZone: zone, timeZoneName: "shortOffset" })
      .formatToParts(at).find((p) => p.type === "timeZoneName")?.value ?? "";
    const m = part.match(/^GMT([+-])(\d{1,2})(?::(\d{2}))?$/);
    if (!m || (Number(m[2]) === 0 && !m[3])) return "UTC";
    return `UTC${m[1] === "-" ? "−" : "+"}${Number(m[2])}${m[3] ? `:${m[3]}` : ""}`;
  } catch {
    return "";
  }
}

/**
 * The IANA zones of the browser, sorted by name. UTC and `current` (the browser's zone, which
 * can be an alias that the list leaves out) are always in it.
 */
export function timeZones(current: string = browserZone()): string[] {
  let zones: string[] = [];
  try {
    zones = (Intl as unknown as { supportedValuesOf?: (k: string) => string[] }).supportedValuesOf?.("timeZone") ?? [];
  } catch {
    zones = [];
  }
  return [...new Set([...zones, "UTC", current])].sort();
}

export interface DeploymentForm {
  name: string;
  cron: string;
  agent: string;
  environment: string;
  message: string;
  description: string;
  timezone: string;
  /** "" for the latest version. */
  agentVersion: string;
  repo: string;
  ref: string;
  push: PushRule;
  /** JSON text of an object, or "" for none. */
  context: string;
  /** The memory stores each run attaches, with their instructions from a deployment file. */
  memoryStores: MemoryAttachment[];
}

export const emptyForm = (timezone: string = browserZone()): DeploymentForm => ({
  name: "", cron: "", agent: "", environment: "default", message: "", description: "", timezone,
  agentVersion: "", repo: "", ref: "", push: DEFAULT_PUSH, context: "", memoryStores: [],
});

/** The context as an object, or undefined when the text is blank or not a JSON object. */
function parseContext(text: string): Record<string, unknown> | undefined {
  try {
    const value: unknown = JSON.parse(text);
    return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : undefined;
  } catch {
    return undefined;
  }
}

/** Why the context text is not valid, or undefined when it is (or is blank). */
export function contextError(text: string): string | undefined {
  if (!text.trim() || parseContext(text)) return undefined;
  try {
    JSON.parse(text);
  } catch (e) {
    return `Not valid JSON: ${e instanceof Error ? e.message : String(e)}`;
  }
  return "The context must be a JSON object, such as {\"key\": \"value\"}.";
}

/** The context text, indented; the text as it is when it is not a valid object. */
export function formatContext(text: string): string {
  const value = parseContext(text);
  return value ? JSON.stringify(value, null, 2) : text;
}

/** The form of an existing deployment, for an edit. It keeps the pinned agent version. */
export function formOf(d: Deployment): DeploymentForm {
  const push = PUSH_RULES.find((r) => r.id === d.repository?.push)?.id ?? DEFAULT_PUSH;
  return {
    name: d.name, cron: d.schedule.cron ?? "", agent: d.agent, environment: d.environment, message: d.message,
    description: d.description, timezone: d.schedule.timezone, agentVersion: String(d.agent_version),
    repo: d.repository?.url ?? "", ref: d.repository?.ref ?? "", push,
    context: d.context ? JSON.stringify(d.context, null, 2) : "",
    memoryStores: (d.memory_stores ?? []).map((m) => ({ store: m.store, access: m.access, instructions: m.instructions ?? null })),
  };
}

/**
 * The body of `POST /v1/deployments/apply`. Empty optional fields, and a context that is not
 * valid, are left out. An empty cron is a deployment without a schedule: `schedule: null`, or
 * `{cron: null, timezone}` when the time zone is not the server's default, UTC. So an edit of
 * another field keeps the time zone, and changes nothing in the schedule.
 */
export function deploymentBody(f: DeploymentForm): NewDeployment {
  const cron = f.cron.trim();
  const body: NewDeployment = {
    name: f.name.trim(), agent: f.agent, message: f.message.trim(),
    schedule: cron ? { cron, timezone: f.timezone } : f.timezone && f.timezone !== "UTC" ? { cron: null, timezone: f.timezone } : null,
  };
  if (f.description.trim()) body.description = f.description.trim();
  if (f.environment && f.environment !== "default") body.environment = f.environment;
  if (f.agentVersion) body.agent_version = Number(f.agentVersion);
  const url = f.repo.trim();
  if (url) {
    const ref = f.ref.trim();
    body.repository = { url, ...(ref ? { ref } : {}), push: f.push };
  }
  const context = parseContext(f.context);
  if (context && Object.keys(context).length) body.context = context;
  const memory = attachmentsBody(f.memoryStores);
  if (memory) body.memory_stores = memory;
  return body;
}

/** The stand-in name of a preview while the name is empty or not valid. */
export const PREVIEW_NAME = "preview";

/**
 * The body of the dry run that previews the schedule. The server checks the name and the
 * message before the schedule, so a blank or bad name and a blank message get stand-ins:
 * the preview then reports on the schedule, the agent and the environment. `named` says
 * whether the name is the user's, so that an "update" answer means the name is taken.
 */
export function previewBody(f: DeploymentForm): { body: NewDeployment; named: boolean } {
  const body = deploymentBody(f);
  const named = !!body.name && !nameError(body.name);
  if (!named) body.name = PREVIEW_NAME;
  if (!body.message) body.message = "Preview.";
  return { body, named };
}

/** Whether the form differs from an empty one (the time zone and push rule do not count). */
export function isDirty(f: DeploymentForm): boolean {
  return !!(f.name.trim() || f.cron.trim() || f.message.trim() || f.description.trim() || f.repo.trim() || f.ref.trim() || f.context.trim() || f.memoryStores.length);
}
