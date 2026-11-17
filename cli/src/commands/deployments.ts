import { randomUUID } from "node:crypto";
import chalk from "chalk";
import type { Command } from "commander";
import { enc } from "../lib/api.js";
import { act, clientOf, Exit } from "../lib/context.js";
import { fmt, getOutputFormat, info, outputDetail, outputList, print, printJson, reportMutation, writeError, writeSuccess } from "../lib/output.js";
import { checkIdempotencyKey, parseDuration, parseInput, readInputFile, runStatus, startRun, waitExitCode, waitForOutcome, type Run } from "../lib/runs.js";
import { apply } from "./apply.js";
import { showWait } from "./sessions.js";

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
  /** `cron` is null for a deployment without a schedule, which only a run call starts. */
  schedule: { cron: string | null; timezone: string };
  state: string;
  paused_reason?: { type: string; error?: { code: string; message: string } } | null;
  owner: { id: string; name: string };
  next_run_at?: string | null;
  upcoming_runs_at?: string[];
  created_at?: string;
  updated_at?: string;
}

/** Deployment state, coloured: active green, paused yellow (red after an error), archived dim. */
export function deploymentStateText(d: Pick<Deployment, "state" | "paused_reason">): string {
  if (d.state === "active") return chalk.green(d.state);
  if (d.state === "archived") return chalk.dim(d.state);
  if (d.paused_reason?.type === "error") return chalk.red(`paused (${d.paused_reason.error?.code ?? "error"})`);
  return chalk.yellow(d.state);
}

const schedule = (d: Deployment) => (d.schedule?.cron ? `${d.schedule.cron} (${d.schedule.timezone})` : "none");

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
            next: (d.upcoming_runs_at ?? []).join(", ") || (d.schedule?.cron ? "none (not active)" : "none"),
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
    .option("--input <json>", "a JSON object for this run; the session's first message gets it in a block of its own")
    .option("--input-file <path|->", "read the input from a file, or from standard input with -")
    .option("--idempotency-key <key>", "the same key and input start at most one session (default: a new key, cli-<uuid>)")
    .option("--retry <duration>", "when the start fails for a reason that can pass, try again for this long, for example 30m")
    .option("--wait", "wait until the session's turn ends, as sessions wait; the exit code follows the outcome")
    .option("--timeout <duration>", "with --wait: stop waiting after this long, for example 2h (exit code 5)")
    .action(
      act(async (name: string, opts, cmd: Command) => {
        if (opts.input !== undefined && opts.inputFile !== undefined) throw new Error("Use --input or --input-file, not both.");
        if (opts.timeout !== undefined && !opts.wait) throw new Error("--timeout needs --wait.");
        if (opts.idempotencyKey !== undefined) checkIdempotencyKey(opts.idempotencyKey);
        const retryMs = opts.retry !== undefined ? parseDuration(opts.retry, "--retry") : undefined;
        const timeoutMs = opts.timeout !== undefined ? parseDuration(opts.timeout, "--timeout") : undefined;
        const input = opts.input !== undefined ? parseInput(opts.input, "--input")
          : opts.inputFile !== undefined ? parseInput(await readInputFile(opts.inputFile), `The input from ${opts.inputFile === "-" ? "standard input" : opts.inputFile}`)
          : undefined;
        const client = clientOf(cmd);
        // With any new option: the run call that takes input and a key. Without them: `.../run`, as before.
        const run = input !== undefined || opts.idempotencyKey !== undefined || retryMs !== undefined || opts.wait
          ? await startRun(client, name, {
            input, key: opts.idempotencyKey ?? `cli-${randomUUID()}`, retryMs, note: (line) => info(chalk.dim(line)),
          })
          : await client.post<Run>(`/v1/deployments/${enc(name)}/run`);
        const json = getOutputFormat(cmd) === "json";
        if (!opts.wait || !run.session_id) {
          if (json) printJson(opts.wait ? { run, wait: null } : run);
          else if (run.session_id) {
            writeSuccess(`Started session ${run.session_id}. Follow it with: bobos sessions connect ${run.session_id}`);
          }
          if (run.error || runStatus(run) !== "started") {
            if (!json) {
              writeError(run.error ? `The run failed: ${run.error.message} (${run.error.code})`
                : `The run ${run.id} is still starting after 3 minutes. Check it with: bobos deployments runs ${name} ${run.id}`);
            }
            throw new Exit(1);
          }
          return;
        }
        if (!json) info(chalk.dim(`Started session ${run.session_id}. Waiting for its turn to end.`));
        let waited: Awaited<ReturnType<typeof waitForOutcome>>;
        try {
          waited = await waitForOutcome(client, run.session_id, { timeoutMs });
        } catch (err) {
          // The session runs: a script still needs its id, to interrupt it or to wait again.
          if (json) printJson({ run, wait: null });
          throw err;
        }
        const { result, timedOut } = waited;
        if (json) printJson({ run, wait: result });
        else showWait(cmd, result, timedOut);
        const code = waitExitCode(result, timedOut);
        if (code !== 0) throw new Exit(code);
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
    .command("runs <name> [run-id]")
    .description("List the runs of a deployment, newest first; with a run id, show that run")
    .option("--failed", "only the runs that could not start a session")
    .option("--limit <n>", "at most this many runs", "50")
    .action(
      act(async (name: string, runId: string | undefined, opts: { failed?: boolean; limit: string }, cmd: Command) => {
        if (runId !== undefined) {
          const r = await clientOf(cmd).request<Run>("GET", `/v1/deployments/${enc(name)}/runs/${enc(runId)}`, { retry: true });
          outputDetail(cmd, r as unknown as Record<string, unknown>, {
            labels: ["ID", "Status", "Trigger", "Agent", "Session", "Error", "Started by", "Created"],
            keys: ["id", "status", "trigger", "agent_version", "session_id", "error", "triggered_by", "created_at"],
            display: {
              ...r,
              status: runStatus(r),
              agent_version: `version ${r.agent_version}`,
              error: r.error ? chalk.red(`${r.error.code}: ${r.error.message}${r.error.retryable ? " (can be tried again)" : ""}`) : "",
              triggered_by: r.triggered_by?.name ?? "",
            },
          });
          return;
        }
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
