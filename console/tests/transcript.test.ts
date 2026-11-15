// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import type { SessionEvent } from "../src/lib/api";
import { renderMarkdown, safeHref } from "../src/lib/markdown";
import { applyEvent, buildTranscript, emptyTranscript, toolSummary } from "../src/lib/transcript";

let n = 0;
const ev = (type: string, data: Record<string, unknown> = {}, stored = true): SessionEvent => ({
  ...(stored ? { seq: ++n } : {}), session_id: "s", type, created_at: "2026-11-14T10:00:00Z", data,
});

describe("transcript", () => {
  it("shows pushes with a compare link for a new GitHub branch, refusals and pull requests", () => {
    const sha = "3f2a91c0123456789abcdef0123456789abcdef0";
    const zero = "0".repeat(40);
    const t = buildTranscript([
      ev("repository.pushed", { repository: "https://github.com/acme/app.git", turn: 1, refs: [
        { ref: "refs/heads/fix/x", old: zero, new: sha, created: true },
        { ref: "refs/tags/v1", old: zero, new: sha, created: true },
        { ref: "refs/heads/old", old: sha, new: zero, created: false }] }),
      ev("repository.push_refused", { refs: [{ ref: "refs/heads/main", old: sha, new: sha, created: false }], reason: "Bob OS: no." }),
      ev("repository.pull_request", { number: 7, title: "Fix", url: "https://github.com/acme/app/pull/7", head: "fix/x", base: "main" }),
    ]);
    expect(t.items[0]).toMatchObject({ kind: "pushed", refs: [
      { name: "fix/x", sha: "3f2a91c", created: true, deleted: false, compare: "https://github.com/acme/app/compare/fix/x" },
      { name: "tag v1", created: true, compare: undefined },
      { name: "old", deleted: true, created: false }] });
    expect(t.items[1]).toMatchObject({ kind: "push_refused", refs: ["main"], reason: "Bob OS: no." });
    expect(t.items[2]).toMatchObject({ kind: "pull_request", number: 7, head: "fix/x", base: "main" });
  });

  it("builds live text from deltas and replaces it with the stored message", () => {
    let t = applyEvent(emptyTranscript, ev("user.message", { text: "Hi" }));
    t = applyEvent(t, ev("agent.message_delta", { text: "Hel" }, false));
    t = applyEvent(t, ev("agent.message_delta", { text: "lo" }, false));
    expect(t.live).toBe("Hello");
    t = applyEvent(t, ev("agent.message", { text: "Hello" }));
    expect(t.live).toBe("");
    expect(t.items.map((i) => i.kind)).toEqual(["user", "agent"]);
  });

  it("joins a tool result to its call, and keeps approvals with their decisions", () => {
    const t = buildTranscript([
      ev("agent.tool_call", { tool_call_id: "c1", tool: "execute_command", input: { command: "ls" } }),
      ev("approval.requested", { approval_id: "apr_1", tool: "execute_command", input: { command: "rm x" } }),
      ev("session.state", { state: "idle", reason: "awaiting_approval" }),
      ev("user.approval", { approval_id: "apr_1", decision: "allow" }),
      ev("agent.tool_result", { tool_call_id: "c1", tool: "execute_command", output: "a b", is_error: false }),
      ev("agent.plan", { entries: [{ content: "Read", status: "completed" }, { content: "Write" }] }),
      ev("turn.completed", { stop_reason: "end_turn", usage: { cost: 0.1 }, workspace: { branch: "bobos/1", changed_files: [{ path: "a", status: "M" }] } }),
      ev("session.error", { message: "boom" }),
      ev("something.new", {}),
    ]);
    const tool = t.items[0];
    expect(tool).toMatchObject({ kind: "tool", callId: "c1", done: true, output: "a b", isError: false });
    expect(t.items[1]).toMatchObject({ kind: "approval", approvalId: "apr_1", decision: "allow" });
    expect(t.plan).toEqual([{ content: "Read", status: "completed" }, { content: "Write", status: "pending" }]);
    expect(t.items.map((i) => i.kind)).toEqual(["tool", "approval", "state", "plan", "turn", "error"]);
    expect(t.lastSeq).toBe(n);
  });

  it("shows a result without a call as a finished tool row", () => {
    const t = buildTranscript([ev("agent.tool_result", { tool_call_id: "x", tool: "read_file", output: "text", is_error: true })]);
    expect(t.items[0]).toMatchObject({ kind: "tool", tool: "read_file", done: true, isError: true });
  });

  it("summarizes tool input", () => {
    expect(toolSummary({ command: "npm test", cwd: "/w" })).toBe("npm test");
    expect(toolSummary({ a: 1 })).toBe('{"a":1}');
    expect(toolSummary({})).toBe("");
    expect(toolSummary(null)).toBe("");
  });
});

