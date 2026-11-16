// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CallerContext } from "../src/components/Layout";
import type { Caller } from "../src/lib/access";
import { ApiError, type Api, type Memory, type MemoryStore, type MemoryVersion, type NewSession } from "../src/lib/api";
import { ApiContext } from "../src/lib/hooks";
import { buildTranscript } from "../src/lib/transcript";
import { MemoryStorePage, MemoryStores } from "../src/pages/Memory";
import { MemoryEventRow } from "../src/pages/SessionView";
import { NewSessionDialog } from "../src/pages/Sessions";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
// jsdom has no CSS.escape, which an open Select uses.
(globalThis as { CSS?: { escape: (s: string) => string } }).CSS ??= { escape: (s: string) => s.replace(/[^\w-]/g, "\\$&") };

const ADMIN: Caller = { project: "p", role: "admin", member: { id: "key_ada", name: "ada" }, installation: false, legacy: false };
const MEMBER: Caller = { ...ADMIN, role: "member", member: { id: "key_bob", name: "bob" } };

const store = (name: string, over: Partial<MemoryStore> = {}): MemoryStore => ({
  id: `memstore_${name}0123`, name, description: "", memories: 0, bytes: 0, created_by: "ada",
  created_at: new Date(Date.now() - 60_000).toISOString(), updated_at: new Date().toISOString(), archived_at: null, ...over,
});

const sha = (s: string) => `sha-${s.length}-${s.slice(0, 8)}`;

/** A fake of the memory part of the API, with one store and a few memories. */
function fakeApi(stores: MemoryStore[] = [store("team-notes", { description: "Lessons." }), store("old", { archived_at: "2026-11-01T00:00:00Z" })]) {
  const list = [...stores];
  const files = new Map<string, Memory>();
  const versions: MemoryVersion[] = [];
  let seq = 0;
  const write = (path: string, content: string, op: "create" | "update", member = "ada", session: string | null = null) => {
    const id = `memver_${++seq}`;
    const m: Memory = { path, content, size: content.length, sha256: sha(content), version: id, updated_at: new Date().toISOString() };
    files.set(path, m);
    versions.unshift({ id, memory_id: `mem_${path}`, path, operation: op, sha256: m.sha256, size: m.size, session_id: session, member: session ? null : member,
      created_at: new Date().toISOString(), redacted_at: null, content });
    return m;
  };
  write("/lessons/testing.md", "# Testing\n\nRun **npm test**.", "create", "ada", null);
  write("/lessons/testing.md", "# Testing\n\nRun **npm test** first.", "update", "ada", "sesn_abc");
  write("/readme.md", "Hello", "create");
  const api = {
    memoryStores: vi.fn(async (archived = false) => list.filter((s) => archived || !s.archived_at).map((s) => ({ ...s }))),
    memoryStore: vi.fn(async (name: string) => ({ ...list.find((s) => s.name === name)!, memories: files.size })),
    applyMemoryStore: vi.fn(async (body: { name: string; description?: string }, dry = false) => {
      const found = list.find((s) => s.name === body.name);
      const action = !found ? "create" : found.description === (body.description ?? "") ? "unchanged" : "update";
      if (!dry) {
        if (found) found.description = body.description ?? "";
        else list.push(store(body.name, { description: body.description ?? "" }));
      }
      return { store: list.find((s) => s.name === body.name) ?? store(body.name), action, ...(dry ? { dry_run: true } : {}) };
    }),
    archiveMemoryStore: vi.fn(async (name: string) => Object.assign(list.find((s) => s.name === name)!, { archived_at: new Date().toISOString() })),
    deleteMemoryStore: vi.fn(async (_name: string): Promise<void> => {
      throw new ApiError("Memory store 'team-notes' is attached to 1 session(s) that are not ended; archive them first", 409, "store_in_use");
    }),
    memories: vi.fn(async () => [...files.values()].sort((a, b) => a.path.localeCompare(b.path)).map(({ content: _c, ...m }) => m)),
    memory: vi.fn(async (_name: string, path: string) => {
      const m = files.get(path);
      if (!m) throw new ApiError("not found", 404, "not_found");
      return { ...m };
    }),
    putMemory: vi.fn(async (_name: string, path: string, content: string, precondition?: string) => {
      const current = files.get(path);
      if (precondition && current?.sha256 !== precondition) throw new ApiError(`Memory '${path}' changed`, 409, "precondition_failed");
      return write(path, content, current ? "update" : "create");
    }),
    deleteMemory: vi.fn(async (_name: string, path: string) => { files.delete(path); }),
    memoryVersions: vi.fn(async (_name: string, path?: string) => versions.filter((v) => !path || v.path === path).map(({ content: _c, ...v }) => v)),
    memoryVersion: vi.fn(async (_name: string, id: string) => ({ ...versions.find((v) => v.id === id)! })),
    restoreMemoryVersion: vi.fn(async (_name: string, id: string) => {
      const v = versions.find((x) => x.id === id)!;
      return write(v.path, v.content!, "update");
    }),
    redactMemoryVersion: vi.fn(async () => { throw new ApiError("Version is the current content", 409, "version_is_head"); }),
    // For the new-session dialog.
    agents: vi.fn(async () => [{ id: "hello", name: "hello", description: "", version: 2, updated_at: null, archived: false }]),
    agentVersions: vi.fn(async () => [{ version: 2, created_at: null }]),
    environments: vi.fn(async () => [{ name: "default", image: "i", status: "ready" as const }]),
    usableSecrets: vi.fn(async () => [{ name: "BOB_API_KEY", updated_at: "" }]),
    startSession: vi.fn(async (_body: NewSession) => ({ id: "sesn_new" })),
  };
  return { api, files, versions, list, write };
}

