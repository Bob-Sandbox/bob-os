import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { cliVersion } from "../src/lib/source.js";

const VERSION = resolve(import.meta.dirname, "..", "..", "VERSION");

/** One version source: the root VERSION file (docs/DISTRIBUTION.md section 2). */
describe.skipIf(!existsSync(VERSION))("one version", () => {
  it("the CLI has the version of the root VERSION file", () => {
    expect(cliVersion()).toBe(readFileSync(VERSION, "utf8").trim());
  });

  it("cli/package.json has it too, so that `npm pack` names the package bobos-<version>.tgz", () => {
    const pkg = JSON.parse(readFileSync(resolve(import.meta.dirname, "..", "package.json"), "utf8"));
    expect(pkg.version).toBe(readFileSync(VERSION, "utf8").trim());
  });
});
