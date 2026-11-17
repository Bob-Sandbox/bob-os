// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, describe, expect, it } from "vitest";
import type { SessionEvent } from "../src/lib/api";
import { buildTranscript } from "../src/lib/transcript";
import { ToolRow } from "../src/pages/SessionView";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const link = (at: string) => ({ name: "lister", call_id: "spawn-1", at });
const events = [
  { seq: 1, type: "agent.tool_call", created_at: "2026-11-16T10:00:00Z", data: { tool_call_id: "spawn-1", tool: "spawn_subagent", input: { name: "lister", description: "list the files" } } },
  { seq: 2, type: "agent.tool_call", created_at: "2026-11-16T10:00:01Z", data: { tool_call_id: "c1", tool: "execute_command", input: { command: "ls" }, subagent: link("2026-11-16T10:00:01Z") } },
  { seq: 3, type: "agent.tool_result", created_at: "2026-11-16T10:00:05Z", data: { tool_call_id: "spawn-1", tool: "spawn_subagent", output: "<task_result>a.txt</task_result>", is_error: false } },
  { seq: 4, type: "agent.message", created_at: "2026-11-16T10:00:06Z", data: { text: "I list the files.", subagent: link("2026-11-16T10:00:00.5Z") } },
  { seq: 5, type: "subagent.completed", created_at: "2026-11-16T10:00:06Z", data: { subagent: { name: "lister", call_id: "spawn-1" }, stop_reason: "stop", is_error: false, duration_ms: 4800, num_turns: 2, num_tool_calls: 1, cost: 0.02 } },
] as unknown as SessionEvent[];

let root: Root | undefined;
afterEach(() => { act(() => root?.unmount()); document.body.innerHTML = ""; });

async function show(evs: SessionEvent[]): Promise<HTMLElement> {
  const host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  const item = buildTranscript(evs).items[0];
  if (item.kind !== "tool") throw new Error("not a tool");
  await act(async () => root!.render(<ToolRow item={item} />));
  return host;
}

describe("the subagent group", () => {
  it("shows the subagent, its status and duration, and its work when opened", async () => {
    const host = await show(events);
    const head = host.querySelector("button.tool-head")!;
    expect(head.textContent).toContain("Subagent lister");
    expect(head.textContent).toContain("done · 4.8 s");
    await act(async () => (head as HTMLButtonElement).click());
    const body = host.querySelector(".tool-body")!.textContent!;
    expect(body.indexOf("I list the files.")).toBeLessThan(body.indexOf("execute_command"));
    expect(body).toContain("2 model requests · 1 tool call");
    expect(body).toContain("a.txt");
  });

  it("is running while the spawn call has no result", async () => {
    const host = await show(events.slice(0, 2));
    expect(host.querySelector("button.tool-head")!.textContent).toContain("running");
  });
});