let root: Root | undefined;
let host: HTMLDivElement;

async function render(api: ReturnType<typeof fakeApi>["api"], path = "/memory", caller: Caller = ADMIN) {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  const router = createMemoryRouter([
    { path: "/memory", element: <MemoryStores /> },
    { path: "/memory/:name", element: <MemoryStorePage /> },
    { path: "/new", element: <NewSessionDialog onClose={() => undefined} /> },
    { path: "/sessions/:id", element: <div>session page</div> },
  ], { initialEntries: [path] });
  await act(async () => {
    root!.render(
      <ApiContext.Provider value={api as unknown as Api}>
        <CallerContext.Provider value={caller}>
          <RouterProvider router={router} />
        </CallerContext.Provider>
      </ApiContext.Provider>,
    );
  });
  await until(() => !host.querySelector(".loading"));
  return router;
}

async function until(ok: () => unknown) {
  for (let i = 0; i < 150; i++) {
    if (ok()) return;
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
  }
  throw new Error("timed out");
}

const text = () => document.body.textContent ?? "";
const button = (label: string, within: ParentNode = document.body) => [...within.querySelectorAll("button")].find((b) => b.textContent?.trim() === label)!;
const click = (el: Element) => act(async () => { (el as HTMLElement).click(); });

async function type(el: HTMLInputElement | HTMLTextAreaElement, value: string) {
  const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  await act(async () => {
    Object.getOwnPropertyDescriptor(proto, "value")!.set!.call(el, value);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

/** Choose an option of the Select named `label`. */
async function choose(label: string, option: string) {
  const trigger = document.querySelector<HTMLButtonElement>(`[role=combobox][aria-label="${label}"]`)!;
  await act(async () => { trigger.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, button: 0 })); });
  const opt = [...document.querySelectorAll("[role=option]")].find((o) => o.textContent?.includes(option))!;
  await click(opt);
}

afterEach(() => {
  act(() => root?.unmount());
  root = undefined;
  host?.remove();
  document.body.innerHTML = "";
});

