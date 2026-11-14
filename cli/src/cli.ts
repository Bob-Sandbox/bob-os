import { Command, Option } from "commander";
import { registerApply } from "./commands/apply.js";
import { registerConsole } from "./commands/console.js";
import { registerPlatform } from "./commands/platform.js";
import { registerResources } from "./commands/resources.js";
import { registerSessions } from "./commands/sessions.js";
import { resolveApiTarget } from "./lib/config.js";
import { projectOf } from "./lib/context.js";
import { contextLine, disableColor, getOutputFormat } from "./lib/output.js";
import { cliVersion } from "./lib/source.js";

/** Commands that print a list table, with the context line under it. */
const LISTS = new Set(["list", "versions"]);

export function createProgram(): Command {
  const program = new Command("bobos")
    .description("Bob OS: run custom Bob agents as managed agents on your own machine")
    .version(cliVersion(), "-V, --cli-version", "print the CLI version")
    .option("-p, --project <name>", "the Bob OS stack to use (default: bobos, or BOBOS_PROJECT)")
    .option("--no-color", "disable color output")
    .option("--json [fields]", "print the raw API result as JSON; with a comma list (e.g. --json id,state), only those fields")
    .addOption(
      new Option(
        "-o, --output <format>",
        "output format: table, wide (every column in full) or json (default: table in a terminal, json when piped)",
      ).choices(["table", "wide", "json"]),
    )
    .showHelpAfterError()
    .configureOutput({
      outputError: (str, write) => write(str.replace(/^error:/, "Error:")),
    });

  // Before any output, help included.
  program.on("option:no-color", () => disableColor());

  // As Ixora: one dim stderr line under a list table, for a person at a terminal, naming the
  // stack: `<project> · <api url>`. Written on exit, so it comes after the table.
  program.hook("preAction", (_program, actionCmd) => {
    if (!process.stderr.isTTY || !LISTS.has(actionCmd.name()) || getOutputFormat(actionCmd) !== "table") return;
    let line: string;
    try {
      line = contextLine([projectOf(actionCmd), resolveApiTarget(projectOf(actionCmd)).url]);
    } catch {
      return;
    }
    process.once("exit", () => process.stderr.write(`\n${line}\n`));
  });

  registerPlatform(program);
  registerApply(program);
  registerResources(program);
  registerSessions(program);
  registerConsole(program);
  return program;
}
