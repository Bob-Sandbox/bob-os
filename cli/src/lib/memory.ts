import { existsSync, lstatSync, mkdirSync, readdirSync, readFileSync, realpathSync } from "node:fs";
import { dirname, isAbsolute, join, relative, resolve, sep } from "node:path";
import { enc } from "./api.js";

/** Memory store rules (docs/CONTRACTS.md section 6, "Limits and names"). */
export const STORE_NAME = /^[a-z0-9][a-z0-9-]{0,62}$/;
export const MAX_MEMORY_BYTES = 102_400;
export const MAX_STORES_PER_SESSION = 8;
export const MAX_INSTRUCTIONS = 4096;
export const ACCESS = ["read_write", "read_only"] as const;
export type Access = (typeof ACCESS)[number];

const SEGMENT = /^[A-Za-z0-9._-]+$/;

/** Why `path` is not a valid memory path, or undefined when it is valid. It must start with `/`. */
export function memoryPathProblem(path: string): string | undefined {
  if (!path.startsWith("/")) return "it must start with /";
  if (path.length > 512) return "it is longer than 512 characters";
  const segs = path.slice(1).split("/");
  if (segs.length > 16) return "it has more than 16 segments";
  for (const s of segs) {
    if (!SEGMENT.test(s)) return s === "" ? "it has an empty segment" : `the segment "${s}" may have only letters, digits, ".", "_" and "-"`;
    if (s === "." || s === "..") return `it has the segment "${s}"`;
    if (s.startsWith(".bobos")) return `the segment "${s}" starts with .bobos`;
  }
  return undefined;
}

/** A memory path as the user typed it, with a leading `/` added. Throws when it is not valid. */
export function memoryPath(input: string): string {
  const p = input.startsWith("/") ? input : `/${input}`;
  const problem = memoryPathProblem(p);
  if (problem) throw new Error(`Invalid memory path "${input}": ${problem}.`);
  return p;
}

/**
 * The URL form of a valid memory path: no leading `/`, each segment encoded. The path must be
 * checked first: a `..` segment would otherwise climb out of the store in the URL.
 */
export function memoryUrlPath(path: string): string {
  return memoryPath(path).slice(1).split("/").map(enc).join("/");
}

/** A path prefix for `ls`: starts and ends with `/`. */
export function memoryPrefix(input: string | undefined): string {
  if (!input || input === "/") return "/";
  const p = memoryPath(input.replace(/\/+$/, ""));
  return `${p}/`;
}

export function checkStoreName(name: string, where = "store name"): void {
  if (!STORE_NAME.test(name)) {
    throw new Error(`Invalid ${where} "${name}": use lowercase letters, digits and -, starting with a letter or digit, at most 63 characters.`);
  }
}

export interface MemoryAttachment {
  store: string;
  access?: Access;
  instructions?: string;
}

/** `--memory <store>[:read_only|:read_write]`. Without a suffix, the server's default access (read_write). */
export function parseMemoryFlag(value: string): MemoryAttachment {
  const i = value.indexOf(":");
  const store = i < 0 ? value : value.slice(0, i);
  const suffix = i < 0 ? undefined : value.slice(i + 1);
  if (store === "") throw new Error(`Invalid --memory "${value}": name a store, as <store>[:read_only|:read_write].`);
  checkStoreName(store, "--memory store");
  if (suffix === undefined) return { store };
  if (!(ACCESS as readonly string[]).includes(suffix)) {
    throw new Error(`Invalid --memory "${value}": the access after ":" must be read_only or read_write.`);
  }
  return { store, access: suffix as Access };
}

