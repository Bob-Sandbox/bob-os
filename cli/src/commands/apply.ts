import chalk from "chalk";
import type { Command } from "commander";
import type { ApiClient } from "../lib/api.js";
import { act, clientOf, Exit } from "../lib/context.js";
import { loadDefinitions, type Definition } from "../lib/manifest.js";
import { info, print, printJson, wantsJson } from "../lib/output.js";
import { countChanges, renderPlan, type PlanItem } from "../lib/plan.js";
import { confirm } from "../lib/prompt.js";

interface ApplyResult {
  id?: string;
  name?: string;
  version?: number;
  action: string;
  changes?: string[];
  warnings?: string[];
  image?: string;
  status?: string;
}

async function applyOne(client: ApiClient, def: Definition, dryRun: boolean): Promise<PlanItem & { result: ApplyResult }> {
  const path = def.kind === "agent" ? "/v1/agents/apply" : "/v1/environments/apply";
  let result: ApplyResult;
  try {
    result = await client.post<ApplyResult>(path, def.payload, { dry_run: dryRun });
  } catch (err) {
    const src = def.kind === "agent" ? def.manifestPath : def.path;
    (err as Error).message = `${def.kind} ${def.name} (${src}): ${(err as Error).message}`;
    throw err;
  }
  return {
    kind: def.kind,
    name: def.name,
    action: result.action,
    changes: result.changes,
    version: result.version,
    warnings: result.warnings,
    status: result.status,
    result,
  };
}

async function apply(cmd: Command, path: string, opts: { dryRun?: boolean; yes?: boolean }) {
  const json = wantsJson(cmd);
  const defs = loadDefinitions(path);
  const client = clientOf(cmd);

  const plan = [];
  for (const def of defs) plan.push(await applyOne(client, def, true));

  if (opts.dryRun) {
    if (json) printJson({ dry_run: true, plan: plan.map(({ result, ...p }) => p) });
    else print(renderPlan(plan));
    return;
  }
  if (!json) print(renderPlan(plan));

  if (countChanges(plan) === 0) {
    if (json) printJson({ applied: [], plan: plan.map(({ result, ...p }) => p) });
    else print(chalk.dim("Nothing to change."));
    return;
  }

  if (!opts.yes) {
    if (!process.stdin.isTTY) {
      throw new Error("apply needs confirmation. Add --yes to apply without asking, or --dry-run to see the plan.");
    }
    if (json) process.stderr.write(renderPlan(plan) + "\n");
    const n = countChanges(plan);
    if (!(await confirm(`Apply ${n} change${n === 1 ? "" : "s"}?`))) {
      info("Nothing was applied.");
      throw new Exit(1);
    }
  }

  const applied = [];
  for (const [i, def] of defs.entries()) {
    if (plan[i].action === "unchanged") continue;
    const done = await applyOne(client, def, false);
    applied.push(done);
    if (!json) {
      const v = done.kind === "agent" && done.version !== undefined ? ` version ${done.version}` : "";
      const st = done.status && done.status !== "ready" ? ` (${done.status})` : "";
      print(chalk.green(`${done.action === "create" ? "Created" : done.action === "update" ? "Updated" : "Applied"} ${done.kind} ${done.name}${v}${st}`));
    }
  }
  if (json) printJson({ applied: applied.map((a) => ({ kind: a.kind, name: a.name, ...a.result })) });
}

export function registerApply(program: Command): void {
  program
    .command("apply <path>")
    .description(
      "Create or update agents and environments from files: an agent folder, an agent.md, an environment .yaml, or a project folder",
    )
    .option("--dry-run", "show the plan and change nothing")
    .option("-y, --yes", "apply without asking")
    .action(act(async (path: string, opts, cmd: Command) => apply(cmd, path, opts)));
}
