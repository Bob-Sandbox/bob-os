import type { Command } from "commander";
import { ApiError, enc } from "../lib/api.js";
import { act, clientOf, Exit, targetOf } from "../lib/context.js";
import { fmt, getOutputFormat, money, outputDetail, outputList, print, reportMutation, sessionStateText, writeTable } from "../lib/output.js";
import { getMe } from "./servers.js";

/** `GET /v1/status`, or `GET /v1/health` of a server from before 0.2. */
async function status(cmd: Command) {
  const target = targetOf(cmd);
  const client = clientOf(cmd);
  let s: Record<string, any>;
  let old = false;
  try {
    s = await client.get<Record<string, any>>("/v1/status");
  } catch (err) {
    if (!(err instanceof ApiError) || err.status !== 404 || err.code === "project_not_found") throw err;
    s = await client.get<Record<string, any>>("/v1/health");
    old = true;
  }
  const sessions = s.sessions ?? {};
  // The JSON output stays the raw /v1/status; the table also names the project: the pinned one
  // (`projects use`, --project, BOBOS_PROJECT_NAME), else the project of the key, from /v1/me.
  const me = old || getOutputFormat(cmd) !== "table" ? undefined : await getMe(client);
  outputDetail(cmd, s, {
    labels: ["Server", "Project", "Version", "Sandbox image", "Backend", "Stack", "Engine", "Database", "Sessions", "Sandboxes"],
    keys: ["server", "project", "version", "sandbox_image", "sandbox_backend", "stack", "engine", "database", "sessions", "sandboxes"],
    display: {
      server: `${target.name} · ${target.url}`,
      project: target.project ?? me?.project ?? "",
      version: s.version,
      sandbox_image: s.sandbox_image,
      sandbox_backend: s.sandbox_backend,
      stack: s.stack,
      engine: s.engine,
      database: s.database,
      sessions: old ? "(this server is older than 0.2 and has no /v1/status)"
        : `${sessions.running ?? 0} running, ${sessions.idle ?? 0} idle, ${sessions.awaiting_approval ?? 0} awaiting approval`,
      sandboxes: old ? "" : `${s.sandboxes?.running ?? 0} running`,
    },
  });
  const bad = (v: unknown) => v !== undefined && v !== "ok";
  if (bad(s.engine) || bad(s.database) || (s.status !== undefined && s.status !== "ok")) throw new Exit(1);
}

async function usage(cmd: Command, opts: { days?: string; agent?: string }) {
  if (opts.days !== undefined && !/^[1-9]\d*$/.test(opts.days)) throw new Error(`Invalid --days ${opts.days}. Use a whole number of days.`);
  const u = await clientOf(cmd).get<Record<string, any>>("/v1/usage", { days: opts.days, agent: opts.agent });
  const t = u.totals ?? {};
  outputDetail(cmd, u, {
    labels: ["Period", "Sessions", "Turns", "Cost"],
    keys: ["period", "sessions", "turns", "cost"],
    display: {
      period: `${opts.days ? `last ${opts.days} days` : "the server's default period"}${opts.agent ? `, agent ${opts.agent}` : ""}`,
      sessions: t.sessions,
      turns: t.turns,
      cost: money(t.cost),
    },
  });
  if (getOutputFormat(cmd) !== "table") return;
  const spec = (first: string, key: string) => ({
    columns: [first, "SESSIONS", "TURNS", "COST"],
    keys: [key, "sessions", "turns", "cost"],
    hints: { [key]: { protected: true }, cost: { format: (v: unknown) => money(v) } },
  });
  const byAgent = (u.by_agent ?? []) as Record<string, unknown>[];
  if (byAgent.length > 0) {
    print("");
    await writeTable(byAgent, spec("AGENT", "agent"));
  }
  const byMember = (u.by_member ?? []) as Record<string, unknown>[];
  if (byMember.length > 0) {
    print("");
    await writeTable(byMember, spec("MEMBER", "member"));
  }
  const byDay = ((u.by_day ?? []) as Record<string, unknown>[]).map((d) => ({ ...d, date: d.date ?? d.day }));
  if (byDay.length > 0) {
    print("");
    await writeTable(byDay, spec("DAY", "date"));
  }
}

function registerSandboxes(program: Command): void {
  const sandboxes = program.command("sandboxes").description("See and stop the sandboxes of running sessions");

  sandboxes
    .command("list")
    .description("List the sandboxes")
    .action(
      act(async (_opts, cmd: Command) => {
        const res = await clientOf(cmd).get<{ sandboxes: any[] }>("/v1/sandboxes");
        await outputList(cmd, res, {
          rows: res.sandboxes ?? [],
          columns: ["SESSION", "AGENT", "STATE", "STARTED", "CONTAINERS"],
          keys: ["session_id", "agent", "state", "started_at", "containers"],
          hints: {
            session_id: { protected: true },
            state: { format: (v) => sessionStateText(String(v ?? "")) },
            started_at: { format: fmt.relativeTime },
            containers: { format: (v, row, ctx) => fmt.list(Array.isArray(v) ? v.map((c: any) => (typeof c === "string" ? c : c?.name ?? c?.id ?? JSON.stringify(c))) : v, row, ctx), priority: 1 },
          },
        });
      }),
    );

  sandboxes
    .command("stop <session-id>")
    .description("Stop the sandbox of a session. The session becomes idle (interrupted)")
    .action(
      act(async (id: string, _opts, cmd: Command) => {
        const res = await clientOf(cmd).post<any>(`/v1/sandboxes/${enc(id)}/stop`);
        reportMutation(cmd, res ?? { session_id: id, stopped: true }, `Stopped the sandbox of session ${id}.`);
      }),
    );
}

export function registerPlatform(program: Command): void {
  program
    .command("status")
    .description("Show the version and the state of the current server")
    .action(act(async (_opts, cmd: Command) => status(cmd)));

  program
    .command("usage")
    .description("Show the sessions, turns and cost of the current server")
    .option("--days <n>", "the last n days")
    .option("--agent <agent>", "only this agent")
    .action(act(async (opts, cmd: Command) => usage(cmd, opts)));

  registerSandboxes(program);
}
