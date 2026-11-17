// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { CallerContext } from "../src/components/Layout";
import { ScrollTable } from "../src/components/ScrollTable";
import type { Caller } from "../src/lib/access";
import type { Api, Session } from "../src/lib/api";
import { ApiContext } from "../src/lib/hooks";
import { readPlace, tableKey } from "../src/lib/kept";
import { Sessions } from "../src/pages/Sessions";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const ADA: Caller = { project: "payments", role: "admin", member: { id: "key_ada", name: "ada" }, installation: false, legacy: false };
const KEY = tableKey("payments", "numbers");

// jsdom does no layout: keep each element's scrollTop as set.
const tops = new WeakMap<Element, number>();
const real = Object.getOwnPropertyDescriptor(Element.prototype, "scrollTop");
beforeAll(() => {
  Object.defineProperty(Element.prototype, "scrollTop", {
    configurable: true,
    get() { return tops.get(this) ?? 0; },
    set(v: number) { tops.set(this, v); },
  });
});
afterAll(() => {
  if (real) Object.defineProperty(Element.prototype, "scrollTop", real);
});

let root: Root | undefined;
let host: HTMLDivElement;

async function mount(node: React.ReactNode) {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => { root!.render(<CallerContext.Provider value={ADA}>{node}</CallerContext.Provider>); });
}

function unmount() {
  act(() => root?.unmount());
  root = undefined;
  host?.remove();
}

afterEach(() => {
  unmount();
  sessionStorage.clear();
});

const range = (n: number) => Array.from({ length: n }, (_, i) => i + 1);
const table = (items: number[], pageKey: unknown = "all") => (
  <ScrollTable id="numbers" label="Numbers" items={items} pageKey={pageKey}
    head={<tr><th>N</th></tr>} row={(n) => <tr key={n}><td>{n}</td></tr>} />
);
const box = () => host.querySelector(".pager-box")?.textContent;
const area = () => host.querySelector<HTMLElement>(".table-scroll")!;
const first = () => host.querySelector("tbody td")!.textContent;

async function scrollTo(top: number) {
  await act(async () => {
    area().scrollTop = top;
    area().dispatchEvent(new Event("scroll"));
  });
}

describe("a table's kept place", () => {
  it("comes back at the same page and scroll offset", async () => {
    await mount(table(range(60)));
    await act(async () => { host.querySelector<HTMLButtonElement>("button[aria-label='Next page']")!.click(); });
    await scrollTo(180);
    expect(readPlace(KEY)).toEqual({ page: 1, top: 180, filters: '"all"' });
    unmount();
    await mount(table(range(60)));
    expect(box()).toBe("2/3");
    expect(first()).toBe("26");
    expect(area().scrollTop).toBe(180);
  });

  it("shows the last page of a list that got shorter", async () => {
    await mount(table(range(80)));
    await act(async () => { host.querySelector<HTMLButtonElement>("button[aria-label='Next page']")!.click(); });
    await act(async () => { host.querySelector<HTMLButtonElement>("button[aria-label='Next page']")!.click(); });
    expect(box()).toBe("3/4");
    unmount();
    await mount(table(range(40)));
    expect(box()).toBe("2/2");
    expect(first()).toBe("26");
  });

  it("starts at the first page and the top when the filters changed", async () => {
    await mount(table(range(60), "agent=a"));
    await act(async () => { host.querySelector<HTMLButtonElement>("button[aria-label='Next page']")!.click(); });
    await scrollTo(90);
    unmount();
    // Kept for other filters: not used.
    await mount(table(range(60), "agent=b"));
    expect(box()).toBe("1/3");
    expect(area().scrollTop).toBe(0);
    // A filter change on the page: back to the first page and the top, and kept so.
    await act(async () => { host.querySelector<HTMLButtonElement>("button[aria-label='Next page']")!.click(); });
    await scrollTo(50);
    await act(async () => { root!.render(<CallerContext.Provider value={ADA}>{table(range(60), "agent=c")}</CallerContext.Provider>); });
    expect(box()).toBe("1/3");
    expect(area().scrollTop).toBe(0);
    expect(readPlace(KEY)).toEqual({ page: 0, top: 0, filters: '"agent=c"' });
  });

  it("works without storage", async () => {
    const get = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
    const set = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
    await mount(table(range(60)));
    await act(async () => { host.querySelector<HTMLButtonElement>("button[aria-label='Next page']")!.click(); });
    await scrollTo(30);
    expect(box()).toBe("2/3");
    get.mockRestore();
    set.mockRestore();
  });
});

function s(id: string, m: number, agent = "pr-reviewer"): Session {
  return {
    id, title: id, agent, agent_version: 1, environment: "default", repository: null, state: "idle",
    reason: "end_turn", pending_approvals: [], turns: 1, usage: {}, created_at: "2026-11-16T10:00:00Z",
    updated_at: `2026-11-16T${String(10 + Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}:00Z`,
    last_seq: 9, forked_from: null,
  } as unknown as Session;
}

describe("the Sessions page", () => {
  it("keeps its filters and its page when it is opened from the menu again", async () => {
    const all = range(40).map((n) => s(`t${n}`, n, n % 2 ? "pr-reviewer" : "hello"));
    const api = {
      sessions: vi.fn(async (q: { agent?: string }) => all.filter((x) => !q.agent || x.agent === q.agent)),
      agents: vi.fn(async () => []),
      usableSecrets: vi.fn(async () => [{ name: "BOB_API_KEY", updated_at: "" }]),
    };
    const open = async (url: string) => {
      const router = createMemoryRouter([{ path: "/sessions", element: <Sessions /> }], { initialEntries: [url] });
      await mount(<ApiContext.Provider value={api as unknown as Api}><RouterProvider router={router} /></ApiContext.Provider>);
      for (let i = 0; i < 50 && !host.querySelector("tbody"); i++) {
        await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
      }
      return router;
    };
    let router = await open("/sessions?limit=200");
    expect(box()).toBe("1/2");
    await act(async () => { host.querySelector<HTMLButtonElement>("button[aria-label='Next page']")!.click(); });
    await scrollTo(75);
    unmount();
    // The menu link has no filters: the page gets the kept ones, and the same page and offset.
    router = await open("/sessions");
    expect(router.state.location.search).toBe("?limit=200");
    expect(api.sessions).toHaveBeenLastCalledWith(expect.objectContaining({ limit: 200 }));
    expect(box()).toBe("2/2");
    expect(area().scrollTop).toBe(75);
    unmount();
    // Other filters in the URL: their own list, from page 1.
    await open("/sessions?agent=hello");
    expect(host.querySelector(".pager")).toBeNull();
    expect(area().scrollTop).toBe(0);
  });
});
