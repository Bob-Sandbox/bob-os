import chalk from "chalk";
import type { Command } from "commander";
import { enc, type ApiClient } from "../lib/api.js";
import { act, clientOf, Exit } from "../lib/context.js";
import { loadDefinitions, loadDeployments, type Definition } from "../lib/manifest.js";
import { info, print, printJson, wantsJson, writeSuccess } from "../lib/output.js";
import { sleep } from "../lib/events.js";
import { countChanges, kindLabel, renderPlan, type PlanItem } from "../lib/plan.js";
import { confirm } from "../lib/prompt.js";

interface ApplyResult {
  id?: string;
  name?: string;
  version?: number;
  agent_version?: number;
  action: string;
  changes?: string[];
  warnings?: string[];
  image?: string;
  status?: string;
}

const APPLY_PATH: Record<Definition["kind"], string> = {
  memory_store: "/v1/memory_stores/apply",
  agent: "/v1/agents/apply",
  environment: "/v1/environments/apply",
  deployment: "/v1/deployments/apply",
};

async function applyOne(client: ApiClient, def: Definition, dryRun: boolean): Promise<PlanItem & { result: ApplyResult }> {
  const path = APPLY_PATH[def.kind];
  let result: ApplyResult;
  try {
    result = await client.post<ApplyResult>(path, def.payload, { dry_run: dryRun });
  } catch (err) {
    const src = def.kind === "agent" ? def.manifestPath : def.path;
    (err as Error).message = `${kindLabel(def.kind)} ${def.name} (${src}): ${(err as Error).message}`;
    throw err;
  }
  return {
    kind: def.kind,
    name: def.name,
    action: result.action,
    changes: result.changes,
    version: def.kind === "deployment" ? result.agent_version : result.version,
    warnings: result.warnings,
    status: result.status,
    result,
  };
}

interface EnvState {
  name: string;
  status: string;
  build_log?: string;
}

/**
 * Wait until each environment is no longer `building`. Progress goes to stderr.
 * Fails with the end of the build log when a build fails.
 */
export async function waitForEnvironments(
  client: ApiClient,
  names: string[],
  opts: { timeoutMs?: number; intervalMs?: number } = {},
): Promise<EnvState[]> {
  const interval = opts.intervalMs ?? 3000;
  const end = Date.now() + (opts.timeoutMs ?? 30 * 60_000);
  const start = Date.now();
  const done: EnvState[] = [];
  for (const name of names) {
    let lastNote = 0;
    for (;;) {
      const e = await client.get<EnvState>(`/v1/environments/${enc(name)}`);
      if (e.status === "ready") {
        info(chalk.dim(`· environment ${name} is ready`));
        done.push(e);
        break;
      }
      if (e.status === "failed") {
        const log = (e.build_log ?? "").trimEnd().split("\n").slice(-40).join("\n");
        throw new Error(
          `The image of environment ${name} failed to build.${log ? `\nEnd of the build log:\n${log}` : ""}\nSee all of it with: bobos environments get ${name}`,
        );
      }
      if (Date.now() > end) {
        throw new Error(`Environment ${name} is still ${e.status} after ${Math.round((Date.now() - start) / 1000)} seconds. Check it with: bobos environments get ${name}`);
      }
      if (Date.now() - lastNote > 15_000) {
        info(chalk.dim(`· environment ${name} is ${e.status} (${Math.round((Date.now() - start) / 1000)}s)`));
        lastNote = Date.now();
      }
      await sleep(interval);
    }
  }
  return done;
}

