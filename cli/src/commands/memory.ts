import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import chalk from "chalk";
import type { Command } from "commander";
import { enc, type ApiClient } from "../lib/api.js";
import { act, clientOf } from "../lib/context.js";
import {
  checkStoreName,
  exportTarget,
  MAX_MEMORY_BYTES,
  memoryPath,
  memoryPathProblem,
  memoryPrefix,
  memoryUrlPath,
  scanFolder,
  utf8,
} from "../lib/memory.js";
import { fmt, getJsonFields, getOutputFormat, info, outputDetail, outputList, printJson, reportMutation, selectFields, writeWarning } from "../lib/output.js";
import { confirmed } from "./projects.js";

export interface MemoryStore {
  id: string;
  name: string;
  description?: string;
  memories?: number;
  bytes?: number;
  created_by?: string | { name?: string } | null;
  created_at?: string;
  updated_at?: string;
  archived_at?: string | null;
}

export interface Memory {
  path: string;
  type?: "prefix";
  content?: string;
  size?: number;
  sha256?: string;
  version?: string | number;
  updated_at?: string;
}

interface Version {
  id: string;
  memory_id?: string;
  path: string;
  operation: string;
  sha256?: string;
  size?: number;
  session_id?: string | null;
  member?: string | null;
  created_at?: string;
  redacted_at?: string | null;
}

