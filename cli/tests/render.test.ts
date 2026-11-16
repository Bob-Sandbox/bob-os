import { PassThrough } from "node:stream";
import { parseSse, toEvent } from "../src/lib/events.js";
import { renderPlan } from "../src/lib/plan.js";
import { formatEvent, groupSubagents, keepEvent, Renderer, toolSummary } from "../src/lib/render.js";

async function* chunks(...parts: string[]) {
  for (const p of parts) yield new TextEncoder().encode(p);
}

describe("parseSse", () => {
  it("parses messages split across chunks, with comments and multi-line data", async () => {
    const out = [];
    for await (const m of parseSse(chunks(": hi\n\nid: 1\nevent: a\nda", "ta: {\"x\":\ndata: 1}\n\nid: 2\r\ndata: {}\r\n\r\n"))) {
      out.push(m);
    }
    expect(out).toEqual([
      { id: "1", event: "a", data: '{"x":\n1}' },
      { id: "2", event: undefined, data: "{}" },
    ]);
  });

  it("turns messages into events and takes the seq from id", () => {
    expect(toEvent({ id: "5", data: JSON.stringify({ type: "agent.message", data: { text: "hi" } }) })).toMatchObject({ seq: 5 });
    expect(toEvent({ id: "5", data: JSON.stringify({ type: "agent.message_delta", data: { text: "h" } }) })?.seq).toBeUndefined();
    expect(toEvent({ data: "not json" })).toBeUndefined();
  });
});

describe("formatEvent", () => {
  it("shows pushes, refused pushes and pull requests", () => {
    const sha = "3f2a91c0123456789abcdef0123456789abcdef0";
    const zero = "0".repeat(40);
    expect(formatEvent({ type: "repository.pushed", data: { repository: "https://github.com/acme/app.git", refs: [
      { ref: "refs/heads/fix/type-error", old: zero, new: sha, created: true },
      { ref: "refs/heads/dev", old: sha, new: sha, created: false },
      { ref: "refs/tags/v1", old: zero, new: sha, created: true },
      { ref: "refs/heads/old", old: sha, new: zero, created: false },
    ] } })).toBe([
      "✓ pushed fix/type-error (new branch) 3f2a91c",
      "  https://github.com/acme/app/compare/fix/type-error",
      "✓ pushed dev 3f2a91c",
      "✓ pushed tag v1 3f2a91c",
      "✓ deleted old",
    ].join("\n"));
    expect(formatEvent({ type: "repository.pushed", data: { repository: "https://gitlab.com/a/b", refs: [
      { ref: "refs/heads/x", old: zero, new: sha, created: true }] } })).toBe("✓ pushed x (new branch) 3f2a91c");
    expect(formatEvent({ type: "repository.push_refused", data: { refs: [{ ref: "refs/heads/main" }],
      reason: "Bob OS: this session cannot push to main, the branch it started from." } })).toBe(
      "x push refused: main (Bob OS: this session cannot push to main, the branch it started from.)");
    expect(formatEvent({ type: "repository.push_refused", data: { refs: [], reason: "Bob OS: read-only." } })).toBe(
      "x push refused (Bob OS: read-only.)");
    expect(formatEvent({ type: "repository.pull_request", data: { number: 7, title: "Fix", head: "fix", base: "main",
      url: "https://github.com/acme/app/pull/7" } })).toBe("✓ pull request #7 Fix fix -> main\n  https://github.com/acme/app/pull/7");
  });

  it("shows tool calls in a compact form", () => {
    expect(toolSummary("execute_command", { command: "npm   test" })).toBe("npm test");
    expect(formatEvent({ type: "agent.tool_call", data: { tool: "read_file", input: { path: "a.py" } } })).toBe("> read_file a.py");
    expect(formatEvent({ type: "agent.tool_result", data: { tool: "read_file", output: "a\nb", is_error: false } })).toBe("  ok read_file (2 lines) a b");
    expect(formatEvent({ type: "agent.tool_result", data: { tool: "x", output: "boom", is_error: true } })).toBe("  x x failed: boom");
  });
  it("shows the plan, state and usage", () => {
    expect(formatEvent({ type: "agent.plan", data: { entries: [{ content: "a", status: "completed" }, { content: "b", status: "pending" }] } })).toBe("plan:\n  [x] a\n  [ ] b");
    expect(formatEvent({ type: "session.state", data: { state: "idle", reason: "end_turn" } })).toBe("· idle (end_turn)");
    expect(formatEvent({ type: "turn.completed", data: { stop_reason: "end_turn", usage: { cost: 0.4, num_turns: 3, duration_ms: 8100 }, workspace: { changed_files: [{}] } } })).toBe(
      "· turn done: end_turn, $0.40, 3 model turns, 8.1s, 1 file changed",
    );
  });
});

