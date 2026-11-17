// @vitest-environment jsdom
import { act, useState } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CallerContext } from "../src/components/Layout";
import type { Caller } from "../src/lib/access";
import type { Session } from "../src/lib/api";
import { expandedKey, loadExpanded, MAX_EXPANDED, saveExpanded, toggled } from "../src/lib/expanded";
import { sessionTree, visibleRows } from "../src/lib/sessionTree";
import { SessionTable } from "../src/pages/Sessions";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const ADA: Caller = { project: "p", role: "admin", member: { id: "key_ada", name: "ada" }, installation: false, legacy: false };

/** A session updated at minute `m` of the hour, forked from `parent` when given. */
function s(id: string, m: number, parent?: string): Session {
  return {
    id, title: id, agent: "pr-reviewer", agent_version: 1, environment: "default", repository: null, state: "idle",
    reason: "end_turn", pending_approvals: [], turns: 1, usage: {}, created_at: "2026-11-16T10:00:00Z",
    updated_at: `2026-11-16T10:${String(m).padStart(2, "0")}:00Z`, last_seq: 9,
    forked_from: parent ? { session: parent, seq: 9 } : null,
  } as unknown as Session;
}

const ids = (rows: { node: { session: Session }; depth: number }[]) => rows.map((r) => `${"  ".repeat(r.depth)}${r.node.session.id}`);

describe("the session tree", () => {
  it("nests forks under their parent, and forks of forks again", () => {
    const roots = sessionTree([s("a", 10), s("b", 20, "a"), s("c", 30, "b"), s("d", 5, "a"), s("e", 1)]);
    expect(roots.map((r) => r.session.id)).toEqual(["a", "e"]);
    expect(roots[0].children.map((c) => c.session.id)).toEqual(["b", "d"]);
    expect(roots[0].children[0].children.map((c) => c.session.id)).toEqual(["c"]);
    expect(ids(visibleRows(roots, new Set()))).toEqual(["a", "e"]);
    expect(ids(visibleRows(roots, new Set(["a"])))).toEqual(["a", "  b", "  d", "e"]);
    expect(ids(visibleRows(roots, new Set(["a", "b"])))).toEqual(["a", "  b", "    c", "  d", "e"]);
    // A collapsed parent hides its forks' forks too, also when those are expanded.
    expect(ids(visibleRows(roots, new Set(["b"])))).toEqual(["a", "e"]);
  });

  it("orders groups by their newest session, and forks by their own time", () => {
    // "old" is older than "mid", but its fork changed last: the group rises to the top.
    const roots = sessionTree([s("mid", 30), s("old", 10), s("fork-2", 20, "old"), s("fork-1", 40, "old")]);
    expect(roots.map((r) => [r.session.id, r.latest])).toEqual([["old", "2026-11-16T10:40:00Z"], ["mid", "2026-11-16T10:30:00Z"]]);
    expect(roots[0].children.map((c) => c.session.id)).toEqual(["fork-1", "fork-2"]);
    // Equal times keep the order of the list.
    expect(sessionTree([s("x", 5), s("y", 5)]).map((r) => r.session.id)).toEqual(["x", "y"]);
  });

  it("shows a fork whose parent is not in the list as a top-level session", () => {
    const roots = sessionTree([s("orphan", 50, "gone"), s("a", 10), s("self", 20, "self")]);
    expect(roots.map((r) => r.session.id)).toEqual(["orphan", "self", "a"]);
    // A loop of parents (which the server never makes) does not hide its sessions.
    expect(sessionTree([s("p", 1, "q"), s("q", 2, "p")]).map((r) => r.session.id)).toEqual(["q", "p"]);
  });
});

let root: Root | undefined;
let host: HTMLDivElement;

function Harness({ sessions }: { sessions: Session[] }) {
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(() => new Set());
  const toggle = (id: string) => setExpanded((old) => {
    const next = new Set(old);
    if (!next.delete(id)) next.add(id);
    return next;
  });
  return <SessionTable sessions={sessions} expanded={expanded} onToggle={toggle} />;
}

async function render(sessions: Session[]) {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  const ui = (list: Session[]) => (
    <MemoryRouter><CallerContext.Provider value={ADA}><Harness sessions={list} /></CallerContext.Provider></MemoryRouter>
  );
  await act(async () => { root!.render(ui(sessions)); });
  return (list: Session[]) => act(async () => { root!.render(ui(list)); });
}

