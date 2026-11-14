import { Command } from "commander";
import { registerApply } from "./commands/apply.js";
import { registerConsole } from "./commands/console.js";
import { registerPlatform } from "./commands/platform.js";
import { registerResources } from "./commands/resources.js";
import { registerSessions } from "./commands/sessions.js";
import { cliVersion } from "./lib/source.js";

export function createProgram(): Command {
  const program = new Command("bobos")
    .description("Bob OS: run custom Bob agents as managed agents on your own machine")
    .version(cliVersion(), "-V, --cli-version", "print the CLI version")
    .option("--json", "print the raw API result as JSON (the default when output is not a terminal)")
    .option("-p, --project <name>", "the Bob OS stack to use (default: bobos, or BOBOS_PROJECT)")
    .showHelpAfterError()
    .configureOutput({
      outputError: (str, write) => write(str.replace(/^error:/, "Error:")),
    });

  registerPlatform(program);
  registerApply(program);
  registerResources(program);
  registerSessions(program);
  registerConsole(program);
  return program;
}
