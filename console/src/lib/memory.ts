/**
 * Memory stores in the console (CONTRACTS section 6): the name and path rules, the file tree
 * built from the memory paths, the list filters, and the `memory_stores` list of a new session
 * or a deployment. The server checks all of it again.
 */

import type { Caller } from "./access";
import { ApiError, type MemoryAccess, type MemoryAttachment, type MemoryAttachmentInput, type MemoryStore } from "./api";

/** A memory is UTF-8 text of at most 100 KB. */
export const MAX_MEMORY_BYTES = 102_400;
/** A session has at most 8 stores. */
export const MAX_STORES = 8;
export const MAX_DESCRIPTION = 2_000;

const STORE_NAME = /^[a-z0-9][a-z0-9-]{0,62}$/;
const SEGMENT = /^[A-Za-z0-9._-]+$/;

/** Why the store name is not valid, or undefined when it is (or is still empty). */
export function storeNameError(name: string): string | undefined {
  if (!name || STORE_NAME.test(name)) return undefined;
  return "Use 1 to 63 lowercase letters, digits and dashes. Start with a letter or a digit.";
}

/** Why the memory path is not valid, or undefined when it is. The same rules as the server and the CLI. */
export function memoryPathError(path: string): string | undefined {
  if (!path.startsWith("/")) return "The path must start with /.";
  if (path.length > 512) return "The path is longer than 512 characters.";
  const segments = path.slice(1).split("/");
  if (segments.length > 16) return "The path has more than 16 parts.";
  for (const s of segments) {
    if (s === "") return path.endsWith("/") ? "The path must end with a file name, not with /." : "The path has an empty part (//).";
    if (!SEGMENT.test(s)) return `"${s}" may have only letters, digits, ".", "_" and "-".`;
    if (s === "." || s === "..") return `The path may not have the part "${s}".`;
    if (s.startsWith(".bobos")) return `"${s}" starts with .bobos, which Bob OS keeps for itself.`;
  }
  return undefined;
}

/**
 * The URL form of a memory path: no leading `/`, each segment encoded on its own. The path is
 * checked first, so a `..` segment cannot climb out of the store in the URL.
 */
export function memoryUrlPath(path: string): string {
  const problem = memoryPathError(path);
  if (problem) throw new Error(`Invalid memory path "${path}": ${problem}`);
  return path.slice(1).split("/").map(encodeURIComponent).join("/");
}

/** The size of the text in UTF-8 bytes, as the server counts it. */
export function utf8Bytes(text: string): number {
  return new TextEncoder().encode(text).length;
}

/** Why the content cannot be stored, or undefined. */
export function contentError(text: string): string | undefined {
  if (text.includes("\u0000")) return "The content may not have NUL characters.";
  const size = utf8Bytes(text);
  if (size > MAX_MEMORY_BYTES) return `The content is ${size.toLocaleString()} bytes. A memory is at most 100 KB (102,400 bytes).`;
  return undefined;
}