/** 120 B, 20.0 KB, 1.5 MB. */
export function byteSize(n: unknown): string {
  if (typeof n !== "number") return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

const memberName = (v: unknown) => (v && typeof v === "object" ? String((v as { name?: string }).name ?? "") : String(v ?? ""));

function storeUrl(name: string): string {
  checkStoreName(name);
  return `/v1/memory_stores/${enc(name)}`;
}

/** A version id as one URL segment. `.` and `..` would change the URL's path. */
function versionUrl(store: string, id: string): string {
  if (id === "" || id === "." || id === "..") throw new Error(`Invalid version id "${id}".`);
  return `${storeUrl(store)}/versions/${enc(id)}`;
}

/** JSON only when asked for with --json or -o json, not merely because stdout is piped. */
function explicitJson(cmd: Command): boolean {
  const g = cmd.optsWithGlobals();
  return g.json !== undefined || g.output === "json";
}

async function stdinBytes(): Promise<Buffer> {
  const chunks: Buffer[] = [];
  for await (const chunk of process.stdin) chunks.push(chunk as Buffer);
  return Buffer.concat(chunks);
}

/** The content of a memory, from a file or from stdin: UTF-8 text of at most 100 KB. */
async function readContent(file: string | undefined): Promise<string> {
  let buf: Buffer;
  if (file) buf = readFileSync(file);
  else {
    if (process.stdin.isTTY) info(chalk.dim("Type the content, then press Ctrl-D. Or use --file <path>."));
    buf = await stdinBytes();
  }
  const from = file ?? "stdin";
  if (buf.length > MAX_MEMORY_BYTES) throw new Error(`The content from ${from} is ${buf.length} bytes. A memory is at most 100 KB.`);
  const text = utf8(buf);
  if (text === undefined) throw new Error(`The content from ${from} is not UTF-8 text.`);
  return text;
}

async function listMemories(client: ApiClient, store: string, prefix = "/", depth?: number): Promise<{ memories: Memory[] }> {
  return client.get<{ memories: Memory[] }>(`${storeUrl(store)}/memories`, { path_prefix: prefix, depth });
}

/** `import`: put every file of the folder; report the files it skipped. */
export async function importFolder(client: ApiClient, store: string, folder: string) {
  const base = storeUrl(store);
  const { files, skipped } = scanFolder(folder);
  const imported: string[] = [];
  for (const f of files) {
    try {
      await client.put(`${base}/memories/${memoryUrlPath(f.path)}`, { content: f.content });
    } catch (err) {
      (err as Error).message = `${f.path}: ${(err as Error).message} (imported ${imported.length} of ${files.length} before this error)`;
      throw err;
    }
    imported.push(f.path);
  }
  return { store, imported, skipped };
}

/** `export`: write each memory to `<folder>/<path>`. Every path is checked before the first write. */
export async function exportStore(client: ApiClient, store: string, folder: string) {
  const root = resolve(folder);
  const list = (await listMemories(client, store)).memories.filter((m) => m.type !== "prefix");
  for (const m of list) {
    const problem = memoryPathProblem(m.path);
    if (problem) throw new Error(`Refusing to export the memory "${m.path}": ${problem}. Nothing was written.`);
  }
  mkdirSync(root, { recursive: true });
  const exported: string[] = [];
  for (const m of list) {
    const full = await client.get<Memory>(`${storeUrl(store)}/memories/${memoryUrlPath(m.path)}`);
    writeFileSync(exportTarget(root, m.path), full.content ?? "");
    exported.push(m.path);
  }
  return { store, folder: root, exported };
}

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

export function registerMemory(program: Command): void {
  const memory = program.command("memory").description("Manage memory stores and their memories");

  memory
    .command("list")
    .description("List memory stores")
    .option("--all", "include archived stores")
    .action(
      act(async (opts: { all?: boolean }, cmd: Command) => {
        const res = await clientOf(cmd).get<{ memory_stores: MemoryStore[] }>("/v1/memory_stores", {
          include_archived: opts.all ? true : undefined,
        });
        const rows = (res.memory_stores ?? []) as unknown as Record<string, unknown>[];
        await outputList(cmd, res, {
          rows,
          columns: ["NAME", "MEMORIES", "SIZE", "DESCRIPTION", "UPDATED", ...(opts.all ? ["ARCHIVED"] : [])],
          keys: ["name", "memories", "bytes", "description", "updated_at", ...(opts.all ? ["archived_at"] : [])],
          hints: {
            name: { protected: true },
            bytes: { format: byteSize },
            description: { priority: 1, format: fmt.firstLine },
            updated_at: { format: fmt.relativeTime, priority: 2 },
            archived_at: { format: (v) => (v ? "yes" : "") },
          },
        });
      }),
    );

  memory
    .command("get <store>")
    .description("Show a memory store")
    .action(
      act(async (store: string, _opts, cmd: Command) => {
        const s = await clientOf(cmd).get<MemoryStore>(storeUrl(store));
        outputDetail(cmd, s as unknown as Record<string, unknown>, {
          labels: ["Name", "ID", "Description", "Memories", "Size", "Created by", "Created", "Updated", "Archived"],
          keys: ["name", "id", "description", "memories", "bytes", "created_by", "created_at", "updated_at", "archived_at"],
          display: { ...s, bytes: byteSize(s.bytes), created_by: memberName(s.created_by), archived_at: s.archived_at ?? "no" },
        });
      }),
    );

  memory
    .command("ls <store> [prefix]")
    .description("List the memories of a store, under a path prefix (default /)")
    .option("--depth <n>", "0: every memory under the prefix (default); 1: its children, with folders")
    .action(
      act(async (store: string, prefix: string | undefined, opts: { depth?: string }, cmd: Command) => {
        if (opts.depth !== undefined && opts.depth !== "0" && opts.depth !== "1") throw new Error(`Invalid --depth ${opts.depth}: use 0 or 1.`);
        const res = await listMemories(clientOf(cmd), store, memoryPrefix(prefix), opts.depth === undefined ? undefined : Number(opts.depth));
        await outputList(cmd, res, {
          rows: (res.memories ?? []) as unknown as Record<string, unknown>[],
          columns: ["PATH", "SIZE", "UPDATED"],
          keys: ["path", "size", "updated_at"],
          hints: {
            path: { protected: true },
            size: { format: byteSize },
            updated_at: { format: fmt.relativeTime, priority: 1 },
          },
        });
      }),
    );

  memory
    .command("cat <store> <path>")
    .description("Print the content of a memory (with --json, the memory as JSON)")
    .action(
      act(async (store: string, path: string, _opts, cmd: Command) => {
        const m = await clientOf(cmd).get<Memory>(`${storeUrl(store)}/memories/${memoryUrlPath(path)}`);
        if (explicitJson(cmd)) {
          const fields = getJsonFields(cmd);
          printJson(fields ? selectFields(m as unknown as Record<string, unknown>, fields) : m);
          return;
        }
        process.stdout.write(m.content ?? "");
      }),
    );

  memory
    .command("put <store> <path>")
    .description("Create or replace a memory, from --file or from stdin")
    .option("--file <file>", "read the content from this file")
    .option("--if-sha <sha256>", "write only if the memory's current sha256 is this one")
    .action(
      act(async (store: string, path: string, opts: { file?: string; ifSha?: string }, cmd: Command) => {
        const p = memoryPath(path);
        const url = `${storeUrl(store)}/memories/${memoryUrlPath(p)}`;
        const content = await readContent(opts.file);
        const body: Record<string, unknown> = { content };
        if (opts.ifSha) body.precondition_sha256 = opts.ifSha;
        const m = await clientOf(cmd).put<Memory>(url, body);
        reportMutation(cmd, m, `Saved ${p} in ${store} (${byteSize(m?.size ?? Buffer.byteLength(content))}).`);
      }),
    );

  memory
    .command("rm <store> <path>")
    .description("Delete a memory; its versions stay")
    .action(
      act(async (store: string, path: string, _opts, cmd: Command) => {
        const p = memoryPath(path);
        await clientOf(cmd).delete(`${storeUrl(store)}/memories/${memoryUrlPath(p)}`);
        reportMutation(cmd, { store, path: p, deleted: true }, `Deleted ${p} from ${store}.`);
      }),
    );

  memory
    .command("import <store> <folder>")
    .description("Put every text file of a folder into a store, at /<path in the folder>; dot files are skipped")
    .action(
      act(async (store: string, folder: string, _opts, cmd: Command) => {
        const res = await importFolder(clientOf(cmd), store, folder);
        if (getOutputFormat(cmd) !== "json") for (const s of res.skipped) writeWarning(`skipped ${s.path}: ${s.reason}`);
        reportMutation(cmd, res, `Imported ${plural(res.imported.length, "memory", "memories")} into ${store}` +
          (res.skipped.length ? `; skipped ${plural(res.skipped.length, "file")}.` : "."));
      }),
    );

  memory
    .command("export <store> <folder>")
    .description("Write each memory of a store to <folder>/<path>")
    .action(
      act(async (store: string, folder: string, _opts, cmd: Command) => {
        const res = await exportStore(clientOf(cmd), store, folder);
        reportMutation(cmd, res, `Exported ${plural(res.exported.length, "memory", "memories")} of ${store} to ${res.folder}.`);
      }),
    );

  memory
    .command("versions <store> [path]")
    .description("List the versions of a store's memories, newest first; with a path, of one memory")
    .option("--limit <n>", "at most this many (the server's default is 50)")
    .action(
      act(async (store: string, path: string | undefined, opts: { limit?: string }, cmd: Command) => {
        if (opts.limit !== undefined && !/^[1-9][0-9]*$/.test(opts.limit)) throw new Error(`Invalid --limit ${opts.limit}.`);
        const res = await clientOf(cmd).get<{ versions: Version[] }>(`${storeUrl(store)}/versions`, {
          path: path === undefined ? undefined : memoryPath(path),
          limit: opts.limit,
        });
        const rows = (res.versions ?? []) as unknown as Record<string, unknown>[];
        await outputList(cmd, res, {
          rows,
          columns: ["ID", "PATH", "OPERATION", "BY", "SIZE", "CREATED"],
          keys: ["id", "path", "operation", "by", "size", "created_at"],
          hints: {
            id: { protected: true },
            path: { protected: true },
            operation: { format: (v, row) => `${v ?? ""}${row.redacted_at ? " (redacted)" : ""}` },
            by: { priority: 1 },
            size: { format: byteSize, priority: 2 },
            created_at: { format: fmt.relativeTime },
          },
          display: rows.map((v) => ({ ...v, by: v.session_id ?? v.member ?? "" })),
        });
      }),
    );

  memory
    .command("restore <store> <version>")
    .description("Make an old version the current content of its memory, as a new version")
    .action(
      act(async (store: string, version: string, _opts, cmd: Command) => {
        const m = await clientOf(cmd).post<Memory>(`${versionUrl(store, version)}/restore`);
        reportMutation(cmd, m, `Restored ${m?.path ?? "the memory"} in ${store} from version ${version}.`);
      }),
    );

  memory
    .command("redact <store> <version>")
    .description("Remove the content of an old version for good, to remove a secret (admin)")
    .option("-y, --yes", "do not ask for confirmation")
    .action(
      act(async (store: string, version: string, opts: { yes?: boolean }, cmd: Command) => {
        const url = `${versionUrl(store, version)}/redact`;
        await confirmed(opts.yes, `Redact version ${version} of store ${store}? Its content is removed for good.`,
          `Redacting version ${version} removes its content for good.`);
        const v = await clientOf(cmd).post<Version>(url);
        reportMutation(cmd, v, `Redacted version ${version}${v?.path ? ` of ${v.path}` : ""} in ${store}.`);
      }),
    );

  memory
    .command("archive <store>")
    .description("Archive a memory store: it becomes read only and cannot be attached to new sessions")
    .action(
      act(async (store: string, _opts, cmd: Command) => {
        const s = await clientOf(cmd).post<MemoryStore>(`${storeUrl(store)}/archive`);
        reportMutation(cmd, s, `Archived memory store ${store}.`);
      }),
    );

  memory
    .command("delete <store>")
    .description("Delete a memory store, its memories and its versions for good (admin)")
    .option("-y, --yes", "do not ask for confirmation")
    .action(
      act(async (store: string, opts: { yes?: boolean }, cmd: Command) => {
        const url = storeUrl(store);
        await confirmed(opts.yes, `Delete the memory store ${store}, its memories and its versions? This cannot be undone.`,
          `Deleting the memory store ${store} cannot be undone.`);
        await clientOf(cmd).delete(url);
        reportMutation(cmd, { name: store, deleted: true }, `Deleted memory store ${store}.`);
      }),
    );
}
