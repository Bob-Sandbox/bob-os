import chalk from "chalk";
import type { Command } from "commander";
import { enc } from "../lib/api.js";
import { act, clientOf, Exit } from "../lib/context.js";
import { fmt, getOutputFormat, outputDetail, outputList, print, printJson, reportMutation, writeError, writeSuccess } from "../lib/output.js";
import { apply } from "./apply.js";

interface Deployment {
  name: string;
  description?: string;
  agent: string;
  agent_version: number;
  environment: string;
  repository?: { url: string; ref?: string; push?: string } | null;
  message: string;
  context?: Record<string, unknown> | null;
  memory_stores?: { store: string; access?: string; instructions?: string | null }[];
  schedule: { cron: string; timezone: string };
  state: string;
  paused_reason?: { type: string; error?: { code: string; message: string } } | null;
  owner: { id: string; name: string };
  next_run_at?: string | null;
  upcoming_runs_at?: string[];
  created_at?: string;
  updated_at?: string;
}

interface Run {
  id: string;
  trigger: string;
  scheduled_at?: string | null;
  agent_version: number;
  session_id?: string | null;
  error?: { code: string; message: string } | null;
  created_at: string;
}

/** Deployment state, coloured: active green, paused yellow (red after an error), archived dim. */
export function deploymentStateText(d: Pick<Deployment, "state" | "paused_reason">): string {
  if (d.state === "active") return chalk.green(d.state);
  if (d.state === "archived") return chalk.dim(d.state);
  if (d.paused_reason?.type === "error") return chalk.red(`paused (${d.paused_reason.error?.code ?? "error"})`);
  return chalk.yellow(d.state);
}

const schedule = (d: Deployment) => `${d.schedule.cron} (${d.schedule.timezone})`;

