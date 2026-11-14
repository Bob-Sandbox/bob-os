import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { cliVersion } from "../src/lib/source.js";

const ROOT = resolve(import.meta.dirname, "..", "..");

/** `bobos up` tags the images with the CLI version, so every package must match it. */
describe("one version", () => {
  for (const pkg of ["server", "runtime", "sandbox"]) {
    it(`${pkg}/pyproject.toml has the CLI version`, () => {
      const text = readFileSync(resolve(ROOT, pkg, "pyproject.toml"), "utf8");
      const m = /^version = "(.*)"/m.exec(text);
      expect(m?.[1]).toBe(cliVersion());
    });
  }
});
