import { randomBytes } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { Readable, Writable } from "node:stream";
import {
  agent,
  methods,
  ndJsonStream,
  PROTOCOL_VERSION,
  RequestError,
  type AgentContext,
  type ContentBlock,
  type PromptResponse,
  type StopReason,
} from "@agentclientprotocol/sdk";
import type { Command } from "commander";
import { ApiError, enc, type ApiClient } from "../lib/api.js";
import { newTranslateState, toolCall, translate, type TranslateState } from "../lib/acp.js";
import { bobosHome } from "../lib/config.js";
import { act, clientOf, targetOf } from "../lib/context.js";
import { fetchEvents, followEvents, type Session, type SessionEvent } from "../lib/events.js";
import { parseMemoryFlag, type MemoryAttachment } from "../lib/memory.js";
import { info } from "../lib/output.js";
import { cliVersion } from "../lib/source.js";

const PUSH_RULES = ["branches", "session", "all", "off"];

/**
 * The id that `session/new` gives before the Bob OS session exists: Bob OS starts a session with
 * its first message, and ACP names the session before that. The first prompt starts the session.
 */
const PENDING = "pending_";

/** A failed Bob OS call or turn. Not -32603: acpx sends a prompt again after that code. */
const BOBOS_ERROR = -32010;

interface AcpOptions {
  session?: string;
  agent?: string;
  repo?: string;
  ref?: string;
  push?: string;
  readOnly?: boolean;
  env?: string;
  title?: string;
  agentVersion?: string;
  memory?: MemoryAttachment[];
}

/** Where pending ids are mapped to the sessions that their first prompt started, for later runs of `bobos acp`. */
function mapPath(): string {
  return join(bobosHome(), "acp-sessions.json");
}

function readMap(): Record<string, { server: string; session: string }> {
  try {
    return JSON.parse(readFileSync(mapPath(), "utf8"));
  } catch {
    return {};
  }
}

function remember(pending: string, server: string, session: string): void {
  const map = readMap();
  map[pending] = { server, session };
  mkdirSync(bobosHome(), { recursive: true });
  writeFileSync(mapPath(), JSON.stringify(map, null, 2) + "\n", { mode: 0o600 });
}

/** A Bob OS error as an ACP error with its message. */
function acpError(err: unknown, sessionId?: string): RequestError {
  if (err instanceof RequestError) return err;
  if (err instanceof ApiError) {
    if (err.status === 404 && sessionId) return Object.assign(RequestError.sessionNotFound(sessionId), { message: err.message });
    const code = err.status === 401 ? -32000 : err.status === 404 ? -32002 : BOBOS_ERROR;
    return new RequestError(code, err.message, { bobos: { status: err.status, code: err.code } });
  }
  return new RequestError(BOBOS_ERROR, err instanceof Error ? err.message : String(err));
}

function promptText(prompt: ContentBlock[]): string {
  return prompt
    .map((b) => (b.type === "text" ? b.text : b.type === "resource_link" ? b.uri : b.type === "resource" ? b.resource.uri : ""))
    .filter(Boolean)
    .join("\n");
}

/** The ACP stop reason of a turn that ended in this state, or an error. */
function stopReason(session: string, state: string, reason: string | null, error: string | undefined): StopReason {
  if (state === "idle" && reason === "end_turn") return "end_turn";
  if (state === "idle" && (reason === "interrupted" || reason === "restarted")) return "cancelled";
  if (state === "idle" && reason === "limit") return "max_turn_requests";
  throw new RequestError(BOBOS_ERROR, error ?? `The turn ended: ${state}${reason ? ` (${reason})` : ""}.`, { bobos: { session, state, reason } });
}

/**
 * Serve ACP on stdin and stdout. stdout carries only ACP messages; notes go to stderr. The
 * session does not depend on the client: when stdin closes, this exits and the session goes on.
 */