export function registerDeployments(program: Command): void {
  const deps = program.command("deployments").description("Run agents on a schedule");

  deps
    .command("apply <path>")
    .description("Create or update deployments from files: a deployment .md, or a folder of them")
    .option("--dry-run", "show the plan and change nothing")
    .option("-y, --yes", "apply without asking")
    .action(act(async (path: string, opts, cmd: Command) => apply(cmd, path, opts, "deployment")));

  deps
    .command("list")
    .description("List deployments")
    .option("--all", "include archived deployments")
    .action(
      act(async (opts: { all?: boolean }, cmd: Command) => {
        const res = await clientOf(cmd).get<{ deployments: Deployment[] }>("/v1/deployments");
        const rows = (res.deployments ?? []).filter((d) => opts.all || d.state !== "archived");
        await outputList(cmd, res, {
          rows: (res.deployments ?? []) as unknown as Record<string, unknown>[],
          columns: ["NAME", "STATE", "AGENT", "SCHEDULE", "NEXT RUN", "OWNER"],
          keys: ["name", "state", "agent", "schedule", "next_run_at", "owner"],
          hints: {
            name: { protected: true },
            next_run_at: { format: fmt.relativeTime },
            owner: { priority: 1 },
          },
          display: rows.map((d) => ({
            ...d,
            state: deploymentStateText(d),
            agent: `${d.agent} v${d.agent_version}`,
            schedule: schedule(d),
            owner: d.owner?.name,
          })),
        });
      }),
    );

  deps
    .command("get <name>")
    .description("Show a deployment and its next fire times")
    .action(
      act(async (name: string, _opts, cmd: Command) => {
        const d = await clientOf(cmd).get<Deployment>(`/v1/deployments/${enc(name)}`);
        const memory = d.memory_stores?.length ? true : false;
        outputDetail(cmd, d as unknown as Record<string, unknown>, {
          labels: ["Name", "Description", "State", "Paused because", "Agent", "Environment", "Repository",
            ...(memory ? ["Memory"] : []), "Schedule", "Owner", "Next runs", "Updated"],
          keys: ["name", "description", "state", "reason", "agent", "environment", "repository",
            ...(memory ? ["memory"] : []), "schedule", "owner", "next", "updated"],
          display: {
            memory: (d.memory_stores ?? []).map((m) => `${m.store} (${m.access ?? "read_write"})`).join(", "),
            name: d.name,
            description: d.description,
            state: deploymentStateText(d),
            reason: d.paused_reason?.type === "error" ? `${d.paused_reason.error?.message}` : d.paused_reason?.type,
            agent: `${d.agent} version ${d.agent_version}`,
            environment: d.environment,
            repository: d.repository ? `${d.repository.url}${d.repository.ref ? `@${d.repository.ref}` : ""} (push ${d.repository.push ?? "branches"})` : "",
            schedule: schedule(d),
            owner: d.owner?.name,
            next: (d.upcoming_runs_at ?? []).join(", ") || "none (not active)",
            updated: d.updated_at,
          },
        });
        if (getOutputFormat(cmd) === "table") {
          print("");
          print(chalk.dim("message:"));
          print(d.message);
          if (d.context) {
            print("");
            print(chalk.dim("context (added to each run's first message):"));
            print(JSON.stringify(d.context, null, 2));
          }
        }
      }),
    );

  deps
    .command("run <name>")
    .description("Start a session of the deployment now, as its owner; works while paused")
    .action(
      act(async (name: string, _opts, cmd: Command) => {
        const run = await clientOf(cmd).post<Run>(`/v1/deployments/${enc(name)}/run`);
        if (getOutputFormat(cmd) === "json") printJson(run);
        else if (run.session_id) {
          writeSuccess(`Started session ${run.session_id}. Follow it with: bobos sessions connect ${run.session_id}`);
        }
        if (run.error) {
          if (getOutputFormat(cmd) !== "json") writeError(`The run failed: ${run.error.message} (${run.error.code})`);
          throw new Exit(1);
        }
      }),
    );

  for (const [action, verb] of [
    ["pause", "Paused"],
    ["unpause", "Unpaused"],
    ["archive", "Archived"],
  ] as const) {
    const help = {
      pause: "Stop the scheduled runs; running sessions go on",
      unpause: "Run on the schedule again, from the next fire time (missed runs are not made up)",
      archive: "Stop the deployment for good; it cannot be changed again",
    }[action];
    deps
      .command(`${action} <name>`)
      .description(help)
      .action(
        act(async (name: string, _opts, cmd: Command) => {
          const d = await clientOf(cmd).post<Deployment>(`/v1/deployments/${enc(name)}/${action}`);
          const next = action === "unpause" && d.next_run_at ? ` The next run is at ${d.next_run_at}.` : "";
          reportMutation(cmd, d, `${verb} deployment ${name}.${next}`);
        }),
      );
  }

  deps
    .command("runs <name>")
    .description("List the runs of a deployment, newest first")
    .option("--failed", "only the runs that could not start a session")
    .option("--limit <n>", "at most this many runs", "50")
    .action(
      act(async (name: string, opts: { failed?: boolean; limit: string }, cmd: Command) => {
        const res = await clientOf(cmd).get<{ runs: Run[] }>(`/v1/deployments/${enc(name)}/runs`, {
          failed: opts.failed ? true : undefined,
          limit: opts.limit,
        });
        await outputList(cmd, res, {
          rows: (res.runs ?? []) as unknown as Record<string, unknown>[],
          columns: ["STARTED", "TRIGGER", "AGENT", "SESSION", "ERROR"],
          keys: ["created_at", "trigger", "agent_version", "session_id", "error"],
          hints: {
            created_at: { format: fmt.relativeTime },
            session_id: { protected: true },
            error: { priority: 1 },
          },
          display: (res.runs ?? []).map((r) => ({
            ...r,
            agent_version: `v${r.agent_version}`,
            session_id: r.session_id ?? (r.error ? "" : "starting"),
            error: r.error ? chalk.red(`${r.error.code}: ${r.error.message}`) : "",
          })),
        });
      }),
    );
}
