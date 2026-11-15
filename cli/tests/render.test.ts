import { PassThrough } from "node:stream";
import { parseSse, toEvent } from "../src/lib/events.js";
import { renderPlan } from "../src/lib/plan.js";
import { formatEvent, Renderer, toolSummary } from "../src/lib/render.js";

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