describe("the memory store list", () => {
  it("lists the active stores, searches, and shows archived ones with the status filter", async () => {
    const { api } = fakeApi();
    await render(api);
    expect(api.memoryStores).toHaveBeenCalledWith(false);
    const rows = () => [...host.querySelectorAll("tbody tr")].map((r) => r.textContent);
    expect(rows()).toHaveLength(1);
    expect(rows()[0]).toContain("memstore_team-notes0123");
    expect(rows()[0]).toContain("1m ago");

    await type(host.querySelector<HTMLInputElement>("input[type=search]")!, "nothing");
    expect(text()).toContain("No memory stores match the filters");
    await type(host.querySelector<HTMLInputElement>("input[type=search]")!, "");

    await choose("Status", "Archived");
    await until(() => api.memoryStores.mock.calls.some((c) => c[0] === true) && rows().length === 1 && rows()[0]?.includes("old"));
    expect(rows()[0]).toContain("archived");
  });

  it("opens the side panel on a row click, with a Rendered and an API view", async () => {
    const { api } = fakeApi();
    await render(api);
    await click(host.querySelector("tbody tr")!);
    const panel = host.querySelector<HTMLElement>(".side-panel")!;
    expect(panel.textContent).toContain("Lessons.");
    expect(panel.querySelector("a[href='/memory/team-notes']")).not.toBeNull();
    await click(button("API", panel));
    expect(panel.querySelector(".code-block")!.textContent).toContain('"id": "memstore_team-notes0123"');
  });

  it("creates a store after a dry run, and refuses a name that exists", async () => {
    const { api } = fakeApi();
    const router = await render(api);
    await click(button("Create memory store"));
    const dialog = document.querySelector<HTMLElement>(".modal")!;
    await type(dialog.querySelector("input")!, "team-notes");
    await click(button("Create memory store", dialog));
    await until(() => text().includes("already exists"));
    expect(api.applyMemoryStore).toHaveBeenCalledTimes(1);
    expect(api.applyMemoryStore.mock.calls[0][1]).toBe(true);

    await type(dialog.querySelector("input")!, "Repo Notes");
    expect(dialog.querySelector<HTMLInputElement>("input")!.value).toBe("repo notes");
    expect(dialog.textContent).toContain("Use 1 to 63 lowercase letters");
    await type(dialog.querySelector("input")!, "repo-notes");
    await type(dialog.querySelector("textarea")!, "How this repo works");
    await click(button("Create memory store", dialog));
    await until(() => router.state.location.pathname === "/memory/repo-notes");
    expect(api.applyMemoryStore).toHaveBeenLastCalledWith({ name: "repo-notes", description: "How this repo works" });
  });

  it("explains a 409 store_in_use when an admin deletes a store, and hides nothing from a member", async () => {
    const { api } = fakeApi();
    await render(api);
    await click(host.querySelector("[aria-label='Actions for team-notes']")!);
    await click(button("Delete"));
    await click(button("Delete", document.querySelector(".modal")!));
    await until(() => text().includes("cannot be deleted. Archive those sessions first"));
    expect(text()).toContain("store_in_use");
  });

  it("disables Delete for a member and Archive for a member who did not create the store", async () => {
    const { api } = fakeApi();
    await render(api, "/memory", MEMBER);
    await click(host.querySelector("[aria-label='Actions for team-notes']")!);
    expect(button("Delete").disabled).toBe(true);
    expect(button("Archive").disabled).toBe(true);
    expect(button("Open").disabled).toBe(false);
  });
});

