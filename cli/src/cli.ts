import { Command, Option } from "commander";
import { registerAcp } from "./commands/acp.js";
import { registerApply } from "./commands/apply.js";
import { registerConsole } from "./commands/console.js";
import { registerDeployments } from "./commands/deployments.js";
import { registerLocal } from "./commands/local.js";
import { registerMemory } from "./commands/memory.js";
import { registerPlatform } from "./commands/platform.js";
import { registerProjects } from "./commands/projects.js";
import { registerResources } from "./commands/resources.js";
import { registerServers } from "./commands/servers.js";
import { registerSessions } from "./commands/sessions.js";
import { registerSkills } from "./commands/skills.js";
import { migrateOldConfig } from "./lib/config.js";
import { targetOf } from "./lib/context.js";
import { disableColor, getOutputFormat, info, targetLine } from "./lib/output.js";
import { cliVersion } from "./lib/source.js";

/** Commands that print a list table, with the context line under it. */
const LISTS = new Set(["list", "versions", "runs", "ls"]);

export function createProgram(): Command {
  const program = new Command("bobos")
    .description("Bob OS: run custom Bob agents as managed agents, on your machine or on a server")
    .version(cliVersion(), "-V, --cli-version", "print the CLI version")
    .option("--server <name>", "the server to use for this command (default: the current one, or BOBOS_SERVER)")
    .option("--stack <name>", "the local stack (default: bobos, or BOBOS_STACK); for other commands, its server")
    .option("--project <name>", "the project for this command (default: BOBOS_PROJECT_NAME, else the project of the server entry)")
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

  program.hook("preAction", (_program, actionCmd) => {
    // A pre-0.2 config moves to the new form before any command reads it.
    for (const m of migrateOldConfig()) {
      info(`Note: moved the old config of stack "${m.stack}" to the server "${m.server}"; the old file is kept as ${m.backup}.`);
    }
    // As Ixora: one dim stderr line under a list table, for a person at a terminal, naming the
    // server, the pinned project if any, and the URL: `<server name> · <project> · <url>`. Written on exit, so it comes after the table.
    if (!process.stderr.isTTY || !LISTS.has(actionCmd.name()) || getOutputFormat(actionCmd) !== "table") return;
    let line: string;
    try {
      line = targetLine(targetOf(actionCmd));
    } catch {
      return;
    }
    process.once("exit", () => process.stderr.write(`\n${line}\n`));
  });

  registerServers(program);
  registerProjects(program);
  registerPlatform(program);
  registerLocal(program);
  registerApply(program);
  registerResources(program);
  registerSessions(program);
  registerDeployments(program);
  registerMemory(program);
  registerConsole(program);
  registerSkills(program);
  registerAcp(program);
  return program;
}
