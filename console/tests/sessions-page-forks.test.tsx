// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CallerContext } from "../src/components/Layout";
import type { Caller } from "../src/lib/access";
import type { Api, Session } from "../src/lib/api";
import { ApiContext } from "../src/lib/hooks";
import { Sessions } from "../src/pages/Sessions";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const ADA: Caller = { project: "payments", role: "admin", member: { id: "key_ada", name: "ada" }, installation: false, legacy: false };

function s(id: string, m: number, parent?: string): Session {
  return {
    id, title: id, agent: "pr-reviewer", agent_version: 1, environment: "default", repository: null, state: "idle",
    reason: "end_turn", pending_approvals: [], turns: 1, usage: {}, created_at: "2026-11-16T10:00:00Z",
    updated_at: `2026-11-16T10:${String(m).padStart(2, "0")}:00Z`, last_seq: 9,
    forked_from: parent ? { session: parent, seq: 9 } : null,
  } as unknown as Session;
}

const api = {
  sessions: vi.fn(async () => [s("parent", 10), s("fork", 20, "parent"), s("plain", 5)]),
  agents: vi.fn(async () => []),
  usableSecrets: vi.fn(async () => [{ name: "BOB_API_KEY", updated_at: "" }]),
};

let root: Root | undefined;
let host: HTMLDivElement;

async function open() {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  const router = createMemoryRouter([
    { path: "/sessions", element: <Sessions /> },
    { path: "/sessions/:id", element: <div className="page">session page</div> },
  ], { initialEntries: ["/sessions"] });
  await act(async () => {
    root!.render(
      <ApiContext.Provider value={api as unknown as Api}>
        <CallerContext.Provider value={ADA}><RouterProvider router={router} /></CallerContext.Provider>
      </ApiContext.Provider>,
    );
  });
  for (let i = 0; i < 50 && !host.querySelector("tbody"); i++) {
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
  }
}

function close() {
  act(() => root?.unmount());
  root = undefined;
  host?.remove();
}

const titles = () => [...host.querySelectorAll("tbody tr .row-title")].map((a) => a.textContent);

afterEach(() => {
  close();
  sessionStorage.clear();
});

describe("the Sessions page", () => {
  it("keeps the shown forks when the page is opened again", async () => {
    await open();
    expect(titles()).toEqual(["parent", "plain"]);
    await act(async () => { host.querySelector<HTMLButtonElement>("button.tree-toggle")!.click(); });
    expect(titles()).toEqual(["parent", "fork", "plain"]);
    expect(sessionStorage.getItem("bobos.console.sessions.expanded.payments")).toBe('["parent"]');
    // Away (a session opened) and back: a new page, the same choice.
    close();
    await open();
    expect(titles()).toEqual(["parent", "fork", "plain"]);
    expect(host.querySelector("button.tree-toggle")!.getAttribute("aria-expanded")).toBe("true");
  });
});