describe("the store page", () => {
  it("builds the tree from the paths and shows a memory rendered or raw", async () => {
    const { api } = fakeApi();
    await render(api, "/memory/team-notes");
    expect(text()).toContain("Select a memory");
    const tree = host.querySelector(".memory-tree")!;
    expect([...tree.querySelectorAll(".tree-name")].map((n) => n.textContent)).toEqual(["lessons", "testing.md", "readme.md"]);
    await click([...tree.querySelectorAll("button")].find((b) => b.textContent === "testing.md")!);
    await until(() => host.querySelector(".memory-rendered h1"));
    expect(host.querySelector(".memory-rendered strong")!.textContent).toBe("npm test");
    await click(button("Raw"));
    expect(host.querySelector(".memory-raw")!.textContent).toContain("# Testing");
    // A folder closes and opens.
    await click([...tree.querySelectorAll("button")].find((b) => b.textContent?.includes("lessons"))!);
    expect([...tree.querySelectorAll(".tree-name")].map((n) => n.textContent)).toEqual(["lessons", "readme.md"]);
  });

  it("saves an edit with the sha256 it started from, and keeps the text on a precondition conflict", async () => {
    const { api, write } = fakeApi();
    await render(api, "/memory/team-notes?path=%2Freadme.md");
    await until(() => text().includes("Hello"));
    await click(button("Edit"));
    const editor = host.querySelector<HTMLTextAreaElement>(".memory-editor")!;
    await type(editor, "Hello, world");
    // Another writer changes the memory first.
    write("/readme.md", "Hello from a session", "update", "", "sesn_other");
    await click(button("Save"));
    await until(() => text().includes("This memory changed since you opened it"));
    expect(api.putMemory).toHaveBeenLastCalledWith("team-notes", "/readme.md", "Hello, world", sha("Hello"));
    expect(host.querySelector<HTMLTextAreaElement>(".memory-editor")!.value).toBe("Hello, world");

    await click(button("Load the current version"));
    await until(() => text().includes("You loaded the current version"));
    expect(host.querySelector(".memory-content details")!.textContent).toContain("Hello from a session");
    await click(button("Save"));
    await until(() => !host.querySelector(".memory-editor"));
    expect(api.putMemory).toHaveBeenLastCalledWith("team-notes", "/readme.md", "Hello, world", sha("Hello from a session"));
    await until(() => text().includes("Hello, world"));
  });

  it("checks the path and the size before it adds a memory", async () => {
    const { api } = fakeApi();
    await render(api, "/memory/team-notes");
    await click(button("Add memory"));
    const dialog = document.querySelector<HTMLElement>(".modal")!;
    const path = dialog.querySelector<HTMLInputElement>("input")!;
    expect(path.value).toBe("/");
    const add = () => button("Add memory", dialog);
    expect(add().disabled).toBe(true);
    await type(path, "/a/../b.md");
    expect(dialog.textContent).toContain('may not have the part ".."');
    expect(add().disabled).toBe(true);
    await type(path, "/readme.md");
    expect(dialog.textContent).toContain("A memory with this path exists");
    await type(path, "/notes/new.md");
    await type(dialog.querySelector("textarea")!, "x".repeat(102_401));
    expect(dialog.textContent).toContain("A memory is at most 100 KB");
    expect(add().disabled).toBe(true);
    await type(dialog.querySelector("textarea")!, "New lesson");
    await click(add());
    await until(() => !document.querySelector(".modal"));
    expect(api.putMemory).toHaveBeenCalledWith("team-notes", "/notes/new.md", "New lesson");
    await until(() => text().includes("New lesson"));
    expect([...host.querySelectorAll(".tree-name")].map((n) => n.textContent)).toContain("new.md");
  });

  it("lists the versions with who made them, restores one, and explains a redact of the current version", async () => {
    const { api } = fakeApi();
    await render(api, "/memory/team-notes?path=%2Flessons%2Ftesting.md&view=history");
    await until(() => host.querySelector(".memory-history tbody"));
    const rows = () => [...host.querySelectorAll(".memory-history tbody tr")];
    expect(rows()).toHaveLength(2);
    expect(rows()[0].textContent).toContain("current");
    expect(rows()[0].querySelector("a[href='/sessions/sesn_abc']")).not.toBeNull();
    expect(rows()[1].textContent).toContain("ada");
    // The current version cannot be redacted or restored.
    expect(button("Redact", rows()[0]).disabled).toBe(true);
    expect(button("Restore", rows()[0])).toBeUndefined();

    // View the old version, then restore it.
    await click(rows()[1].querySelector(".version-toggle")!);
    await until(() => text().includes("Run **npm test**."));
    await click(button("Restore", rows()[1]));
    await click(button("Restore", document.querySelector(".modal")!));
    await until(() => !document.querySelector(".modal"));
    expect(api.restoreMemoryVersion).toHaveBeenCalledWith("team-notes", "memver_1");
    await until(() => rows().filter((r) => !r.classList.contains("version-detail")).length === 3);

    // The server refuses to redact the current version; the dialog explains why.
    const old = rows().filter((r) => !r.classList.contains("version-detail")).at(-1)!;
    await click(button("Redact", old));
    await click(button("Redact", document.querySelector(".modal")!));
    await until(() => text().includes("is the current content of the memory, so it cannot be redacted"));
  });

  it("is read only when the store is archived", async () => {
    const { api } = fakeApi([store("team-notes", { archived_at: "2026-11-01T00:00:00Z" })]);
    await render(api, "/memory/team-notes?path=%2Freadme.md");
    await until(() => text().includes("Hello"));
    expect(text()).toContain("This store is archived");
    expect(button("Add memory").disabled).toBe(true);
    expect(button("Edit").disabled).toBe(true);
    expect(button("Delete").disabled).toBe(true);
    expect(host.querySelector(".inline-edit")).toBeNull();
  });

  it("changes the description with an apply of the same name", async () => {
    const { api } = fakeApi();
    await render(api, "/memory/team-notes");
    await click(host.querySelector(".inline-edit")!);
    await type(host.querySelector<HTMLTextAreaElement>("textarea[aria-label=Description]")!, "Lessons the agents learned.");
    await click(button("Save"));
    await until(() => api.applyMemoryStore.mock.calls.length === 1);
    expect(api.applyMemoryStore).toHaveBeenCalledWith({ name: "team-notes", description: "Lessons the agents learned." });
  });
});

