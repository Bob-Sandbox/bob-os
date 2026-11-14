import { describe, expect, it } from "vitest";
import type { Session } from "../src/lib/api";
import { dayKey, summarize } from "../src/lib/usage";

const s = (agent: string, created: Date, turns: number, cost?: number): Session => ({
  id: `sesn_${Math.random()}`, title: null, agent, agent_version: 1, environment: "default", repository: null,
  state: "idle", reason: "end_turn", pending_approvals: [], turns, usage: cost === undefined ? {} : { total_cost: cost },
  created_at: created.toISOString(), updated_at: created.toISOString(), last_seq: 1,
});

describe("summarize", () => {
  const today = new Date(2026, 10, 14, 15, 0);
  const at = (daysAgo: number) => new Date(2026, 10, 14 - daysAgo, 9, 30);
  const sessions = [s("a", at(0), 2, 0.5), s("a", at(0), 1, 0.25), s("b", at(2), 4, 1), s("c", at(1), 1), s("a", at(30), 3, 9)];
  const u = summarize(sessions, 3, today);

  it("totals all sessions", () => {
    expect(u.total).toEqual({ key: "total", sessions: 5, turns: 11, cost: 10.75 });
  });

  it("groups by agent, most cost first", () => {
    expect(u.byAgent.map((r) => [r.key, r.sessions, r.turns, r.cost])).toEqual([
      ["a", 3, 6, 9.75],
      ["b", 1, 4, 1],
      ["c", 1, 1, 0],
    ]);
  });

  it("groups by local day, oldest first, with empty days filled in", () => {
    expect(u.byDay.map((r) => [r.key, r.sessions, r.cost])).toEqual([
      ["2026-11-12", 1, 1],
      ["2026-11-13", 1, 0],
      ["2026-11-14", 2, 0.75],
    ]);
    const empty = summarize([], 2, today);
    expect(empty.byDay.map((r) => r.sessions)).toEqual([0, 0]);
    expect(empty.byAgent).toEqual([]);
  });

  it("names a bad date unknown", () => {
    expect(dayKey("not a date")).toBe("unknown");
  });
});
