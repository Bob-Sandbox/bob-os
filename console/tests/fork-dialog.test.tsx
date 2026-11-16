// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Api, Session } from "../src/lib/api";
import { ApiContext } from "../src/lib/hooks";
import { buildTranscript } from "../src/lib/transcript";
import { ForkSessionDialog } from "../src/pages/Sessions";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
// jsdom has no CSS.escape, which an open Select uses.
(globalThis as { CSS?: { escape: (s: string) => string } }).CSS ??= { escape: (s: string) => s.replace(/[^\w-]/g, "\\$&") };

const SOURCE = {
  id: "sesn_source", title: "Review 42", agent: "pr-reviewer", agent_version: 1, environment: "default", repository: null,
  state: "idle", reason: "end_turn", pending_approvals: [], turns: 2, usage: {}, created_at: "", updated_at: "", last_seq: 9,
} as unknown as Session;

function fakeApi() {
  return {
    environments: vi.fn(async () => [{ name: "default", status: "ready" }]),
    agentVersions: vi.fn(async () => [{ version: 1, created_at: "" }, { version: 2, created_at: "" }]),
    forkSession: vi.fn(async () => ({ ...SOURCE, id: "sesn_fork", forked_from: { session: SOURCE.id, seq: 9 } })),
  };
}

let root: Root | undefined;
let host: HTMLDivElement;

async function render(api: ReturnType<typeof fakeApi>) {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  const router = createMemoryRouter([
    { path: "/sessions/sesn_source", element: <ForkSessionDialog session={SOURCE} onClose={() => undefined} /> },
    { path: "/sessions/:id", element: <div className="page">session page</div> },
  ], { initialEntries: ["/sessions/sesn_source"] });
  await act(async () => {
    root!.render(<ApiContext.Provider value={api as unknown as Api}><RouterProvider router={router} /></ApiContext.Provider>);
  });
  await until(() => document.querySelectorAll("[role=combobox]").length > 0);
}

async function until(ok: () => unknown) {
  for (let i = 0; i < 150; i++) {
    if (ok()) return;
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
  }
  throw new Error("timed out");
}

const text = () => document.body.textContent ?? "";
const button = (label: string) => [...document.querySelectorAll("button")].find((b) => b.textContent?.trim() === label)!;
const click = (el: Element) => act(async () => { (el as HTMLElement).click(); });
async function type(el: HTMLTextAreaElement, value: string) {
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(el, value);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  });
}
async function choose(label: string, option: string) {
  const trigger = document.querySelector<HTMLButtonElement>(`[role=combobox][aria-label="${label}"]`)!;
  await act(async () => { trigger.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, button: 0 })); });
  await click([...document.querySelectorAll("[role=option]")].find((o) => o.textContent?.includes(option))!);
}

afterEach(() => {
  act(() => root?.unmount());
  root = undefined;
  host?.remove();
  document.body.innerHTML = "";
});

describe("the fork dialog", () => {
  it("forks with the session's own settings by default, and opens the new session", async () => {
    const api = fakeApi();
    await render(api);
    expect(text()).toContain("Same as the session (v1)");
    await click(button("Fork"));
    await until(() => text().includes("session page"));
    expect(api.forkSession).toHaveBeenCalledWith("sesn_source", {});
  });

  it("sends the latest version, a first message and a new conversation", async () => {
    const api = fakeApi();
    await render(api);
    await choose("Agent version", "Latest version");
    await type(document.querySelector("textarea")!, "Try the newer agent");
    await click(document.querySelector<HTMLInputElement>(".check input")!);
    await click(button("Fork"));
    await until(() => api.forkSession.mock.calls.length > 0);
    expect(api.forkSession).toHaveBeenCalledWith("sesn_source", { agent_version: "latest", message: "Try the newer agent", empty: true });
  });
});

describe("fork events in the transcript", () => {
  it("links the two sessions", () => {
    const t = buildTranscript([
      { seq: 1, session_id: "b", type: "session.forked", created_at: "", data: { from_session: "sesn_a", from_seq: 9 } },
      { seq: 2, session_id: "b", type: "session.forked_to", created_at: "", data: { to_session: "sesn_c", from_seq: 1 } },
    ]);
    expect(t.items).toMatchObject([
      { kind: "fork", direction: "from", session: "sesn_a", seq: 9 },
      { kind: "fork", direction: "to", session: "sesn_c", seq: 1 },
    ]);
  });
});
