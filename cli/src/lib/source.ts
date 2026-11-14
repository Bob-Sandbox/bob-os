import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const MARKER = join("docs", "CONTRACTS.md");

/**
 * The Bob OS repository root, which holds the image build scripts.
 * `BOBOS_SOURCE` wins; otherwise search upward from the CLI's own file.
 */
export function findSourceRoot(env: NodeJS.ProcessEnv = process.env): string {
  if (env.BOBOS_SOURCE) {
    const root = resolve(env.BOBOS_SOURCE);
    if (!existsSync(join(root, "images"))) {
      throw new Error(`BOBOS_SOURCE=${root} is not a Bob OS repository (no images/ folder).`);
    }
    return root;
  }
  let dir = dirname(fileURLToPath(import.meta.url));
  for (;;) {
    if (existsSync(join(dir, MARKER)) && existsSync(join(dir, "cli"))) return dir;
    const parent = dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  throw new Error(
    "Cannot find the Bob OS repository to build the images from. Set BOBOS_SOURCE to its folder, or use --no-build with images that exist.",
  );
}

/** The CLI's own version from its package.json. */
export function cliVersion(): string {
  let dir = dirname(fileURLToPath(import.meta.url));
  for (;;) {
    const p = join(dir, "package.json");
    if (existsSync(p)) {
      const pkg = JSON.parse(readFileSync(p, "utf8")) as { name?: string; version?: string };
      if (pkg.name === "bobos" && pkg.version) return pkg.version;
    }
    const parent = dirname(dir);
    if (parent === dir) return "0.0.0";
    dir = parent;
  }
}
