import { describe, expect, it } from "vitest";
import { buildTranscript } from "../src/lib/transcript";
import type { SessionEvent } from "../src/lib/api";

const link = (at: string) => ({ name: "tester", call_id: "spawn-1", at });
const events = [
  { seq: 1, type: "agent.tool_call", created_at: "2026-11-16T10:00:00Z", data: { tool_call_id: "spawn-1", tool: "spawn_subagent", input: { name: "tester", description: "run tests" } } },
  { seq: 2, type: "agent.tool_call", created_at: "2026-11-16T10:00:02Z", data: { tool_call_id: "c1", tool: "execute_command", input: { command: "npm test" }, subagent: link("2026-11-16T10:00:02Z") } },
  { seq: 3, type: "approval.requested", created_at: "2026-11-16T10:00:02Z", data: { approval_id: "apr_1", tool_call_id: "c1", tool: "execute_command", input: {}, subagent: { name: "tester", call_id: "spawn-1" } } },
  { seq: 4, type: "agent.tool_result", created_at: "2026-11-16T10:00:05Z", data: { tool_call_id: "spawn-1", tool: "spawn_subagent", output: "<task_result>ok</task_result>", is_error: false } },
  { seq: 5, type: "agent.message", created_at: "2026-11-16T10:00:06Z", data: { text: "All tests pass." } },
  { seq: 6, type: "agent.message", created_at: "2026-11-16T10:00:07Z", data: { text: "I run the tests.", subagent: link("2026-11-16T10:00:01Z") } },
  { seq: 7, type: "agent.tool_result", created_at: "2026-11-16T10:00:07Z", data: { tool_call_id: "c1", tool: "execute_command", output: "boom", is_error: true, subagent: link("2026-11-16T10:00:03Z") } },
  { seq: 8, type: "subagent.completed", created_at: "2026-11-16T10:00:07Z", data: { subagent: { name: "tester", call_id: "spawn-1" }, stop_reason: "stop", is_error: false, duration_ms: 4500, num_turns: 2, num_tool_calls: 1, cost: 0.02 } },
] as unknown as SessionEvent[];

describe("subagents in the transcript", () => {
  it("puts a subagent's work under its spawn_subagent call, in the order Bob recorded it", () => {
    const t = buildTranscript(events);
    expect(t.items.map((i) => i.kind)).toEqual(["tool", "approval", "agent"]);
    const spawn = t.items[0];
    if (spawn.kind !== "tool" || !spawn.sub) throw new Error("no group");
    expect(spawn.done).toBe(true);
    expect(spawn.sub.name).toBe("tester");
    expect(spawn.sub.items.map((i) => i.kind)).toEqual(["agent", "tool"]);
    const call = spawn.sub.items[1];
    expect(call.kind === "tool" && call.done && call.isError && call.output).toBe("boom");
    expect(spawn.sub.summary).toMatchObject({ durationMs: 4500, numTurns: 2, cost: 0.02 });
    // The subagent's text is not the agent's answer.
    const agent = t.items[2];
    expect(agent.kind === "agent" && agent.text).toBe("All tests pass.");
    const approval = t.items[1];
    expect(approval.kind === "approval" && approval.subagent).toEqual({ name: "tester", callId: "spawn-1" });
  });

  it("shows a running subagent before it reports anything", () => {
    const t = buildTranscript(events.slice(0, 1));
    const spawn = t.items[0];
    expect(spawn.kind === "tool" && !spawn.done && spawn.sub?.items.length).toBe(0);
  });

  it("ends a subagent that has no result when the turn ends", () => {
    const t = buildTranscript([...events.slice(0, 2), { seq: 9, type: "turn.completed", created_at: "2026-11-16T10:00:09Z", data: { stop_reason: "cancelled" } }] as unknown as SessionEvent[]);
    const spawn = t.items[0];
    expect(spawn.kind === "tool" && spawn.done && spawn.isError).toBe(true);
  });
});
