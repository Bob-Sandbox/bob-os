import { cpSync, existsSync, readFileSync, rmSync } from "node:fs";
import { resolve } from "node:path";
import { defineConfig } from "tsup";

const ROOT = resolve(import.meta.dirname, "..");

/** The version comes from the repository's VERSION file, the one version source. */
function version(): string {
  const file = resolve(ROOT, "VERSION");
  if (!existsSync(file)) throw new Error(`Cannot build the CLI: ${file} does not exist.`);
  return readFileSync(file, "utf8").trim();
}

export default defineConfig({
  entry: { index: "src/index.ts" },
  format: ["esm"],
  target: "node22",
  clean: true,
  banner: {
    js: "#!/usr/bin/env node",
  },
  define: { __BOBOS_VERSION__: JSON.stringify(version()) },
  // The package carries the deployment bundle of its own version, for `bobos local`.
  onSuccess: async () => {
    const bundle = resolve(ROOT, "deploy");
    if (!existsSync(resolve(bundle, "compose.yaml"))) {
      throw new Error(`Cannot package the CLI: ${bundle}/compose.yaml does not exist. The CLI needs the deployment bundle.`);
    }
    const out = resolve(import.meta.dirname, "dist", "deploy");
    rmSync(out, { recursive: true, force: true });
    cpSync(bundle, out, { recursive: true, filter: (src) => !/[\\/]\.env$/.test(src) });
  },
});
