/**
 * Usage totals from the session list (GET /v1/sessions). Each session carries its total cost and
 * its number of turns. A session counts on the day it was created (local time).
 */

import type { Session } from "./api";

export interface UsageRow {
  key: string;
  sessions: number;
  turns: number;
  cost: number;
}

export interface UsageSummary {
  total: UsageRow;
  byAgent: UsageRow[];
  byDay: UsageRow[];
}

const cost = (s: Session) => (typeof s.usage?.total_cost === "number" ? s.usage.total_cost : 0);

export function dayKey(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "unknown";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

function add(map: Map<string, UsageRow>, key: string, s: Session): void {
  const row = map.get(key) ?? { key, sessions: 0, turns: 0, cost: 0 };
  row.sessions += 1;
  row.turns += s.turns || 0;
  row.cost += cost(s);
  map.set(key, row);
}

/**
 * Totals, per agent (most cost first), and per day for the `days` days up to `today`
 * (oldest first, with empty days filled in).
 */
export function summarize(sessions: Session[], days = 14, today: Date = new Date()): UsageSummary {
  const total: UsageRow = { key: "total", sessions: 0, turns: 0, cost: 0 };
  const agents = new Map<string, UsageRow>();
  const perDay = new Map<string, UsageRow>();
  for (const s of sessions) {
    total.sessions += 1;
    total.turns += s.turns || 0;
    total.cost += cost(s);
    add(agents, s.agent, s);
    add(perDay, dayKey(s.created_at), s);
  }
  const byDay: UsageRow[] = [];
  for (let i = days - 1; i >= 0; i--) {
    const d = new Date(today.getFullYear(), today.getMonth(), today.getDate() - i, 12);
    const key = dayKey(d.toISOString());
    byDay.push(perDay.get(key) ?? { key, sessions: 0, turns: 0, cost: 0 });
  }
  const byAgent = [...agents.values()].sort((a, b) => b.cost - a.cost || b.sessions - a.sessions || a.key.localeCompare(b.key));
  return { total, byAgent, byDay };
}
