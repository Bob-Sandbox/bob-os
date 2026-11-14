/**
 * The numbers and lists of the Home page, from the same API results as the other pages
 * (sessions, agents, environments, secrets). Pure functions, so they can be tested.
 */

import type { AgentSummary, Environment, PendingApproval, Secret, Session } from "./api";
import { dayKey, summarize, type UsageRow } from "./usage";

const cost = (s: Session) => (typeof s.usage?.total_cost === "number" ? s.usage.total_cost : 0);
const time = (iso: string | null | undefined) => (iso ? Date.parse(iso) || 0 : 0);

export type Attention =
  | { kind: "approval"; session: Session; approval: PendingApproval }
  | { kind: "failed"; session: Session }
  | { kind: "limit"; session: Session }
  | { kind: "no-key" }
  | { kind: "build-failed"; environment: Environment };

/**
 * What needs a person now, most urgent first: approvals (oldest first, they block a turn),
 * then a missing BOB_API_KEY, failed environment builds, and sessions that stopped on an error
 * or a limit (newest first). Ended sessions and archived environments never need anyone.
 */
export function needsYou(sessions: Session[], environments: Environment[], secrets: Secret[] | undefined): Attention[] {
  const live = sessions.filter((s) => s.state !== "ended");
  const approvals: Attention[] = live
    .filter((s) => s.state === "idle" && s.reason === "awaiting_approval")
    .sort((a, b) => time(a.updated_at) - time(b.updated_at))
    .flatMap((s) => (s.pending_approvals.length ? s.pending_approvals : [{ id: "", tool: "", input: null }]).map((approval) => ({ kind: "approval" as const, session: s, approval })));
  const out: Attention[] = [...approvals];
  if (secrets && !secrets.some((s) => s.name === "BOB_API_KEY")) out.push({ kind: "no-key" });
  for (const e of environments) if (!e.archived && e.status === "failed") out.push({ kind: "build-failed", environment: e });
  const stopped = live
    .filter((s) => s.state === "idle" && (s.reason === "error" || s.reason === "limit"))
    .sort((a, b) => time(b.updated_at) - time(a.updated_at));
  for (const s of stopped) out.push({ kind: s.reason === "error" ? "failed" : "limit", session: s });
  return out;
}

export interface KeyNumbers {
  running: number;
  sessionsToday: number;
  costToday: number;
  cost7d: number;
  agents: number;
  environments: number;
  environmentsReady: number;
  /** The last `days` days, oldest first. */
  byDay: UsageRow[];
}

export function keyNumbers(sessions: Session[], agents: AgentSummary[], environments: Environment[], days = 14, now: Date = new Date()): KeyNumbers {
  const byDay = summarize(sessions, days, now).byDay;
  const today = byDay[byDay.length - 1];
  const last7 = byDay.slice(-7);
  const envs = environments.filter((e) => !e.archived);
  return {
    running: sessions.filter((s) => s.state === "running").length,
    sessionsToday: today?.sessions ?? 0,
    costToday: today?.cost ?? 0,
    cost7d: last7.reduce((sum, d) => sum + d.cost, 0),
    agents: agents.filter((a) => !a.archived).length,
    environments: envs.length,
    environmentsReady: envs.filter((e) => e.status === "ready").length,
    byDay,
  };
}

/** The sessions that changed last, newest first. */
export function latestSessions(sessions: Session[], n = 8): Session[] {
  return [...sessions].sort((a, b) => time(b.updated_at) - time(a.updated_at)).slice(0, n);
}

export interface AgentGlance {
  agent: AgentSummary;
  sessions: number;
  cost: number;
  lastRun: string | null;
}

/**
 * The agents that are not archived, with their session count, cost and last run, the most
 * recently run first (agents that never ran last, by name).
 */
export function agentsAtAGlance(agents: AgentSummary[], sessions: Session[]): AgentGlance[] {
  const by = new Map<string, AgentGlance>();
  for (const a of agents) if (!a.archived) by.set(a.id, { agent: a, sessions: 0, cost: 0, lastRun: null });
  for (const s of sessions) {
    const g = by.get(s.agent);
    if (!g) continue;
    g.sessions += 1;
    g.cost += cost(s);
    if (time(s.created_at) > time(g.lastRun)) g.lastRun = s.created_at;
  }
  return [...by.values()].sort((a, b) => time(b.lastRun) - time(a.lastRun) || a.agent.id.localeCompare(b.agent.id));
}

/** Morning, afternoon or evening, by the local hour. */
export function greeting(now: Date = new Date()): string {
  const h = now.getHours();
  if (h < 5) return "Good evening";
  if (h < 12) return "Good morning";
  if (h < 18) return "Good afternoon";
  return "Good evening";
}

/** First run: nothing to show yet, so the page becomes a guide. */
export function isFirstRun(agents: AgentSummary[], sessions: Session[]): boolean {
  return agents.filter((a) => !a.archived).length === 0 && sessions.length === 0;
}

/** A one-line preview of an approval: the command, the path, or the input as JSON. */
export function approvalPreview(input: unknown): string {
  if (input == null) return "";
  if (typeof input === "string") return input;
  if (typeof input !== "object") return String(input);
  const o = input as Record<string, unknown>;
  for (const k of ["command", "path", "file_path", "url", "query"]) if (typeof o[k] === "string" && o[k]) return o[k] as string;
  return JSON.stringify(input);
}

export { dayKey };
