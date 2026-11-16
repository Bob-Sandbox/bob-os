import { describe, expect, it } from "vitest";
import type { Caller } from "../src/lib/access";
import { ApiError, type MemoryStore, type SessionEvent } from "../src/lib/api";
import { newSessionBody } from "../src/lib/git";
import {
  archiveBlock, attachmentsBody, buildTree, contentError, explainMemoryError, filterStores, memoryPathError, memoryUrlPath, parentFolders, storeNameError, utf8Bytes,
} from "../src/lib/memory";
import { buildTranscript, refusalText } from "../src/lib/transcript";

const store = (name: string, over: Partial<MemoryStore> = {}): MemoryStore => ({
  id: `memstore_${name}`, name, description: "", memories: 0, bytes: 0, created_by: "ada",
  created_at: "2026-11-16T10:00:00Z", updated_at: "2026-11-16T10:00:00Z", archived_at: null, ...over,
});

describe("memory paths", () => {
  it("accepts the contract's paths and explains the others", () => {
    for (const ok of ["/a.md", "/lessons/testing.md", "/A-b_c.1/x", `/${"a/".repeat(15)}b`]) expect(memoryPathError(ok)).toBeUndefined();
    expect(memoryPathError("a.md")).toMatch(/start with \//);
    expect(memoryPathError("/")).toMatch(/file name/);
    expect(memoryPathError("/a/")).toMatch(/file name/);
    expect(memoryPathError("/a//b")).toMatch(/empty part/);
    expect(memoryPathError("/a/../b")).toMatch(/"\.\."/);
    expect(memoryPathError("/./b")).toMatch(/"\."/);
    expect(memoryPathError("/.bobos-memory-store")).toMatch(/\.bobos/);
    expect(memoryPathError("/a b.md")).toMatch(/only letters/);
    expect(memoryPathError(`/${"a/".repeat(16)}b`)).toMatch(/16 parts/);
    expect(memoryPathError(`/${"a".repeat(512)}`)).toMatch(/512/);
  });

  it("builds the URL path segment by segment, and refuses a path that is not valid", () => {
    expect(memoryUrlPath("/lessons/testing.md")).toBe("lessons/testing.md");
    expect(() => memoryUrlPath("/a/../../etc")).toThrow(/Invalid memory path/);
  });

  it("checks the store name", () => {
    expect(storeNameError("team-notes")).toBeUndefined();
    expect(storeNameError("")).toBeUndefined();
    expect(storeNameError("Team")).toBeDefined();
    expect(storeNameError("-a")).toBeDefined();
  });

  it("counts the size in UTF-8 bytes", () => {
    expect(utf8Bytes("é")).toBe(2);
    expect(contentError("a".repeat(102_400))).toBeUndefined();
    expect(contentError("é".repeat(51_201))).toMatch(/100 KB/);
    expect(contentError("a\u0000b")).toMatch(/NUL/);
  });
});

describe("buildTree", () => {
  it("makes folders from the slashes, folders first, sorted by name", () => {
    const tree = buildTree(["/z.md", "/lessons/b.md", "/lessons/a.md", "/a.md", "/lessons/deep/x.md"]);
    expect(tree.map((n) => [n.name, n.file])).toEqual([["lessons", false], ["a.md", true], ["z.md", true]]);
    const lessons = tree[0];
    expect(lessons.path).toBe("/lessons/");
    expect(lessons.children.map((n) => n.path)).toEqual(["/lessons/deep/", "/lessons/a.md", "/lessons/b.md"]);
    expect(lessons.children[0].children[0]).toMatchObject({ name: "x.md", path: "/lessons/deep/x.md", file: true });
  });

  it("keeps a file and a folder of the same name apart", () => {
    const tree = buildTree(["/a", "/a/b"]);
    expect(tree.map((n) => [n.path, n.file])).toEqual([["/a/", false], ["/a", true]]);
    expect(tree[0].children.map((n) => n.path)).toEqual(["/a/b"]);
  });

  it("names the folders that hold a path", () => {
    expect(parentFolders("/a/b/c.md")).toEqual(["/a/", "/a/b/"]);
    expect(parentFolders("/c.md")).toEqual([]);
  });
});

describe("the store list", () => {
  const now = Date.parse("2026-11-16T12:00:00Z");
  const stores = [
    store("team-notes"),
    store("old", { archived_at: "2026-11-16T11:00:00Z", created_at: "2026-10-01T00:00:00Z" }),
    store("repo-conventions", { created_at: "2026-11-10T00:00:00Z" }),
  ];
  const names = (f: Partial<Parameters<typeof filterStores>[1]>) =>
    filterStores(stores, { query: "", status: "all", created: "all", ...f }, now).map((s) => s.name);

  it("searches part of the name or the exact id", () => {
    expect(names({ query: "notes" })).toEqual(["team-notes"]);
    expect(names({ query: "memstore_old" })).toEqual(["old"]);
    expect(names({ query: "memstore_ol" })).toEqual([]);
  });

  it("filters by status and by creation time", () => {
    expect(names({ status: "active" })).toEqual(["team-notes", "repo-conventions"]);
    expect(names({ status: "archived" })).toEqual(["old"]);
    expect(names({ created: "24h" })).toEqual(["team-notes"]);
    expect(names({ created: "7d" })).toEqual(["team-notes", "repo-conventions"]);
  });

  it("lets the creator or an admin archive", () => {
    const member: Caller = { project: "p", role: "member", member: { id: "key_bob", name: "bob" }, installation: false, legacy: false };
    expect(archiveBlock({ ...member, role: "admin" }, store("x"))).toBeUndefined();
    expect(archiveBlock(member, store("x", { created_by: "bob" }))).toBeUndefined();
    expect(archiveBlock(member, store("x"))).toMatch(/Only ada/);
    expect(archiveBlock(member, store("x", { created_by: "bob", archived_at: "2026-11-16T11:00:00Z" }))).toMatch(/archived/);
  });

  it("explains the memory error codes and keeps the server's message and code", () => {
    const e = explainMemoryError(new ApiError("Memory store 'x' is attached to 1 session(s)", 409, "store_in_use")) as ApiError;
    expect(e.code).toBe("store_in_use");
    expect(e.message).toMatch(/^The store is attached to a session that has not ended/);
    expect(e.message).toContain("attached to 1 session(s)");
    const other = new ApiError("x", 500, "boom");
    expect(explainMemoryError(other)).toBe(other);
  });
});

describe("attaching stores", () => {
  it("sends memory_stores with a new session only when stores are chosen", () => {
    expect(newSessionBody({ agent: "a", message: "m" }).memory_stores).toBeUndefined();
    expect(newSessionBody({ agent: "a", message: "m", memoryStores: [] }).memory_stores).toBeUndefined();
    expect(newSessionBody({ agent: "a", message: "m", memoryStores: [{ store: "notes", access: "read_write" }, { store: "docs", access: "read_only" }] }).memory_stores)
      .toEqual([{ store: "notes" }, { store: "docs", access: "read_only" }]);
  });

  it("keeps instructions", () => {
    expect(attachmentsBody([{ store: "n", access: "read_write", instructions: "Keep it short." }])).toEqual([{ store: "n", instructions: "Keep it short." }]);
  });
});

describe("memory events in the transcript", () => {
  let n = 0;
  const ev = (type: string, data: Record<string, unknown>): SessionEvent => ({ seq: ++n, session_id: "s", type, created_at: "2026-11-16T10:00:00Z", data });

  it("reads memory.updated, memory.refused (with and without a path) and memory.conflict", () => {
    const t = buildTranscript([
      ev("memory.updated", { store: "notes", created: ["/a.md"], updated: ["/b.md"], deleted: [] }),
      ev("memory.refused", { store: "notes", path: "/big.bin", reason: "larger than 100 KB" }),
      ev("memory.refused", { store: "docs", reason: "the server could not save the changes" }),
      ev("memory.conflict", { store: "notes", path: "/b.md" }),
    ]);
    expect(t.items).toMatchObject([
      { kind: "memory_updated", store: "notes", created: ["/a.md"], updated: ["/b.md"], deleted: [] },
      { kind: "memory_refused", store: "notes", path: "/big.bin", reason: "larger than 100 KB" },
      { kind: "memory_refused", store: "docs", reason: "the server could not save the changes" },
      { kind: "memory_conflict", store: "notes", path: "/b.md" },
    ]);
    expect(t.items[2]).not.toHaveProperty("path");
    expect(refusalText("read_only")).toMatch(/read only/);
    expect(refusalText("something new")).toBe("something new");
  });
});