/** The `memory_stores` list of a session or deployment, checked as the server checks it. */
export function checkMemoryStores(value: unknown, where: string): void {
  const bad = (why: string) => new Error(`"memory_stores" in ${where} ${why}`);
  if (!Array.isArray(value)) throw bad("must be a list of {store, access?, instructions?}.");
  if (value.length > MAX_STORES_PER_SESSION) throw bad(`has ${value.length} stores; the limit is ${MAX_STORES_PER_SESSION}.`);
  const seen = new Set<string>();
  for (const item of value) {
    if (!item || typeof item !== "object" || Array.isArray(item)) throw bad("must be a list of {store, access?, instructions?}.");
    const o = item as Record<string, unknown>;
    const unknown = Object.keys(o).filter((k) => !["store", "access", "instructions"].includes(k));
    if (unknown.length) throw bad(`has an unknown key "${unknown[0]}". The keys are store, access and instructions.`);
    if (typeof o.store !== "string" || !STORE_NAME.test(o.store)) throw bad(`has an invalid store name ${JSON.stringify(o.store)}.`);
    if (seen.has(o.store)) throw bad(`names the store "${o.store}" twice.`);
    seen.add(o.store);
    if (o.access !== undefined && !(ACCESS as readonly unknown[]).includes(o.access)) {
      throw bad(`has access ${JSON.stringify(o.access)} for "${o.store}"; use read_write or read_only.`);
    }
    if (o.instructions !== undefined && (typeof o.instructions !== "string" || o.instructions.length > MAX_INSTRUCTIONS)) {
      throw bad(`has instructions for "${o.store}" that are not text of at most ${MAX_INSTRUCTIONS} characters.`);
    }
  }
}

/** UTF-8 text, or undefined when the bytes are not UTF-8. */
export function utf8(buf: Buffer): string | undefined {
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(buf);
  } catch {
    return undefined;
  }
}

export interface ScanResult {
  files: { path: string; content: string }[];
  skipped: { path: string; reason: string }[];
}

/**
 * The memories that `import` puts: every regular file under `folder`, at `/<relative path>`.
 * Dot files and dot folders are left out without a note; links, files that are not UTF-8 text or
 * larger than 100 KB, and names that are not valid memory paths are skipped with a reason.
 */
export function scanFolder(folder: string): ScanResult {
  const root = resolve(folder);
  if (!existsSync(root) || !lstatSync(root).isDirectory()) throw new Error(`${root} is not a folder.`);
  const out: ScanResult = { files: [], skipped: [] };
  const walk = (dir: string) => {
    for (const name of readdirSync(dir).sort()) {
      if (name.startsWith(".")) continue;
      const abs = join(dir, name);
      const path = "/" + relative(root, abs).split(sep).join("/");
      const st = lstatSync(abs);
      if (st.isDirectory()) {
        walk(abs);
        continue;
      }
      if (!st.isFile()) {
        out.skipped.push({ path, reason: "not a regular file" });
        continue;
      }
      const problem = memoryPathProblem(path);
      if (problem) {
        out.skipped.push({ path, reason: `invalid path: ${problem}` });
        continue;
      }
      if (st.size > MAX_MEMORY_BYTES) {
        out.skipped.push({ path, reason: "larger than 100 KB" });
        continue;
      }
      const content = utf8(readFileSync(abs));
      if (content === undefined) {
        out.skipped.push({ path, reason: "not UTF-8 text" });
        continue;
      }
      out.files.push({ path, content });
    }
  };
  walk(root);
  return out;
}

/**
 * Where `export` writes the memory at `path`: `<folder>/<path>`. Refuses a path that is not a
 * valid memory path, and a target whose real location is outside the folder (through a link).
 * Creates the folders on the way.
 */
export function exportTarget(folder: string, path: string): string {
  const problem = memoryPathProblem(path);
  if (problem) throw new Error(`Refusing to export the memory "${path}": ${problem}.`);
  const root = resolve(folder);
  const target = resolve(root, ...path.slice(1).split("/"));
  const inside = (base: string, p: string) => {
    const rel = relative(base, p);
    return rel !== "" && !rel.startsWith("..") && !isAbsolute(rel);
  };
  if (!inside(root, target)) throw new Error(`Refusing to write ${target}: it is outside ${root}.`);
  mkdirSync(dirname(target), { recursive: true });
  const realRoot = realpathSync(root);
  const realDir = realpathSync(dirname(target));
  if (realDir !== realRoot && !inside(realRoot, realDir)) {
    throw new Error(`Refusing to write ${target}: its folder is a link to ${realDir}, outside ${root}.`);
  }
  if (existsSync(target) && lstatSync(target).isSymbolicLink()) {
    throw new Error(`Refusing to write ${target}: it is a symbolic link.`);
  }
  return target;
}
