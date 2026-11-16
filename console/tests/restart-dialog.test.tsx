// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CallerContext } from "../src/components/Layout";
import type { Caller } from "../src/lib/access";
import type { Api, Session } from "../src/lib/api";
import { ApiContext } from "../src/lib/hooks";
import { buildTranscript, reasonText } from "../src/lib/transcript";
import { RestartDialog } from "../src/pages/RestartDialog";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
// jsdom has no CSS.escape, which an open Select uses.
(globalThis as { CSS?: { escape: (s: string) => string } }).CSS ??= { escape: (s: string) => s.replace(/[^\w-]/g, "\\$&") };

const DANA: Caller = { project: "p", role: "member", member: { id: "key_dana", name: "dana" }, installation: false, legacy: false };
const ADA: Caller = { ...DANA, role: "admin", member: { id: "key_ada", name: "ada" } };
const SESSION = {
  id: "sesn_x", title: "T", agent: "pr-reviewer", agent_version: 1, environment: "default", repository: null,
  state: "idle", reason: "error", pending_approvals: [], turns: 2, usage: {}, created_at: "", updated_at: "", last_seq: 9,
  created_by: { id: "key_dana", name: "dana" },
} as unknown as Session;

function fakeApi() {
  return {
    agentVersions: vi.fn(async () => [{ version: 1, created_at: "" }, { version: 2, created_at: "" }]),
    restartSession: vi.fn(async () => ({ ...SESSION, reason: "restarted" })),
  };
}

let root: Root | undefined;
let host: HTMLDivElement;
const done = vi.fn();

async function render(api: ReturnType<typeof fakeApi>, caller: Caller) {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => {
    root!.render(
      <ApiContext.Provider value={api as unknown as Api}>
        <CallerContext.Provider value={caller}>
          <RestartDialog session={SESSION} onSession={done} onClose={() => undefined} />
        </CallerContext.Provider>
      </ApiContext.Provider>,
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 30)); });
}

const button = (label: string) => [...document.querySelectorAll("button")].find((b) => b.textContent?.trim() === label)!;
const click = (el: Element) => act(async () => { (el as HTMLElement).click(); });
async function choose(label: string, option: string) {
  const trigger = document.querySelector<HTMLButtonElement>(`[role=combobox][aria-label="${label}"]`)!;
  await act(async () => { trigger.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, button: 0 })); });
  await click([...document.querySelectorAll("[role=option]")].find((o) => o.textContent?.includes(option))!);
}
async function type(el: HTMLTextAreaElement, value: string) {
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(el, value);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

afterEach(() => {
  act(() => root?.unmount());
  root = undefined;
  host?.remove();
  document.body.innerHTML = "";
});

describe("the restart dialog", () => {
  it("restarts with the latest version and a message", async () => {
    const api = fakeApi();
    await render(api, DANA);
    await choose("Agent version", "Latest version");
    await type(document.querySelector("textarea")!, "go on");
    await click(button("Restart"));
    expect(api.restartSession).toHaveBeenCalledWith("sesn_x", { agent_version: "latest", message: "go on" });
    expect(done).toHaveBeenCalledWith(expect.objectContaining({ reason: "restarted" }));
  });

  it("lets an admin restart another member's session without a message", async () => {
    const api = fakeApi();
    await render(api, ADA);
    expect(document.querySelector("textarea")!.disabled).toBe(true);
    expect(document.body.textContent).toContain("Only dana can send messages to this session.");
    await click(button("Restart"));
    expect(api.restartSession).toHaveBeenCalledWith("sesn_x", {});
  });
});

describe("restart in the transcript", () => {
  it("shows the version change and the reason", () => {
    const t = buildTranscript([{ seq: 1, session_id: "s", type: "session.agent_version", created_at: "", data: { from: 1, to: 2 } }]);
    expect(t.items[0]).toMatchObject({ kind: "agent_version", from: 1, to: 2 });
    expect(reasonText("restarted")).toBe("The session was restarted");
  });
});