async function serve(cmd: Command, opts: AcpOptions): Promise<void> {
  let api: ApiClient | undefined;
  let server = "";
  /** ACP session id to Bob OS session id; undefined while the session is pending. */
  const sessions = new Map<string, string | undefined>();
  /** The live turn of each ACP session. */
  const turns = new Map<string, { real: string; cancelled: boolean }>();
  const abort = new AbortController();

  const client = (): ApiClient => {
    if (!api) throw RequestError.invalidRequest(undefined, "Call initialize first.");
    return api;
  };

  /** The Bob OS session of an ACP session id, or undefined for a pending one. Checks that it exists. */
  async function attach(id: string): Promise<string | undefined> {
    let real = sessions.get(id);
    if (real === undefined && !sessions.has(id)) {
      if (id.startsWith(PENDING)) {
        const known = readMap()[id];
        if (known && known.server !== server) throw RequestError.sessionNotFound(id);
        if (!known && !opts.agent) throw RequestError.sessionNotFound(id);
        real = known?.session;
      } else {
        real = id;
      }
    }
    if (real !== undefined) {
      try {
        await client().get<Session>(`/v1/sessions/${enc(real)}`);
      } catch (err) {
        throw acpError(err, id);
      }
    }
    sessions.set(id, real);
    return real;
  }

  const meta = (real: string | undefined) => (real ? { agentSessionId: real, bobos: { session: real } } : undefined);

  /** Send the ACP form of events to the client. */
  async function forward(ctx: AgentContext, sessionId: string, events: SessionEvent[], state: TranslateState, replay: boolean) {
    for (const ev of events) {
      for (const t of translate(ev, state, replay)) {
        if ("update" in t) await ctx.notify(methods.client.session.update, { sessionId, update: t.update });
        else await ctx.notify("_bobos/event", { sessionId, _meta: { bobos: { event: t.extension } } });
      }
    }
  }

  async function startSession(message: string): Promise<Session> {
    const push = opts.readOnly ? "off" : opts.push;
    const body: Record<string, unknown> = { agent: opts.agent, message };
    if (opts.agentVersion) body.agent_version = Number(opts.agentVersion);
    if (opts.env) body.environment = opts.env;
    if (opts.title) body.title = opts.title;
    if (opts.repo) body.repository = { url: opts.repo, ...(opts.ref ? { ref: opts.ref } : {}), ...(push ? { push } : {}) };
    if (opts.memory) body.memory_stores = opts.memory;
    return client().post<Session>("/v1/sessions", body);
  }

  async function prompt(ctx: AgentContext, sessionId: string, blocks: ContentBlock[]): Promise<PromptResponse> {
    const real = await attach(sessionId);
    if (turns.has(sessionId)) throw new RequestError(BOBOS_ERROR, "A prompt of this session is still running. Wait for it, or cancel it.");
    const message = promptText(blocks);
    if (!message.trim()) throw RequestError.invalidParams(undefined, "The prompt has no text.");

    // Follow from the last event before the message, so that the turn's events are all seen.
    let id: string;
    let after = 0;
    try {
      if (real === undefined) {
        id = (await startSession(message)).id;
        sessions.set(sessionId, id);
        remember(sessionId, server, id);
        info(`bobos acp: started session ${id} for ${sessionId}.`);
      } else {
        id = real;
        after = (await client().get<Session>(`/v1/sessions/${enc(id)}`)).last_seq ?? 0;
        await client().post<Session>(`/v1/sessions/${enc(id)}/messages`, { message });
      }
    } catch (err) {
      if (err instanceof ApiError && err.code === "session_busy") {
        throw new RequestError(BOBOS_ERROR, `The session ${real} is busy with another turn: ${err.message}`, { bobos: { code: err.code } });
      }
      throw acpError(err, sessionId);
    }

    const turn = { real: id, cancelled: false };
    turns.set(sessionId, turn);
    const state = newTranslateState();
    let final: { state: string; reason: string | null } | undefined;
    let error: string | undefined;
    try {
      await followEvents(client(), id, {
        after,
        signal: abort.signal,
        onReconnect: (seq) => info(`bobos acp: the event stream of ${id} dropped; connecting again after event ${seq}.`),
        onEvent: async (ev) => {
          await forward(ctx, sessionId, [ev], state, false);
          const d = ev.data ?? {};
          if (ev.type === "session.error") error = String(d.message ?? "");
          if (ev.type === "session.state") final = { state: d.state, reason: d.reason ?? null };
          if (ev.type === "approval.requested") await approve(ctx, sessionId, id, ev, turn);
        },
        // Waiting for an approval is not the end of the turn.
        until: (ev) =>
          ev.type === "session.state" && (ev.data?.state === "ended" || (ev.data?.state === "idle" && ev.data?.reason !== "awaiting_approval")),
      });
    } catch (err) {
      throw acpError(err, sessionId);
    } finally {
      turns.delete(sessionId);
    }
    if (abort.signal.aborted) throw RequestError.requestCancelled();
    const result = await client()
      .request<Record<string, unknown>>("GET", `/v1/sessions/${enc(id)}/result`, { query: { patch: false }, retry: true })
      .catch((err: unknown) => ({ error: err instanceof Error ? err.message : String(err) }));
    const stop: StopReason = turn.cancelled ? "cancelled" : stopReason(id, final?.state ?? "?", final?.reason ?? null, error);
    return { stopReason: stop, _meta: { agentSessionId: id, bobos: { session: id, result } } };
  }

  /** Ask the client about an approval, and send its answer to Bob OS. A cancelled answer is a deny. */
  async function approve(ctx: AgentContext, sessionId: string, real: string, ev: SessionEvent, turn: { cancelled: boolean }) {
    const d = ev.data ?? {};
    const { sessionUpdate: _, ...call } = toolCall(String(d.tool_call_id ?? d.approval_id), String(d.tool ?? "tool"), d.input, "pending");
    let decision: "allow" | "deny" = "deny";
    try {
      const answer = await ctx.request(methods.client.session.requestPermission, {
        sessionId,
        toolCall: call,
        options: [
          { optionId: "allow", name: "Allow", kind: "allow_once" },
          { optionId: "deny", name: "Deny", kind: "reject_once" },
        ],
        _meta: { bobos: { approval_id: d.approval_id } },
      });
      if (answer.outcome.outcome === "selected" && answer.outcome.optionId === "allow") decision = "allow";
    } catch (err) {
      info(`bobos acp: the permission request failed, so the approval is denied: ${err instanceof Error ? err.message : String(err)}`);
    }
    // After a cancel, the interrupt ends the turn; an answer is not needed.
    if (turn.cancelled) return;
    try {
      await client().post(`/v1/sessions/${enc(real)}/approvals/${enc(String(d.approval_id))}`, { decision });
    } catch (err) {
      info(`bobos acp: could not answer approval ${d.approval_id}: ${err instanceof Error ? err.message : String(err)}`);
    }
  }

  const app = agent({ name: "bobos" })
    .onRequest(methods.agent.initialize, () => {
      try {
        const target = targetOf(cmd);
        api = clientOf(cmd);
        server = target.name;
      } catch (err) {
        throw RequestError.authRequired(undefined, err instanceof Error ? err.message : String(err));
      }
      return {
        protocolVersion: PROTOCOL_VERSION,
        agentInfo: { name: "bobos", title: "Bob OS", version: cliVersion() },
        agentCapabilities: {
          loadSession: true,
          promptCapabilities: {},
          sessionCapabilities: { list: {}, resume: {} },
        },
        authMethods: [],
      };
    })
    // The client's cwd and MCP servers are ignored: Bob works in the session's sandbox, with
    // the MCP servers of its agent.
    .onRequest(methods.agent.session.new, async () => {
      if (opts.session) {
        await attach(opts.session);
        return { sessionId: opts.session, _meta: meta(opts.session) };
      }
      try {
        await client().get(`/v1/agents/${enc(opts.agent!)}`);
      } catch (err) {
        throw acpError(err);
      }
      const id = PENDING + randomBytes(12).toString("hex");
      sessions.set(id, undefined);
      return { sessionId: id };
    })
    .onRequest(methods.agent.session.load, async ({ params, client: ctx }) => {
      const real = await attach(params.sessionId);
      if (real !== undefined) {
        let events: SessionEvent[];
        try {
          events = (await fetchEvents(client(), real, 0)).events;
        } catch (err) {
          throw acpError(err, params.sessionId);
        }
        await forward(ctx, params.sessionId, events, newTranslateState(), true);
      }
      return { _meta: meta(real) };
    })
    .onRequest(methods.agent.session.resume, async ({ params }) => ({ _meta: meta(await attach(params.sessionId)) }))
    .onRequest(methods.agent.session.list, async ({ params }) => {
      let list: Session[];
      try {
        list = (await client().get<{ sessions: Session[] }>("/v1/sessions", { mine: true })).sessions ?? [];
      } catch (err) {
        throw acpError(err);
      }
      return {
        sessions: list.map((s) => ({
          sessionId: s.id,
          // The session has no folder on this machine; its work is in the sandbox.
          cwd: params.cwd ?? process.cwd(),
          title: s.title ?? null,
          updatedAt: s.updated_at ?? null,
          _meta: { bobos: { agent: s.agent, state: s.state, reason: s.reason ?? null } },
        })),
      };
    })
    .onRequest(methods.agent.session.prompt, ({ params, client: ctx }) => prompt(ctx, params.sessionId, params.prompt))
    .onNotification(methods.agent.session.cancel, async ({ params }) => {
      const turn = turns.get(params.sessionId);
      if (!turn) return;
      turn.cancelled = true;
      try {
        await client().post(`/v1/sessions/${enc(turn.real)}/interrupt`);
      } catch (err) {
        info(`bobos acp: could not interrupt ${turn.real}: ${err instanceof Error ? err.message : String(err)}`);
      }
    });

  const connection = app.connect(
    ndJsonStream(Writable.toWeb(process.stdout) as WritableStream<Uint8Array>, Readable.toWeb(process.stdin) as ReadableStream<Uint8Array>),
  );
  await connection.closed;
  // The client went away. Stop following; the session goes on without it.
  abort.abort();
}

