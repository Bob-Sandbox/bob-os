import { Command, Option } from "commander";
import { registerApply } from "./commands/apply.js";
import { registerConsole } from "./commands/console.js";
import { registerPlatform } from "./commands/platform.js";
import { registerResources } from "./commands/resources.js";
import { registerSessions } from "./commands/sessions.js";
import { disableColor } from "./lib/output.js";
import { cliVersion } from "./lib/source.js";

export function createProgram(): Command {
  const program = new Command("bobos")
    .description("Bob OS: run custom Bob agents as managed agents on your own machine")
    .version(cliVersion(), "-V, --cli-version", "print the CLI version")
    .option("-p, --project <name>", "the Bob OS stack to use (default: bobos, or BOBOS_PROJECT)")
    .option("--no-color", "disable color output")
    .option("--json [fields]", "print the raw API result as JSON; with a comma list (e.g. --json id,state), only those fields")
    .addOption(
      new Option("-o, --output <format>", "output format: table or json (default: table in a terminal, json when piped)").choices(["table", "json"]),
    )
    .showHelpAfterError()
    .configureOutput({
      outputError: (str, write) => write(str.replace(/^error:/, "Error:")),
    });

  // Before any output, help included.
  program.on("option:no-color", () => disableColor());

  registerPlatform(program);
  registerApply(program);
  registerResources(program);
  registerSessions(program);
  registerConsole(program);
  return program;
}
