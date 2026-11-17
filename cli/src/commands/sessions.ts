import chalk from "chalk";
import type { Command } from "commander";
import { ApiError, enc, type ApiClient } from "../lib/api.js";
import { act, clientOf, Exit, targetFlag } from "../lib/context.js";
import { fetchEvents, followEvents, type Session, type SessionEvent } from "../lib/events.js";
import { parseMemoryFlag, type MemoryAttachment } from "../lib/memory.js";
import { fmt, getOutputFormat, info, money, outputDetail, outputList, print, reportMutation, sessionStateText, wantsJson } from "../lib/output.js";
import { Renderer, usageLine } from "../lib/render.js";
import { parseDuration, waitExitCode, waitForOutcome, type WaitResult } from "../lib/runs.js";
import { connect } from "./connect.js";
import { confirmed } from "./projects.js";

/** `team-notes (read_write), docs (read_only)`. */
export function memoryText(s: Session): string {
  return (s.memory_stores ?? []).map((m) => `${m.store} (${m.access})`).join(", ");
}

export function describeSession(cmd: Command, s: Session): void {
  const memory = s.memory_stores?.length ? true : false;
  const forked = s.forked_from ? true : false;
  outputDetail(cmd, s as unknown as Record<string, unknown>, {
    labels: ["ID", "Title", "Agent", "Environment", "Repository", ...(memory ? ["Memory"] : []), ...(forked ? ["Forked from"] : []), "State", "Turns", "Cost", "Created", "Updated", "Last event"],
    keys: ["id", "title", "agent", "environment", "repository", ...(memory ? ["memory"] : []), ...(forked ? ["forked"] : []), "state", "turns", "cost", "created_at", "updated_at", "last_seq"],
    display: {
      memory: memoryText(s),
      forked: s.forked_from ? `${s.forked_from.session} (at event ${s.forked_from.seq})` : "",
      ...s,
      agent: `${s.agent}${s.agent_version !== undefined ? ` (version ${s.agent_version})` : ""}`,
      repository: s.repository
        ? `${s.repository.url}${s.repository.ref ? ` @ ${s.repository.ref}` : ""}${s.repository.push ? ` (push: ${s.repository.push})` : ""}`
        : "",
      state: sessionStateText(s.state, s.reason),
      cost: money(s.usage?.total_cost),
    },
  });
  if (getOutputFormat(cmd) !== "table") return;
  for (const a of s.pending_approvals ?? []) {
    print(chalk.yellow(`approval ${a.id}: ${a.tool} ${JSON.stringify(a.input)}`));
  }
}

const PUSH_RULES = ["branches", "session", "all", "off"];

function stateText(s: Session | undefined): string {
  return `${s?.state ?? "?"}${s?.reason ? ` (${s.reason})` : ""}`;
}

/** A wait result: the raw result as JSON, else the outcome, the state, and what to do next. */
export function showWait(cmd: Command, r: WaitResult, timedOut: boolean): void {
  const s = r.session;
  if (timedOut) info(chalk.yellow("The wait timed out. The turn still runs."));
  outputDetail(cmd, r as unknown as Record<string, unknown>, {
    labels: ["Session", "Outcome", "State", ...(r.error ? ["Error"] : [])],
    keys: ["session", "outcome", "state", ...(r.error ? ["error"] : [])],
    display: {
      session: s?.id,
      outcome: r.outcome ?? "none yet (the turn still runs)",
      state: s ? sessionStateText(s.state, s.reason) : "",
      error: r.error?.message,
    },
  });
  if (getOutputFormat(cmd) !== "table" || r.outcome !== "awaiting_approval" || !s) return;
  const p = targetFlag(cmd);
  for (const a of s.pending_approvals ?? []) {
    print(chalk.yellow(`approval ${a.id}: ${a.tool} ${JSON.stringify(a.input)}`));
    print(`  bobos${p} sessions approve|deny ${s.id} ${a.id}`);
  }
}