export function bytes(n: number | undefined): string {
  if (typeof n !== "number" || !Number.isFinite(n)) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

// -- the tree ------------------------------------------------------------------------------

export interface TreeNode {
  /** The last segment. */
  name: string;
  /** The full path of the file, or of the folder with a trailing `/`. */
  path: string;
  /** A memory has this path. A name can be a file and a folder at once (`/a` and `/a/b`). */
  file: boolean;
  children: TreeNode[];
}

/**
 * The folders and files of a store, from its memory paths. Folders come from the slashes.
 * Within a folder, folders come first, then files, each sorted by name.
 */
export function buildTree(paths: string[]): TreeNode[] {
  const root: TreeNode = { name: "", path: "/", file: false, children: [] };
  for (const p of paths) {
    if (!p.startsWith("/")) continue;
    const segs = p.slice(1).split("/");
    let node = root;
    segs.forEach((seg, i) => {
      const last = i === segs.length - 1;
      const path = "/" + segs.slice(0, i + 1).join("/") + (last ? "" : "/");
      // A file and a folder of the same name are two rows.
      let child = node.children.find((c) => c.name === seg && (last ? c.file && !c.path.endsWith("/") : c.path.endsWith("/")));
      if (!child) {
        child = { name: seg, path, file: last, children: [] };
        node.children.push(child);
      }
      node = child;
    });
  }
  const sort = (n: TreeNode) => {
    n.children.sort((a, b) => Number(a.file) - Number(b.file) || a.name.localeCompare(b.name));
    n.children.forEach(sort);
  };
  sort(root);
  return root.children;
}

/** The folder paths (ending with `/`) that hold the path, outermost first: `/a/b/c` → `/a/`, `/a/b/`. */
export function parentFolders(path: string): string[] {
  const segs = path.slice(1).split("/");
  return segs.slice(0, -1).map((_, i) => "/" + segs.slice(0, i + 1).join("/") + "/");
}

// -- the list page -------------------------------------------------------------------------

export type StatusFilter = "active" | "archived" | "all";
export type CreatedFilter = "all" | "24h" | "7d" | "30d";

export const CREATED_FILTERS: { id: CreatedFilter; label: string; ms?: number }[] = [
  { id: "all", label: "All time" },
  { id: "24h", label: "Last 24 hours", ms: 86_400_000 },
  { id: "7d", label: "Last 7 days", ms: 7 * 86_400_000 },
  { id: "30d", label: "Last 30 days", ms: 30 * 86_400_000 },
];

/**
 * The stores that match the search (part of the name, or the exact id), the status and the
 * creation time. `stores` is the list with `include_archived` when the status is not "active".
 */
export function filterStores(stores: MemoryStore[], f: { query: string; status: StatusFilter; created: CreatedFilter }, now = Date.now()): MemoryStore[] {
  const q = f.query.trim();
  const window = CREATED_FILTERS.find((c) => c.id === f.created)?.ms;
  return stores.filter((s) => {
    if (q && !(s.id === q || s.name.includes(q.toLowerCase()))) return false;
    if (f.status === "active" && s.archived_at) return false;
    if (f.status === "archived" && !s.archived_at) return false;
    if (window && (!s.created_at || now - Date.parse(s.created_at) > window)) return false;
    return true;
  });
}

/**
 * Why the caller cannot archive the store, or undefined when the console expects that they can.
 * The store names its creator only by name, so this is a hint: the server decides.
 */
export function archiveBlock(c: Caller, s: Pick<MemoryStore, "created_by" | "archived_at">): string | undefined {
  if (s.archived_at) return "The store is archived.";
  if (c.role === "admin" || s.created_by === c.member.name) return undefined;
  return `Only ${s.created_by}, who created the store, or an admin can archive it.`;
}

/** Why the caller cannot delete a store or redact a version: only an admin can. */
export function adminBlock(c: Caller, what: string): string | undefined {
  return c.role === "admin" ? undefined : `Only an admin can ${what}.`;
}

// -- attaching stores ---------------------------------------------------------------------

export const ACCESS_LABELS: Record<MemoryAccess, string> = { read_write: "Read and write", read_only: "Read only" };

/**
 * The `memory_stores` of a request body: the access is sent only when it is not the default,
 * and instructions that came from a deployment file are kept. Undefined for no stores.
 */
export function attachmentsBody(list: MemoryAttachment[]): MemoryAttachmentInput[] | undefined {
  if (!list.length) return undefined;
  return list.map((a) => ({
    store: a.store,
    ...(a.access === "read_only" ? { access: "read_only" as const } : {}),
    ...(a.instructions ? { instructions: a.instructions } : {}),
  }));
}

// -- errors ----------------------------------------------------------------------------------

const EXPLAINED: Record<string, string> = {
  store_in_use: "The store is attached to a session that has not ended, so it cannot be deleted. Archive those sessions first, or archive the store instead.",
  precondition_failed: "This memory changed since you opened it. Your text is kept: load the current version, check it, and save again.",
  version_is_head: "This version is the current content of the memory, so it cannot be redacted. Change or delete the memory first, then redact this version.",
  version_redacted: "This version is redacted: it has no content to restore.",
  version_deleted: "This version is a delete: it has no content to restore.",
  store_archived: "The store is archived: it is read only.",
  memory_too_large: "A memory is at most 100 KB (102,400 bytes) of UTF-8 text.",
  store_full: "The store is full: it holds at most 2,000 memories and 20 MB.",
};

/** The error with a plain explanation of the memory error codes; the server's message follows it. */
export function explainMemoryError(e: unknown): unknown {
  if (!(e instanceof ApiError) || !EXPLAINED[e.code]) return e;
  return new ApiError(`${EXPLAINED[e.code]}\n${e.message}`, e.status, e.code);
}