describe("Renderer", () => {
  it("prints deltas as they come and does not repeat the stored message", () => {
    const out = new PassThrough();
    let text = "";
    out.on("data", (d) => (text += d));
    const r = new Renderer(out);
    r.event({ type: "agent.message_delta", data: { text: "Hel" } });
    r.event({ type: "agent.message_delta", data: { text: "lo" } });
    r.event({ type: "agent.message", data: { text: "Hello" } });
    r.event({ type: "agent.message", data: { text: "Again" } });
    expect(text).toBe("bob> Hello\nbob> Again\n");
  });

  it("does not repeat a streamed message when another event comes between", () => {
    const out = new PassThrough();
    let text = "";
    out.on("data", (d) => (text += d));
    const r = new Renderer(out);
    r.event({ type: "agent.message_delta", data: { text: "Working" } });
    r.event({ type: "user.interrupt", data: {} });
    r.event({ type: "agent.message", data: { text: "Working" } });
    expect(text).toBe("bob> Working\n· you interrupted the turn\n");
  });

  it("skips a delta that arrives after the turn went idle", () => {
    const out = new PassThrough();
    let text = "";
    out.on("data", (d) => (text += d));
    const r = new Renderer(out);
    r.event({ type: "agent.message", data: { text: "Done" } });
    r.event({ type: "session.state", data: { state: "idle", reason: "end_turn" } });
    r.event({ type: "agent.message_delta", data: { text: "Done" } });
    expect(text).toBe("bob> Done\n· idle (end_turn)\n");
  });
});

describe("renderPlan", () => {
  it("lists create, update with the changed parts, and unchanged", () => {
    const text = renderPlan(
      [
        { kind: "environment", name: "e", action: "create" },
        { kind: "agent", name: "a", action: "update", changes: ["instructions", "skills"], warnings: ["w1"] },
        { kind: "agent", name: "b", action: "unchanged" },
      ],
      false,
    );
    expect(text).toBe(
      "+ environment e (create)\n~ agent a (update: instructions, skills)\n    warning: w1\n= agent b (unchanged)",
    );
  });
});