const titles = () => [...host.querySelectorAll("tbody tr .row-title")].map((a) => a.textContent);
const toggles = () => [...host.querySelectorAll<HTMLButtonElement>("button.tree-toggle")];

afterEach(() => {
  act(() => root?.unmount());
  root = undefined;
  host?.remove();
});

describe("the sessions table with forks", () => {
  it("shows forks when the parent's chevron is pressed, and keeps them open across a refresh", async () => {
    const list = [s("parent", 10), s("fork-a", 20, "parent"), s("fork-b", 15, "parent"), s("plain", 5)];
    const rerender = await render(list);
    expect(titles()).toEqual(["parent", "plain"]);
    expect(host.textContent).toContain("2 forks");
    const [chevron] = toggles();
    expect(toggles().length).toBe(1);
    expect(chevron.getAttribute("aria-expanded")).toBe("false");
    expect(chevron.getAttribute("aria-label")).toBe("Show the forks of parent");
    await act(async () => { chevron.click(); });
    expect(titles()).toEqual(["parent", "fork-a", "fork-b", "plain"]);
    expect(chevron.getAttribute("aria-expanded")).toBe("true");
    expect(host.querySelectorAll("tr.row-fork .tree-marker").length).toBe(2);
    // The link still opens the session; the chevron is a button of its own.
    expect(host.querySelector("tbody tr .row-title")!.getAttribute("href")).toBe("/sessions/parent");
    // The next poll returns new objects: the forks stay shown.
    await rerender(list.map((x) => ({ ...x })));
    expect(titles()).toEqual(["parent", "fork-a", "fork-b", "plain"]);
    await act(async () => { toggles()[0].click(); });
    expect(titles()).toEqual(["parent", "plain"]);
  });

  it("indents a fork of a fork one more level", async () => {
    await render([s("a", 1), s("b", 2, "a"), s("c", 3, "b")]);
    await act(async () => { toggles()[0].click(); });
    await act(async () => { toggles()[1].click(); });
    expect(titles()).toEqual(["a", "b", "c"]);
    expect(host.textContent).toContain("1 fork");
    const pad = [...host.querySelectorAll<HTMLElement>("tbody tr .tree-cell")].map((c) => c.style.paddingLeft);
    expect(pad).toEqual(["", "4px", "24px"]);
  });
});

describe("the kept choice of shown forks", () => {
  afterEach(() => sessionStorage.clear());

  it("is kept per project in sessionStorage, newest last, at most 200", () => {
    expect(loadExpanded("payments")).toEqual(new Set());
    let ids = toggled(new Set(), "a");
    ids = toggled(ids, "b");
    saveExpanded("payments", ids);
    expect(sessionStorage.getItem("bobos.console.sessions.expanded.payments")).toBe('["a","b"]');
    expect(loadExpanded("payments")).toEqual(new Set(["a", "b"]));
    expect(loadExpanded("default")).toEqual(new Set());
    saveExpanded("payments", toggled(ids, "a"));
    expect([...loadExpanded("payments")]).toEqual(["b"]);
    const many = new Set(Array.from({ length: MAX_EXPANDED + 5 }, (_, i) => `s${i}`));
    saveExpanded("payments", many);
    const kept = [...loadExpanded("payments")];
    expect(kept.length).toBe(MAX_EXPANDED);
    expect(kept[0]).toBe("s5");
    expect(kept.at(-1)).toBe(`s${MAX_EXPANDED + 4}`);
  });

  it("ignores bad stored data and works without storage", () => {
    sessionStorage.setItem(expandedKey("p"), "{not json");
    expect(loadExpanded("p")).toEqual(new Set());
    sessionStorage.setItem(expandedKey("p"), JSON.stringify(["a", 3, null, "b"]));
    expect(loadExpanded("p")).toEqual(new Set(["a", "b"]));
    const get = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
    const set = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
    expect(loadExpanded("p")).toEqual(new Set());
    expect(() => saveExpanded("p", new Set(["x"]))).not.toThrow();
    get.mockRestore();
    set.mockRestore();
  });
});