describe("attaching stores to a new session", () => {
  it("sends memory_stores with the chosen access", async () => {
    const { api } = fakeApi();
    await render(api, "/new");
    await until(() => document.querySelector("[aria-label='Attach a memory store']:not(:disabled)"));
    await choose("Attach a memory store", "team-notes");
    expect(document.querySelector(".memory-attach")!.textContent).toContain("team-notes");
    await choose("Access to team-notes", "Read only");
    await type(document.querySelector<HTMLTextAreaElement>("textarea")!, "Fix the tests");
    await click(button("Start session"));
    await until(() => api.startSession.mock.calls.length === 1);
    expect(api.startSession.mock.calls[0][0]).toMatchObject({ agent: "hello", message: "Fix the tests", memory_stores: [{ store: "team-notes", access: "read_only" }] });
  });

  it("sends no memory_stores without a choice", async () => {
    const { api } = fakeApi();
    await render(api, "/new");
    await until(() => document.querySelector("[aria-label='Attach a memory store']:not(:disabled)"));
    await type(document.querySelector<HTMLTextAreaElement>("textarea")!, "Hi");
    await click(button("Start session"));
    await until(() => api.startSession.mock.calls.length === 1);
    expect(api.startSession.mock.calls[0][0]).not.toHaveProperty("memory_stores");
  });
});

describe("memory events in the transcript", () => {
  it("names the store and the paths, with links to the memories", async () => {
    const t = buildTranscript([
      { seq: 1, session_id: "s", type: "memory.updated", created_at: "", data: { store: "notes", created: ["/a.md"], updated: [], deleted: ["/old.md"] } },
      { seq: 2, session_id: "s", type: "memory.refused", created_at: "", data: { store: "notes", path: "/big.md", reason: "larger than 100 KB" } },
      { seq: 3, session_id: "s", type: "memory.conflict", created_at: "", data: { store: "notes", path: "/a.md" } },
    ]);
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
    const router = createMemoryRouter([{ path: "/", element: <>{t.items.map((i) => <MemoryEventRow key={i.key} item={i as Parameters<typeof MemoryEventRow>[0]["item"]} />)}</> }]);
    await act(async () => root!.render(<RouterProvider router={router} />));
    const rows = [...host.querySelectorAll(".memory-event")].map((r) => r.textContent);
    expect(rows[0]).toContain("Memory saved in notes");
    expect(rows[0]).toContain("Created: /a.md");
    expect(rows[0]).toContain("Deleted: /old.md");
    expect(host.querySelector("a[href='/memory/notes?path=%2Fa.md']")).not.toBeNull();
    expect(rows[1]).toContain("not saved in notes: /big.md");
    expect(rows[1]).toContain("it is larger than 100 KB");
    expect(rows[2]).toContain("Memory conflict in notes: /a.md");
    expect(rows[2]).toContain("The store's version is kept");
  });
});
