import { describe, expect, it } from "vitest";
import type { AgentSummary, Environment, Session } from "../src/lib/api";
import { agentsAtAGlance, approvalPreview, greeting, isFirstRun, keyNumbers, latestSessions, needsYou } from "../src/lib/home";

let n = 0;
const s = (over: Partial<Session> = {}): Session => ({
  id: `sesn_${++n}`, title: null, agent: "a", agent_version: 1, environment: "default", repository: null,
  state: "idle", reason: "end_turn", pending_approvals: [], turns: 1, usage: { total_cost: 1 },
  created_at: "2026-11-14T10:00:00Z", updated_at: "2026-11-14T10:00:00Z", last_seq: 1, ...over,
});
const agent = (id: string, archived = false): AgentSummary => ({ id, name: id, description: "", version: 1, updated_at: null, archived });
const env = (name: string, status: Environment["status"], archived = false): Environment => ({ name, image: "i", status, archived });

describe("needsYou", () => {
  it("lists approvals first (oldest first), then a missing key, failed builds, failed and limited sessions", () => {
    const sessions = [
      s({ reason: "error", updated_at: "2026-11-14T09:00:00Z" }),
      s({ reason: "awaiting_approval", updated_at: "2026-11-14T11:00:00Z", pending_approvals: [{ id: "apr_2", tool: "execute_command", input: { command: "rm -rf build" } }] }),
      s({ reason: "awaiting_approval", updated_at: "2026-11-14T08:00:00Z", pending_approvals: [{ id: "apr_1", tool: "write_to_file", input: { path: "a.txt" } }] }),
      s({ reason: "limit", updated_at: "2026-11-14T12:00:00Z" }),
      s({ state: "ended", reason: "archived" }),
      s({ state: "ended", reason: "error" }),
      s({ state: "running", reason: null }),
    ];
    const got = needsYou(sessions, [env("ok", "ready"), env("bad", "failed"), env("old", "failed", true)], []);
    expect(got.map((g) => (g.kind === "approval" ? `approval:${g.approval.id}` : g.kind === "build-failed" ? `build:${g.environment.name}` : g.kind))).toEqual([
      "approval:apr_1", "approval:apr_2", "no-key", "build:bad", "limit", "failed",
    ]);
  });

  it("is empty when nothing waits, and says nothing about the key before secrets load", () => {
    expect(needsYou([s(), s({ state: "running", reason: null })], [env("default", "ready")], undefined)).toEqual([]);
    expect(needsYou([], [], [{ name: "BOB_API_KEY", updated_at: "" }])).toEqual([]);
  });
});

describe("keyNumbers", () => {
  const now = new Date(2026, 10, 14, 15, 0);
  const at = (daysAgo: number) => new Date(2026, 10, 14 - daysAgo, 9).toISOString();

  it("counts running sessions, today and the last 7 days, agents and environments", () => {
    const k = keyNumbers(
      [
        s({ state: "running", reason: null, created_at: at(0), usage: { total_cost: 0.5 } }),
        s({ created_at: at(0), usage: { total_cost: 0.25 } }),
        s({ created_at: at(6), usage: { total_cost: 2 } }),
        s({ created_at: at(7), usage: { total_cost: 4 } }),
        s({ created_at: at(20), usage: { total_cost: 8 } }),
      ],
      [agent("a"), agent("b"), agent("gone", true)],
      [env("default", "ready"), env("py", "building"), env("old", "ready", true)],
      14,
      now,
    );
    expect(k).toMatchObject({ running: 1, sessionsToday: 2, costToday: 0.75, cost7d: 2.75, agents: 2, environments: 2, environmentsReady: 1 });
    expect(k.byDay).toHaveLength(14);
    expect(k.byDay.map((d) => d.sessions).reduce((a, b) => a + b)).toBe(4);
  });
});

describe("lists", () => {
  it("latest sessions are the newest updates", () => {
    const list = [s({ updated_at: "2026-11-14T01:00:00Z" }), s({ updated_at: "2026-11-14T03:00:00Z" }), s({ updated_at: "2026-11-14T02:00:00Z" })];
    expect(latestSessions(list, 2).map((x) => x.updated_at)).toEqual(["2026-11-14T03:00:00Z", "2026-11-14T02:00:00Z"]);
  });

  it("agents at a glance: counts, cost and last run; most recent first, never-run last; no archived agents", () => {
    const g = agentsAtAGlance(
      [agent("zeta"), agent("alpha"), agent("beta"), agent("old", true)],
      [
        s({ agent: "beta", created_at: "2026-11-10T00:00:00Z", usage: { total_cost: 1 } }),
        s({ agent: "beta", created_at: "2026-11-12T00:00:00Z", usage: { total_cost: 2 } }),
        s({ agent: "zeta", created_at: "2026-11-13T00:00:00Z", usage: {} }),
        s({ agent: "old" }),
      ],
    );
    expect(g.map((x) => [x.agent.id, x.sessions, x.cost, x.lastRun])).toEqual([
      ["zeta", 1, 0, "2026-11-13T00:00:00Z"],
      ["beta", 2, 3, "2026-11-12T00:00:00Z"],
      ["alpha", 0, 0, null],
    ]);
  });
});

describe("small helpers", () => {
  it("greets by the hour", () => {
    expect(greeting(new Date(2026, 0, 1, 8))).toBe("Good morning");
    expect(greeting(new Date(2026, 0, 1, 13))).toBe("Good afternoon");
    expect(greeting(new Date(2026, 0, 1, 20))).toBe("Good evening");
    expect(greeting(new Date(2026, 0, 1, 2))).toBe("Good evening");
  });

  it("first run means no agents and no sessions", () => {
    expect(isFirstRun([], [])).toBe(true);
    expect(isFirstRun([agent("x", true)], [])).toBe(true);
    expect(isFirstRun([agent("x")], [])).toBe(false);
    expect(isFirstRun([], [s()])).toBe(false);
  });

  it("previews an approval's input", () => {
    expect(approvalPreview({ command: "npm test", cwd: "/w" })).toBe("npm test");
    expect(approvalPreview({ path: "src/a.ts", content: "x" })).toBe("src/a.ts");
    expect(approvalPreview({ a: 1 })).toBe('{"a":1}');
    expect(approvalPreview(null)).toBe("");
  });
});
