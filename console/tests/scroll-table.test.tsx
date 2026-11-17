// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it } from "vitest";
import { CallerContext } from "../src/components/Layout";
import { ScrollTable } from "../src/components/ScrollTable";
import type { Caller } from "../src/lib/access";
import type { Session } from "../src/lib/api";
import { PAGE_SIZE, pageOf } from "../src/lib/paging";
import { SessionTable } from "../src/pages/Sessions";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const range = (n: number) => Array.from({ length: n }, (_, i) => i + 1);

describe("paging", () => {
  it("cuts the items into pages of 25 and clamps the page", () => {
    expect(PAGE_SIZE).toBe(25);
    expect(pageOf(range(60), 0)).toEqual({ items: range(25), page: 0, pages: 3 });
    expect(pageOf(range(60), 2).items).toEqual(range(60).slice(50));
    // A list that got shorter shows its last page; a bad page number is the first page.
    expect(pageOf(range(30), 5)).toMatchObject({ page: 1, pages: 2 });
    expect(pageOf(range(30), -3).page).toBe(0);
    expect(pageOf(range(30), Number.NaN).page).toBe(0);
    expect(pageOf([], 0)).toEqual({ items: [], page: 0, pages: 1 });
    expect(pageOf(range(25), 0).pages).toBe(1);
    expect(pageOf(range(10), 1, 4)).toEqual({ items: [5, 6, 7, 8], page: 1, pages: 3 });
  });
});

let root: Root | undefined;
let host: HTMLDivElement;

async function render(node: React.ReactNode) {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => { root!.render(node); });
  return (next: React.ReactNode) => act(async () => { root!.render(next); });
}

afterEach(() => {
  act(() => root?.unmount());
  root = undefined;
  host?.remove();
});

const cells = () => [...host.querySelectorAll("tbody td")].map((td) => td.textContent);
const box = () => host.querySelector(".pager-box")!.textContent;
const prev = () => host.querySelector<HTMLButtonElement>("button[aria-label='Previous page']")!;
const next = () => host.querySelector<HTMLButtonElement>("button[aria-label='Next page']")!;
const click = (el: HTMLElement) => act(async () => { el.click(); });

function numbers(items: number[], pageKey?: unknown) {
  return (
    <ScrollTable label="Numbers" items={items} pageKey={pageKey}
      head={<tr><th>N</th></tr>} row={(n) => <tr key={n}><td>{n}</td></tr>} />
  );
}

describe("the scroll table", () => {
  it("pins the header, scrolls the body, and pages with ‹ 1/2 ›", async () => {
    const rerender = await render(numbers(range(30)));
    expect(host.querySelector(".table-card thead th")!.textContent).toBe("N");
    const area = host.querySelector<HTMLElement>(".table-scroll")!;
    expect(area.tabIndex).toBe(0);
    expect(area.getAttribute("role")).toBe("region");
    expect(area.getAttribute("aria-label")).toBe("Numbers");
    expect(cells()).toEqual(range(25).map(String));
    expect(box()).toBe("1/2");
    expect(prev().disabled).toBe(true);
    expect(next().disabled).toBe(false);
    await click(next());
    expect(cells()).toEqual(["26", "27", "28", "29", "30"]);
    expect(box()).toBe("2/2");
    expect(next().disabled).toBe(true);
    // A refresh with the same key keeps the page; a shorter list shows its last page.
    await rerender(numbers(range(31)));
    expect(box()).toBe("2/2");
    await rerender(numbers(range(20)));
    // One page: no page indicator at all.
    expect(host.querySelector(".pager")).toBeNull();
    await rerender(numbers(range(25)));
    expect(host.querySelector(".pager")).toBeNull();
    await rerender(numbers(range(26)));
    expect(box()).toBe("2/2"); // the page it was on, now there again
  });

  it("goes back to the first page when the key changes", async () => {
    const rerender = await render(numbers(range(60), "a"));
    await click(next());
    await click(next());
    expect(box()).toBe("3/3");
    await rerender(numbers(range(60), "a"));
    expect(box()).toBe("3/3");
    await rerender(numbers(range(60), "b"));
    expect(box()).toBe("1/3");
  });

  it("shows a bar, rows before the paged rows, and an empty state", async () => {
    const rerender = await render(
      <ScrollTable label="Things" items={[] as number[]} bar={<button type="button">Create</button>}
        head={<tr><th>N</th></tr>} row={(n) => <tr key={n}><td>{n}</td></tr>} empty={<p>Nothing yet</p>} />,
    );
    expect(host.querySelector(".table-bar")!.textContent).toBe("Create");
    expect(host.textContent).toContain("Nothing yet");
    expect(host.querySelector(".pager")).toBeNull();
    expect(host.querySelector("table")).toBeNull();
    await rerender(
      <ScrollTable label="Things" items={[] as number[]} head={<tr><th>N</th></tr>} row={(n) => <tr key={n}><td>{n}</td></tr>}
        before={<tr><td>draft</td></tr>} empty={<p>Nothing yet</p>} />,
    );
    expect(cells()).toEqual(["draft"]);
  });
});

const ADA: Caller = { project: "p", role: "admin", member: { id: "key_ada", name: "ada" }, installation: false, legacy: false };

function session(id: string, m: number, parent?: string): Session {
  return {
    id, title: id, agent: "pr-reviewer", agent_version: 1, environment: "default", repository: null, state: "idle",
    reason: "end_turn", pending_approvals: [], turns: 1, usage: {}, created_at: "2026-11-16T10:00:00Z",
    updated_at: `2026-11-16T${String(10 + Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}:00Z`, last_seq: 9,
    forked_from: parent ? { session: parent, seq: 9 } : null,
  } as unknown as Session;
}

describe("sessions with forks across pages", () => {
  it("counts a fork group as one row and never splits it", async () => {
    // 30 top-level sessions, newest first: t30 … t1. The 25th of them (t6) has 3 forks.
    const list = [...range(30).map((n) => session(`t${n}`, n * 2)),
      session("f1", 11, "t6"), session("f2", 10, "t6"), session("f3", 9, "t6")];
    const table = (expanded: Set<string>) => (
      <MemoryRouter><CallerContext.Provider value={ADA}>
        <SessionTable sessions={list} expanded={expanded} onToggle={() => undefined} />
      </CallerContext.Provider></MemoryRouter>
    );
    const rerender = await render(table(new Set()));
    const titles = () => [...host.querySelectorAll("tbody .row-title")].map((a) => a.textContent);
    expect(box()).toBe("1/2");
    expect(titles().length).toBe(25);
    expect(titles().at(-1)).toBe("t6");
    // Expanded, the group stays whole on page 1: 25 groups, 28 rows; page 2 has the other 5.
    await rerender(table(new Set(["t6"])));
    expect(box()).toBe("1/2");
    expect(titles().length).toBe(28);
    expect(titles().slice(-4)).toEqual(["t6", "f1", "f2", "f3"]);
    await click(next());
    expect(titles()).toEqual(["t5", "t4", "t3", "t2", "t1"]);
  });
});