export function registerAcp(program: Command): void {
  program
    .command("acp")
    .description("Act as an ACP agent on stdin and stdout, so that an ACP client such as acpx can start or join a session")
    .option("--session <id>", "join this session")
    .option("--agent <agent>", "start a new session with this agent; the client's first prompt is its first message")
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
    .action(
      act(async (opts: AcpOptions, cmd: Command) => {
        if (!opts.session === !opts.agent) throw new Error("Give --session <id> to join a session, or --agent <agent> to start one.");
        if (opts.session && (opts.repo || opts.push || opts.readOnly || opts.env || opts.title || opts.agentVersion || opts.memory)) {
          throw new Error("The options of a new session need --agent, not --session.");
        }
        if (opts.ref && !opts.repo) throw new Error("--ref needs --repo.");
        if (opts.push !== undefined && !PUSH_RULES.includes(opts.push)) {
          throw new Error(`Invalid --push ${opts.push}: use ${PUSH_RULES.join(", ")}.`);
        }
        if (opts.readOnly && opts.push !== undefined && opts.push !== "off") {
          throw new Error(`--read-only means --push off; it cannot be used with --push ${opts.push}.`);
        }
        if ((opts.readOnly || opts.push) && !opts.repo) throw new Error(`${opts.readOnly ? "--read-only" : "--push"} needs --repo.`);
        await serve(cmd, opts);
        // Requests to the server may still be open; nothing waits for them.
        process.exit(process.exitCode ?? 0);
      }),
    );
}