async function result(client: ApiClient, cmd: Command, id: string, patch: boolean): Promise<void> {
  const r = await client.request<any>("GET", `/v1/sessions/${enc(id)}/result`, { query: { patch }, retry: true });
  if (wantsJson(cmd)) return outputDetail(cmd, r, { labels: [], keys: [] });
  const ws = r.workspace ?? {};
  const s: Session | undefined = r.session;
  if (s) {
    print(chalk.dim(`session ${s.id}: ${s.state}${s.reason ? ` (${s.reason})` : ""}`));
  }
  print(chalk.bold("Answer:"));
  print(r.answer ? String(r.answer) : chalk.dim("(no answer yet)"));
  print("");
  const u = usageLine(r.usage);
  if (u) print(`${chalk.bold("Usage:")} ${u}`);
  if (ws.branch) print(`${chalk.bold("Branch:")} ${ws.branch}${ws.head_commit ? ` at ${String(ws.head_commit).slice(0, 12)}` : ""}`);
  // A server from before the integration API sends no `pull_requests`.
  for (const pr of (r.pull_requests ?? []) as { url: string }[]) print(`${chalk.bold("Pull request:")} ${pr.url}`);
  const files = (ws.changed_files ?? []) as { path: string; status: string }[];
  print(`${chalk.bold("Changes:")} ${files.length} file${files.length === 1 ? "" : "s"}`);
  for (const f of files) print(`  ${f.status} ${f.path}`);
  if (patch) {
    print("");
    if (ws.patch) {
      process.stdout.write(String(ws.patch).endsWith("\n") ? ws.patch : ws.patch + "\n");
      if (ws.patch_truncated) info(chalk.yellow("The patch is cut at 256 KB. Push the branch to get all the changes."));
    } else print(chalk.dim("(no patch)"));
  } else if (files.length > 0) {
    print(chalk.dim(`See the patch: bobos${targetFlag(cmd)} sessions result ${id} --patch`));
  }
}

function printEvents(cmd: Command, events: SessionEvent[], renderer: Renderer): void {
  for (const ev of events) {
    if (wantsJson(cmd)) process.stdout.write(JSON.stringify(ev) + "\n");
    else renderer.event(ev);
  }
}

function sessionAction(path: string, verb: string) {
  return act(async (id: string, _opts, cmd: Command) => {
    const s = await clientOf(cmd).post<Session>(`/v1/sessions/${enc(id)}${path}`);
    reportMutation(cmd, s, `${verb} ${id}: ${stateText(s)}`);
  });
}

function approvalAction(decision: "allow" | "deny") {
  return act(async (id: string, approvalId: string, _opts, cmd: Command) => {
    const s = await clientOf(cmd).post<Session>(
      `/v1/sessions/${enc(id)}/approvals/${enc(approvalId)}`,
      { decision },
    );
    reportMutation(cmd, s, `${decision === "allow" ? "Allowed" : "Denied"} ${approvalId}. Session ${id} is ${stateText(s)}.`);
  });
}