export async function apply(
  cmd: Command,
  path: string,
  opts: { dryRun?: boolean; yes?: boolean; wait?: boolean },
  only?: "deployment",
) {
  const json = wantsJson(cmd);
  const defs: Definition[] = only === "deployment" ? loadDeployments(path) : loadDefinitions(path);
  const client = clientOf(cmd);

  const plan: (PlanItem & { result: ApplyResult })[] = [];
  for (const def of defs) plan.push(await applyOne(client, def, true));
  // A deployment without `agent_version` pins the agent's current version. Its dry run comes
  // before the agent is applied, so it reports the agent as it is now. When the same apply
  // creates or changes the agent: such a deployment moves to the agent's new version if there
  // is one (a restore of an archived agent keeps its version), and the warnings about the
  // agent's present state go. A deployment with `agent_version` keeps that version.
  const agents = new Map(plan.filter((p) => p.kind === "agent" && p.action !== "unchanged").map((p) => [p.name, p]));
  for (const [i, def] of defs.entries()) {
    const agent = def.kind === "deployment" ? agents.get(String(def.payload.agent)) : undefined;
    if (!agent) continue;
    let item = { ...plan[i], warnings: (plan[i].warnings ?? []).filter((w) => !w.startsWith(`agent ${agent.name} `)) };
    if (item.action === "unchanged" && def.kind === "deployment" && def.payload.agent_version == null && agent.version !== plan[i].result.agent_version) {
      item = { ...item, action: "update", changes: ["agent_version"] };
    }
    plan[i] = item;
  }
  // A store that this apply creates is not there at the deployment's dry run, which warns
  // "memory store <name> does not exist yet". Stores are applied first, so drop that warning.
  const newStores = new Set(plan.filter((p) => p.kind === "memory_store" && p.action === "create").map((p) => p.name));
  for (const [i, def] of defs.entries()) {
    if (def.kind !== "deployment" || !plan[i].warnings?.length) continue;
    plan[i] = { ...plan[i], warnings: plan[i].warnings!.filter((w) => ![...newStores].some((s) => w.startsWith(`memory store ${s} `))) };
  }

  if (opts.dryRun) {
    if (json) printJson({ dry_run: true, plan: plan.map(({ result, ...p }) => p) });
    else print(renderPlan(plan));
    return;
  }
  if (!json) print(renderPlan(plan));

  if (countChanges(plan) === 0) {
    if (!json) print(chalk.dim("Nothing to change."));
    if (opts.wait) await afterApply(client, defs, plan, true, json);
    if (json) printJson({ applied: [], plan: plan.map(({ result, ...p }) => p) });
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
    if (!json && done.action !== "unchanged") {
      const v = done.version === undefined ? "" : done.kind === "agent" ? ` version ${done.version}`
        : done.kind === "deployment" ? ` (agent version ${done.version})` : "";
      const st = done.status && done.status !== "ready" ? ` (${done.status})` : "";
      writeSuccess(`${done.action === "create" ? "Created" : done.action === "update" ? "Updated" : "Applied"} ${kindLabel(done.kind)} ${done.name}${v}${st}`);
    }
  }
  await afterApply(client, defs, plan, opts.wait, json);
  if (json) printJson({ applied: applied.map((a) => ({ kind: a.kind, name: a.name, ...a.result })) });
}

/** With --wait, wait for the environments; otherwise say which ones still build. */
async function afterApply(
  client: ApiClient,
  defs: Definition[],
  plan: (PlanItem & { result: ApplyResult })[],
  wait: boolean | undefined,
  json: boolean,
): Promise<void> {
  const envs = defs.filter((d) => d.kind === "environment").map((d) => d.name);
  if (envs.length === 0) return;
  if (wait) {
    await waitForEnvironments(client, envs);
    return;
  }
  const building = plan.filter((p) => p.kind === "environment" && p.status === "building").map((p) => p.name);
  if (!json) {
    for (const name of building) {
      info(chalk.yellow(`Environment ${name} is building its image. Sessions can use it when it is ready.`) +
        ` Wait with \`bobos apply <path> --wait\`, or check with \`bobos environments get ${name}\`.`);
    }
  }
}

export function registerApply(program: Command): void {
  program
    .command("apply <path>")
    .description(
      "Create or update agents, environments, deployments and memory stores from files: an agent folder, an agent.md, an environment .yaml, a deployment .md, a memory/<name>.yaml, or a project folder",
    )
    .option("--dry-run", "show the plan and change nothing")
    .option("-y, --yes", "apply without asking")
    .option("--wait", "wait until every environment's image is built and ready (progress on stderr)")
    .action(act(async (path: string, opts, cmd: Command) => apply(cmd, path, opts)));
}
