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
    "Cannot find the Bob OS repository to build the images from. Set BOBOS_SOURCE to its folder, or use `bobos local up` without --build to pull the published images.",
  );
}

declare const __BOBOS_VERSION__: string | undefined;

/**
 * The CLI's version. A build reads the repository's `VERSION` file into the code. From
 * source, the `VERSION` file of the repository is read at run time.
 */
export function cliVersion(): string {
  if (typeof __BOBOS_VERSION__ === "string") return __BOBOS_VERSION__;
  let dir = dirname(fileURLToPath(import.meta.url));
  for (;;) {
    const p = join(dir, "VERSION");
    if (existsSync(p) && existsSync(join(dir, "cli"))) return readFileSync(p, "utf8").trim();
    const parent = dirname(dir);
    if (parent === dir) return "0.0.0-dev";
    dir = parent;
  }
}
