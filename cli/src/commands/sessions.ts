import chalk from "chalk";
import type { Command } from "commander";
import { ApiError, enc, type ApiClient } from "../lib/api.js";
import { act, clientOf, projectOf } from "../lib/context.js";
import { fetchEvents, followEvents, type Session, type SessionEvent } from "../lib/events.js";
import { ago, fields, info, money, print, printJson, table, wantsJson } from "../lib/output.js";
import { Renderer, usageLine } from "../lib/render.js";
import { connect } from "./connect.js";
import { DEFAULT_PROJECT } from "../lib/config.js";

export function projectFlag(cmd: Command): string {
  const p = projectOf(cmd);
  return p === DEFAULT_PROJECT ? "" : ` --project ${p}`;
}

export function describeSession(s: Session): void {
  fields([
    ["id", s.id],
    ["title", s.title],
    ["agent", `${s.agent}${s.agent_version !== undefined ? ` (version ${s.agent_version})` : ""}`],
    ["environment", s.environment],
    ["repository", s.repository ? `${s.repository.url}${s.repository.ref ? ` @ ${s.repository.ref}` : ""}` : undefined],
    ["state", `${s.state}${s.reason ? ` (${s.reason})` : ""}`],
    ["turns", s.turns],
    ["cost", money(s.usage?.total_cost)],
    ["created", s.created_at],
    ["updated", s.updated_at],
    ["last event", s.last_seq],
  ]);
  for (const a of s.pending_approvals ?? []) {
    print(chalk.yellow(`approval ${a.id}: ${a.tool} ${JSON.stringify(a.input)}`));
  }
}

async function result(client: ApiClient, cmd: Command, id: string, patch: boolean): Promise<void> {
  const r = await client.get<any>(`/v1/sessions/${enc(id)}/result`, { patch });
  if (wantsJson(cmd)) return printJson(r);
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
    print(chalk.dim(`See the patch: bobos${projectFlag(cmd)} sessions result ${id} --patch`));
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
    if (wantsJson(cmd)) return printJson(s);
    print(`${verb} ${id}: ${s?.state ?? ""}${s?.reason ? ` (${s.reason})` : ""}`);
  });
}

function approvalAction(decision: "allow" | "deny") {
  return act(async (id: string, approvalId: string, _opts, cmd: Command) => {
    const s = await clientOf(cmd).post<Session>(
      `/v1/sessions/${enc(id)}/approvals/${enc(approvalId)}`,
      { decision },
    );
    if (wantsJson(cmd)) return printJson(s);
    print(`${decision === "allow" ? "Allowed" : "Denied"} ${approvalId}. Session ${id} is ${s?.state ?? "?"}.`);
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
    .option("--env <environment>", "the environment (default: default)")
    .option("--title <title>", "a title for the session")
    .option("--agent-version <n>", "a specific agent version")
    .option("--connect", "attach to the session at once")
    .action(
      act(async (agent: string, opts, cmd: Command) => {
        if (opts.ref && !opts.repo) throw new Error("--ref needs --repo.");
        const body: Record<string, unknown> = { agent, message: opts.message };
        if (opts.agentVersion) body.agent_version = Number(opts.agentVersion);
        if (opts.env) body.environment = opts.env;
        if (opts.title) body.title = opts.title;
        if (opts.repo) body.repository = { url: opts.repo, ...(opts.ref ? { ref: opts.ref } : {}) };
        const client = clientOf(cmd);
        let s: Session;
        try {
          s = await client.post<Session>("/v1/sessions", body);
        } catch (err) {
          if (err instanceof ApiError && err.code === "environment_not_ready") {
            const env = opts.env ?? "default";
            err.message +=
              `. Its image is still building, or its build failed. Check it with \`bobos${projectFlag(cmd)} environments get ${env}\`, ` +
              `or wait for it with \`bobos${projectFlag(cmd)} apply <environment file> --wait\`.`;
          }
          throw err;
        }
        if (opts.connect) {
          info(chalk.dim(`Started session ${s.id}.`));
          return connect(client, cmd, s.id);
        }
        if (wantsJson(cmd)) return printJson(s);
        const p = projectFlag(cmd);
        print(`Started session ${chalk.bold(s.id)} (${s.state}).`);
        print("");
        print(`  bobos${p} sessions connect ${s.id}    follow it, talk to it, approve actions`);
        print(`  bobos${p} sessions result ${s.id}     the answer and the changes`);
      }),
    );

  sessions
    .command("list")
    .description("List sessions")
    .option("--agent <agent>", "only this agent")
    .option("--state <state>", "only this state: running, idle or ended")
    .option("--limit <n>", "at most this many")
    .action(
      act(async (opts, cmd: Command) => {
        const res = await clientOf(cmd).get<{ sessions: Session[] }>("/v1/sessions", {
          agent: opts.agent,
          state: opts.state,
          limit: opts.limit,
        });
        if (wantsJson(cmd)) return printJson(res);
        table(
          ["ID", "AGENT", "STATE", "TITLE", "TURNS", "COST", "UPDATED"],
          (res.sessions ?? []).map((s) => [
            s.id,
            s.agent,
            `${s.state}${s.reason ? ` (${s.reason})` : ""}`,
            (s.title ?? "").slice(0, 40),
            s.turns,
            money(s.usage?.total_cost),
            ago(s.updated_at),
          ]),
        );
      }),
    );

  sessions
    .command("get <id>")
    .description("Show a session")
    .action(
      act(async (id: string, _opts, cmd: Command) => {
        const s = await clientOf(cmd).get<Session>(`/v1/sessions/${enc(id)}`);
        if (wantsJson(cmd)) return printJson(s);
        describeSession(s);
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
        if (wantsJson(cmd)) return printJson(s);
        print(`Sent. Session ${id} is ${s.state}.`);
      }),
    );

  sessions.command("interrupt <id>").description("Stop the current turn").action(sessionAction("/interrupt", "Interrupted"));
  sessions.command("push <id>").description("Push the session's branch to the repository").action(sessionAction("/push", "Pushing the branch of"));
  sessions.command("archive <id>").description("End a session for good; its events stay readable").action(sessionAction("/archive", "Archived"));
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
          return printJson({ events, last_seq });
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
    .command("result <id>")
    .description("Show the answer, the usage and the changes")
    .option("--patch", "include the patch")
    .action(act(async (id: string, opts: { patch?: boolean }, cmd: Command) => result(clientOf(cmd), cmd, id, Boolean(opts.patch))));
}

export { result as showResult };