describe("markdown", () => {
  it("renders Markdown and shows raw HTML as text", () => {
    const html = renderMarkdown("# Title\n\n**bold** `code`\n\n<script>alert(1)</script>\n\n<img src=x onerror=alert(1)>");
    expect(html).toContain("<h1>Title</h1>");
    expect(html).toContain("<strong>bold</strong>");
    expect(html).not.toContain("<script");
    expect(html).not.toContain("<img");
    expect(html).toContain("&lt;script&gt;");
  });

  it("keeps only safe links, and shows images as links", () => {
    expect(renderMarkdown("[x](javascript:alert(1))")).not.toContain("href");
    expect(renderMarkdown("[x](https://ibm.com)")).toContain('href="https://ibm.com"');
    expect(renderMarkdown("![logo](https://e.com/a.png)")).not.toContain("<img");
    expect(safeHref("data:text/html,x")).toBeUndefined();
    expect(safeHref("mailto:a@b.c")).toBe("mailto:a@b.c");
  });
});

describe("live text after the stream opens mid-message", () => {
  // The server sends `stream.joined` after the stored events; mid_message says whether Bob was
  // writing a message at that moment. The flag comes from the server, never from clocks.
  const ev = (type: string, data: Record<string, unknown> = {}, stored = true): SessionEvent => ({
    ...(stored ? { seq: ++n } : {}), session_id: "s", type, created_at: "2026-11-14T10:00:00Z", data,
  });
  const joined = (mid: boolean) => ev("stream.joined", { mid_message: mid }, false);

  it("marks the text as partial when the server says the stream joined mid-message", () => {
    let t = applyEvent(emptyTranscript, ev("user.message", { text: "PAUSE_TEXT" }));
    t = applyEvent(t, ev("session.state", { state: "running" }));
    t = applyEvent(t, joined(true));
    t = applyEvent(t, ev("agent.message_delta", { text: "working" }, false));
    t = applyEvent(t, ev("agent.message_delta", { text: " on it." }, false));
    expect(t.livePartial).toBe(true);
    expect(t.live).toBe("… working on it.");
    t = applyEvent(t, ev("agent.message", { text: "Fake turn 1: working on it." }));
    expect(t.livePartial).toBe(false);
    expect(t.items.at(-1)).toMatchObject({ kind: "agent", text: "Fake turn 1: working on it." });
  });

  it("does not mark a complete live message, however old the last stored event is", () => {
    // The newest stored event is long before the connection, and Bob starts a message after it.
    let t = applyEvent(emptyTranscript, { ...ev("session.state", { state: "running" }), created_at: "2026-11-14T09:00:00Z" });
    t = applyEvent(t, joined(false));
    t = applyEvent(t, ev("agent.message_delta", { text: "Hello" }, false));
    t = applyEvent(t, ev("agent.message_delta", { text: " there" }, false));
    expect(t.livePartial).toBe(false);
    expect(t.live).toBe("Hello there");
  });

  it("marks the gap after a reconnect in the middle of a message", () => {
    let t = applyEvent(emptyTranscript, joined(false));
    t = applyEvent(t, ev("user.message", { text: "hi" }));
    t = applyEvent(t, ev("agent.message_delta", { text: "one" }, false));
    t = applyEvent(t, joined(true));
    t = applyEvent(t, ev("agent.message_delta", { text: "four" }, false));
    expect(t.live).toBe("one … four");
    expect(t.livePartial).toBe(true);
  });
});