describe("subagents", () => {
  const link = (at?: string) => ({ name: "tester", call_id: "tooluse_spawn0123456789", at });
  const log = [
    { seq: 1, type: "agent.tool_call", data: { tool_call_id: "tooluse_spawn0123456789", tool: "spawn_subagent", input: { description: "run tests" } } },
    { seq: 2, type: "agent.tool_call", data: { tool_call_id: "c1", tool: "execute_command", input: { command: "npm test" }, subagent: link("2026-11-16T10:00:02Z") } },
    { seq: 3, type: "agent.tool_result", data: { tool_call_id: "tooluse_spawn0123456789", tool: "spawn_subagent", output: "<task_result>ok</task_result>", is_error: false } },
    { seq: 4, type: "agent.message", data: { text: "All tests pass." } },
    { seq: 5, type: "agent.message", data: { text: "I run the tests.", subagent: link("2026-11-16T10:00:01Z") } },
    { seq: 6, type: "agent.tool_result", data: { tool_call_id: "c1", tool: "execute_command", output: "boom", is_error: true, subagent: link("2026-11-16T10:00:03Z") } },
    { seq: 7, type: "subagent.completed", data: { subagent: { name: "tester", call_id: "tooluse_spawn0123456789" }, stop_reason: "stop", is_error: false, num_turns: 2, num_tool_calls: 1, cost: 0.02, duration_ms: 3000 } },
    { seq: 8, type: "approval.requested", data: { approval_id: "apr_1", tool: "execute_command", input: { command: "ls" }, subagent: { name: "tester", call_id: null } } },
  ];

  it("shows a subagent's work indented and named", () => {
    expect(formatEvent(log[1])).toBe("  | tester > execute_command npm test");
    expect(formatEvent(log[4])).toBe("  | tester> I run the tests.");
    expect(formatEvent(log[5])).toBe("  | tester x execute_command failed: boom");
    expect(formatEvent(log[6])).toBe("  ` tester done: stop, $0.02, 2 model turns, 1 tool call, 3.0s (call tooluse_spawn012…)");
    expect(formatEvent(log[7])).toBe("? approval apr_1: execute_command ls (subagent tester)");
    expect(formatEvent(log[0])).toBe("> spawn_subagent run tests (general, call tooluse_spawn012…)");
  });

  it("moves each subagent's work under its call, in the order Bob recorded it", () => {
    expect(groupSubagents(log).map((e) => e.seq)).toEqual([1, 5, 2, 6, 7, 3, 4, 8]);
  });

  it("keeps a subagent's work in time with the agent's own events, before the spawn's result", () => {
    const at = (s: number) => `2026-11-16T10:00:0${s}Z`;
    const l = (s: number) => ({ name: "t", call_id: "sp", at: at(s) });
    const timed = [
      { seq: 1, type: "agent.tool_call", created_at: at(0), data: { tool_call_id: "sp", tool: "spawn_subagent", input: {} } },
      { seq: 2, type: "agent.tool_call", created_at: at(2), data: { tool_call_id: "c1", tool: "x", input: {}, subagent: l(2) } },
      { seq: 3, type: "approval.requested", created_at: at(3), data: { approval_id: "a", tool: "x", input: {}, subagent: { name: "t", call_id: "sp" } } },
      { seq: 4, type: "user.approval", created_at: at(5), data: { approval_id: "a", decision: "allow" } },
      { seq: 5, type: "agent.tool_result", created_at: at(7), data: { tool_call_id: "sp", tool: "spawn_subagent", output: "", is_error: false } },
      { seq: 6, type: "agent.message", created_at: at(8), data: { text: "answer" } },
      { seq: 7, type: "agent.message", created_at: at(9), data: { text: "thinking", subagent: l(1) } },
      { seq: 8, type: "agent.tool_result", created_at: at(9), data: { tool_call_id: "c1", tool: "x", output: "no", is_error: true, subagent: l(6) } },
      { seq: 9, type: "agent.message", created_at: at(9), data: { text: "late", subagent: l(9) } },
    ];
    expect(groupSubagents(timed).map((e) => e.seq)).toEqual([1, 7, 2, 3, 4, 8, 9, 5, 6]);
  });

  it("hides the subagents, or shows only one", () => {
    expect(log.filter((e) => keepEvent(e, { subagents: false })).map((e) => e.seq)).toEqual([1, 3, 4, 8]);
    expect(log.filter((e) => keepEvent(e, { subagent: "tooluse_spawn" })).map((e) => e.seq)).toEqual([1, 2, 3, 5, 6, 7]);
    expect(log.filter((e) => keepEvent(e, { subagent: "other" })).map((e) => e.seq)).toEqual([]);
  });

  it("numbers subagents that have the same name", () => {
    const out = new PassThrough();
    let text = "";
    out.on("data", (d) => (text += d));
    const r = new Renderer(out);
    for (const id of ["a1", "b2"]) r.event({ type: "agent.tool_call", data: { tool_call_id: id, tool: "spawn_subagent", input: { name: "lister", description: "go" } } });
    r.event({ type: "agent.message", data: { text: "hi", subagent: { name: "lister", call_id: "b2" } } });
    expect(text).toBe("> spawn_subagent go (lister, call a1)\n> spawn_subagent go (lister 2, call b2)\n  | lister 2> hi\n");
  });

  it("does not take a subagent's message for the streamed answer", () => {
    const out = new PassThrough();
    let text = "";
    out.on("data", (d) => (text += d));
    const r = new Renderer(out);
    r.event({ type: "agent.message_delta", data: { text: "Working" } });
    r.event({ type: "agent.message", data: { text: "Working", subagent: link() } });
    r.event({ type: "agent.message", data: { text: "Working" } });
    expect(text).toBe("bob> Working\n  | tester> Working\n");
  });
});