export function registerSessions(program: Command): void {
  const sessions = program.command("sessions").description("Run and follow sessions");

  sessions
    .command("start <agent>")
    .description("Start a session: give an agent a task")
    .requiredOption("-m, --message <text>", "the first message (the task)")
    .option("--repo <url>", "an HTTPS git repository to clone into the workspace")
    .option("--ref <ref>", "branch, tag or commit of the repository")
    .option("--push <rule>", `what Bob may push: ${PUSH_RULES.join(", ")} (default: branches)`)
    .option("--read-only", "Bob may not push or open pull requests (the same as --push off)")
    .option("--env <environment>", "the environment (default: default)")
    .option("--title <title>", "a title for the session")
    .option("--agent-version <n>", "a specific agent version")
    .option(
      "--memory <store[:access]>",
      "attach a memory store, read_write (the default) or read_only, as <store>[:read_only|:read_write]; repeatable",
      (v: string, prev: MemoryAttachment[] = []) => [...prev, parseMemoryFlag(v)],
    )
    .option("--connect", "attach to the session at once")
    .action(
      act(async (agent: string, opts, cmd: Command) => {
        if (opts.ref && !opts.repo) throw new Error("--ref needs --repo.");
        if (opts.push !== undefined && !PUSH_RULES.includes(opts.push)) {
          throw new Error(`Invalid --push ${opts.push}: use ${PUSH_RULES.join(", ")}.`);
        }
        if (opts.readOnly && opts.push !== undefined && opts.push !== "off") {
          throw new Error(`--read-only means --push off; it cannot be used with --push ${opts.push}.`);
        }
        const push: string | undefined = opts.readOnly ? "off" : opts.push;
        if (push && !opts.repo) throw new Error(`${opts.readOnly ? "--read-only" : "--push"} needs --repo.`);
        const body: Record<string, unknown> = { agent, message: opts.message };
        if (opts.agentVersion) body.agent_version = Number(opts.agentVersion);
        if (opts.env) body.environment = opts.env;
        if (opts.title) body.title = opts.title;
        if (opts.repo) body.repository = { url: opts.repo, ...(opts.ref ? { ref: opts.ref } : {}), ...(push ? { push } : {}) };
        if (opts.memory) body.memory_stores = opts.memory;
        const client = clientOf(cmd);
        let s: Session;
        try {
          s = await client.post<Session>("/v1/sessions", body);
        } catch (err) {
          if (err instanceof ApiError && err.code === "environment_not_ready") {
            const env = opts.env ?? "default";
            err.message +=
              `. Its image is still building, or its build failed. Check it with \`bobos${targetFlag(cmd)} environments get ${env}\`, ` +
              `or wait for it with \`bobos${targetFlag(cmd)} apply <environment file> --wait\`.`;
          }
          throw err;
        }
        if (opts.connect) {
          info(chalk.dim(`Started session ${s.id}.`));
          return connect(client, cmd, s.id);
        }
        const rule = s.repository ? `, push: ${s.repository.push ?? "branches"}` : "";
        const mem = s.memory_stores?.length ? `, memory: ${memoryText(s)}` : "";
        reportMutation(cmd, s, `Started session ${chalk.bold(s.id)} (${s.state}${rule}${mem}).`);
        if (wantsJson(cmd)) return;
        const p = targetFlag(cmd);
        info("");
        info(`  bobos${p} sessions connect ${s.id}    follow it, talk to it, approve actions`);
        info(`  bobos${p} sessions result ${s.id}     the answer and the changes`);
      }),
    );

  sessions
    .command("list")
    .description("List sessions")
    .option("--agent <agent>", "only this agent")
    .option("--state <state>", "only this state: running, idle or ended")
    .option("--limit <n>", "at most this many")
    .option("--mine", "only the sessions that you started")
    .action(
      act(async (opts, cmd: Command) => {
        const res = await clientOf(cmd).get<{ sessions: Session[] }>("/v1/sessions", {
          agent: opts.agent,
          state: opts.state,
          limit: opts.limit,
          mine: opts.mine ? true : undefined,
        });
        const rows = (res.sessions ?? []) as unknown as Record<string, unknown>[];
        // Who started each session; a server from before projects does not say.
        const by = rows.some((r) => r.created_by);
        await outputList(cmd, res, {
          rows,
          columns: ["ID", "AGENT", "STATE", ...(by ? ["BY"] : []), "TITLE", "TURNS", "COST", "UPDATED"],
          keys: ["id", "agent", "state", ...(by ? ["created_by"] : []), "title", "turns", "cost", "updated_at"],
          hints: {
            id: { protected: true },
            agent: { protected: true },
            state: { format: (_v, row) => sessionStateText(String(row.state ?? ""), row.reason as string | null) },
            created_by: { format: (v) => String((v as { name?: string } | undefined)?.name ?? ""), priority: 1 },
            title: { priority: 1 },
            cost: { format: (_v, row) => money((row.usage as { total_cost?: number } | undefined)?.total_cost) },
            updated_at: { format: fmt.relativeTime, priority: 2 },
          },
        });
      }),
    );

  sessions
    .command("get <id>")
    .description("Show a session")
    .action(
      act(async (id: string, _opts, cmd: Command) => {
        const s = await clientOf(cmd).get<Session>(`/v1/sessions/${enc(id)}`);
        describeSession(cmd, s);
      }),
    );

  sessions
    .command("connect <id>")
    .description("Attach the terminal to a session: follow it, talk to it, approve actions")
    .action(act(async (id: string, _opts, cmd: Command) => connect(clientOf(cmd), cmd, id)));

  sessions
    .command("send <id> <text>")
    .description("Send a message to an idle session")
    .action(
      act(async (id: string, text: string, _opts, cmd: Command) => {
        const s = await clientOf(cmd).post<Session>(`/v1/sessions/${enc(id)}/messages`, { message: text });
        reportMutation(cmd, s, `Sent. Session ${id} is ${s.state}.`);
      }),
    );

  sessions
    .command("fork <id>")
    .description("Start a new session from a copy of this one: its workspace, its files and Bob's conversation")
    .option("--agent-version <n>", "the agent version of the new session: a number, or latest (default: the same as the session)")
    .option("--env <environment>", "the environment of the new session (default: the same as the session)")
    .option("--title <title>", "a title for the new session (default: the session's title with (fork))")
    .option("-m, --message <text>", "a first message: the new session starts a turn at once")
    .option("--empty", "do not copy Bob's conversation: Bob starts a new one on the copied workspace")
    .option("--connect", "attach to the new session at once")
    .action(
      act(async (id: string, opts, cmd: Command) => {
        const body: Record<string, unknown> = {};
        if (opts.agentVersion !== undefined) {
          const v = String(opts.agentVersion);
          if (v !== "latest" && !/^[1-9][0-9]*$/.test(v)) throw new Error(`Invalid --agent-version ${v}: use a number or latest.`);
          body.agent_version = v === "latest" ? "latest" : Number(v);
        }
        if (opts.env) body.environment = opts.env;
        if (opts.title) body.title = opts.title;
        if (opts.message !== undefined) body.message = opts.message;
        if (opts.empty) body.empty = true;
        const client = clientOf(cmd);
        const s = await client.post<Session>(`/v1/sessions/${enc(id)}/fork`, body);
        if (opts.connect) {
          info(chalk.dim(`Forked ${id} to session ${s.id}.`));
          return connect(client, cmd, s.id);
        }
        const version = s.agent_version !== undefined ? `, ${s.agent} version ${s.agent_version}` : "";
        reportMutation(cmd, s, `Forked ${id} to session ${chalk.bold(s.id)} (${s.state}${version}${opts.empty ? ", new conversation" : ""}).`);
        if (wantsJson(cmd)) return;
        const p = targetFlag(cmd);
        info("");
        info(`  bobos${p} sessions ${s.state === "running" ? "connect" : "send"} ${s.id}${s.state === "running" ? "" : " <text>"}    continue in the new session`);
      }),
    );

  sessions
    .command("restart <id>")
    .description("Continue a session in place: stop its turn, clear a stuck run, optionally move it to another agent version")
    .option("--agent-version <n>", "the agent version for the next turns: a number, or latest (default: keep the session's)")
    .option("-m, --message <text>", "a message: a turn starts at once (only the member who started the session)")
    .option("--connect", "attach to the session at once")
    .action(
      act(async (id: string, opts, cmd: Command) => {
        const body: Record<string, unknown> = {};
        if (opts.agentVersion !== undefined) {
          const v = String(opts.agentVersion);
          if (v !== "latest" && !/^[1-9][0-9]*$/.test(v)) throw new Error(`Invalid --agent-version ${v}: use a number or latest.`);
          body.agent_version = v === "latest" ? "latest" : Number(v);
        }
        if (opts.message !== undefined) body.message = opts.message;
        const client = clientOf(cmd);
        const s = await client.post<Session>(`/v1/sessions/${enc(id)}/restart`, body);
        if (opts.connect) {
          info(chalk.dim(`Restarted session ${id}.`));
          return connect(client, cmd, s.id);
        }
        const version = s.agent_version !== undefined ? `, ${s.agent} version ${s.agent_version}` : "";
        reportMutation(cmd, s, `Restarted session ${chalk.bold(s.id)} (${stateText(s)}${version}).`);
      }),
    );

  sessions.command("interrupt <id>").description("Stop the current turn").action(sessionAction("/interrupt", "Interrupted"));
  sessions.command("push <id>").description("Push the session's branch to the repository").action(sessionAction("/push", "Pushing the branch of"));
  sessions.command("archive <id>").description("End a session for good; its events stay readable").action(sessionAction("/archive", "Archived"));
  sessions
    .command("delete <id>")
    .description("Delete a session for good: its events, result and workspace")
    .option("-y, --yes", "do not ask for confirmation")
    .action(
      act(async (id: string, opts: { yes?: boolean }, cmd: Command) => {
        await confirmed(opts.yes, `Delete the session ${id}? This cannot be undone.`, `Deleting the session ${id} cannot be undone.`);
        await clientOf(cmd).delete(`/v1/sessions/${enc(id)}`);
        reportMutation(cmd, { id, deleted: true }, `Deleted session ${id}.`);
      }),
    );
  sessions.command("approve <id> <approval-id>").description("Allow an action that waits for approval").action(approvalAction("allow"));
  sessions.command("deny <id> <approval-id>").description("Refuse an action that waits for approval").action(approvalAction("deny"));

  sessions
    .command("events <id>")
    .description("Print the event log of a session (with --follow, JSON lines when piped)")
    .option("--after <seq>", "only events after this seq", "0")
    .option("-f, --follow", "keep following new events")
    .action(
      act(async (id: string, opts: { after: string; follow?: boolean }, cmd: Command) => {
        const client = clientOf(cmd);
        const renderer = new Renderer();
        const after = Number(opts.after);
        if (!Number.isInteger(after) || after < 0) throw new Error(`Invalid --after ${opts.after}.`);
        const { events, last_seq } = await fetchEvents(client, id, after);
        if (!opts.follow && wantsJson(cmd)) {
          return await outputList(cmd, { events, last_seq }, { rows: events as unknown as Record<string, unknown>[], columns: [], keys: [] });
        }
        printEvents(cmd, events, renderer);
        if (!opts.follow) return;
        const lastSeen = events.reduce((m, e) => Math.max(m, e.seq ?? 0), after);
        const controller = new AbortController();
        process.once("SIGINT", () => controller.abort());
        await followEvents(client, id, {
          after: lastSeen,
          signal: controller.signal,
          onEvent: (ev) => printEvents(cmd, [ev], renderer),
          onReconnect: (seq) => info(chalk.dim(`(stream dropped; connecting again after ${seq})`)),
        });
        renderer.endLine();
      }),
    );

  sessions
    .command("wait <id>")
    .description("Wait until the session's turn ends; the exit code is 0 completed, 3 awaiting approval, 4 another end, 5 timed out")
    .option("--timeout <duration>", "stop waiting after this long, for example 30m (default: no limit)")
    .action(
      act(async (id: string, opts: { timeout?: string }, cmd: Command) => {
        const timeoutMs = opts.timeout !== undefined ? parseDuration(opts.timeout, "--timeout") : undefined;
        const { result: r, timedOut } = await waitForOutcome(clientOf(cmd), id, { timeoutMs });
        showWait(cmd, r, timedOut);
        const code = waitExitCode(r, timedOut);
        if (code !== 0) throw new Exit(code);
      }),
    );

  sessions
    .command("result <id>")
    .description("Show the answer, the usage and the changes")
    .option("--patch", "include the patch")
    .action(act(async (id: string, opts: { patch?: boolean }, cmd: Command) => result(clientOf(cmd), cmd, id, Boolean(opts.patch))));
}

export { result as showResult };
