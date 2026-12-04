import { spawn, type ChildProcess } from "node:child_process";
import { join, resolve } from "node:path";
import { Readable, Writable } from "node:stream";
import {
  client,
  methods,
  ndJsonStream,
  PROTOCOL_VERSION,
  type ClientConnection,
  type RequestPermissionResponse,
  type SessionNotification,
} from "@agentclientprotocol/sdk";
import { newTranslateState, translate } from "../src/lib/acp.js";
import type { SessionEvent } from "../src/lib/events.js";
import { runCli, tempHome } from "./helpers.js";
import { startMockServer, type MockServer } from "./mock-server.js";

const CLI_DIR = resolve(import.meta.dirname, "..");
const EXAMPLES = resolve(CLI_DIR, "..", "examples");

const ev = (type: string, data: Record<string, unknown> = {}, seq: number | null = 1): SessionEvent => ({ type, data, seq });

describe("translate", () => {
  it("sends live deltas and leaves out the stored message that repeats them", () => {
    const s = newTranslateState();
    const out = [
      ...translate(ev("agent.message_delta", { text: "Hel" }, null), s, false),
      ...translate(ev("agent.message_delta", { text: "lo" }, null), s, false),
      ...translate(ev("agent.message", { text: "Hello" }), s, false),
    ];
    expect(out).toEqual([
      { update: { sessionUpdate: "agent_message_chunk", content: { type: "text", text: "Hel" } } },
      { update: { sessionUpdate: "agent_message_chunk", content: { type: "text", text: "lo" } } },
    ]);
  });

  it("sends a stored message that was not streamed, and one that differs from the deltas", () => {
    const s = newTranslateState();
    expect(translate(ev("agent.message", { text: "No deltas" }), s, false)).toEqual([
      { update: { sessionUpdate: "agent_message_chunk", content: { type: "text", text: "No deltas" } } },
    ]);
    translate(ev("agent.message_delta", { text: "Hel" }, null), s, false);
    expect(translate(ev("agent.message", { text: "Hello" }), s, false)).toHaveLength(1);
  });

  it("sends user messages only in a replay", () => {
    const m = ev("user.message", { text: "hi" });
    expect(translate(m, newTranslateState(), false)).toEqual([]);
    expect(translate(m, newTranslateState(), true)).toEqual([
      { update: { sessionUpdate: "user_message_chunk", content: { type: "text", text: "hi" } } },
    ]);
  });

  it("maps a plan", () => {
    const out = translate(ev("agent.plan", { entries: [{ content: "a", status: "in_progress" }, { content: "b", status: "odd" }] }), newTranslateState(), false);
    expect(out).toEqual([
      {
        update: {
          sessionUpdate: "plan",
          entries: [
            { content: "a", priority: "medium", status: "in_progress" },
            { content: "b", priority: "medium", status: "pending" },
          ],
        },
      },
    ]);
  });

  it("maps a tool call and its result", () => {
    const s = newTranslateState();
    expect(translate(ev("agent.tool_call", { tool_call_id: "t1", tool: "read_file", input: { path: "a.md" } }), s, false)).toEqual([
      {
        update: {
          sessionUpdate: "tool_call", toolCallId: "t1", title: "read_file a.md", kind: "read", status: "in_progress", rawInput: { path: "a.md" },
        },
      },
    ]);
    expect(translate(ev("agent.tool_result", { tool_call_id: "t1", tool: "read_file", output: "x", is_error: true }), s, false)).toEqual([
      {
        update: {
          sessionUpdate: "tool_call_update", toolCallId: "t1", status: "failed", rawOutput: "x",
          content: [{ type: "content", content: { type: "text", text: "x" } }],
        },
      },
    ]);
  });

  it("announces an approval's tool call once, and the approval as extension data", () => {
    const s = newTranslateState();
    const a = ev("approval.requested", { approval_id: "apr_1", tool_call_id: "c1", tool: "execute_command", input: { command: "ls" } });
    const out = translate(a, s, false);
    expect(out[0]).toEqual({
      update: { sessionUpdate: "tool_call", toolCallId: "c1", title: "execute_command ls", kind: "execute", status: "pending", rawInput: { command: "ls" } },
    });
    expect(out[1]).toEqual({ extension: a });
    expect(translate(ev("agent.tool_call", { tool_call_id: "c1", tool: "execute_command", input: {} }), s, false)).toEqual([
      { update: { sessionUpdate: "tool_call_update", toolCallId: "c1", status: "in_progress" } },
    ]);
  });

  it("ends a denied tool call as failed", () => {
    const s = newTranslateState();
    translate(ev("approval.requested", { approval_id: "apr_1", tool_call_id: "c1", tool: "execute_command", input: {} }), s, false);
    const denied = ev("user.approval", { approval_id: "apr_1", decision: "deny", tool_call_id: "c1" });
    expect(translate(denied, s, false)).toEqual([
      { update: { sessionUpdate: "tool_call_update", toolCallId: "c1", status: "failed" } },
      { extension: denied },
    ]);
  });

  it("carries events that ACP has no form for as extension data, and drops stream.joined", () => {
    const pushed = ev("repository.pushed", { refs: [] });
    expect(translate(pushed, newTranslateState(), false)).toEqual([{ extension: pushed }]);
    expect(translate(ev("turn.completed", {}), newTranslateState(), true)).toHaveLength(1);
    expect(translate(ev("stream.joined", { mid_message: false }, null), newTranslateState(), false)).toEqual([]);
  });
});

describe("bobos acp", () => {
  let mock: MockServer;
  let env: Record<string, string>;
  const children: ChildProcess[] = [];

  beforeAll(async () => {
    mock = await startMockServer({ stepMs: 10 });
    env = { BOBOS_HOME: tempHome(), BOBOS_API_URL: mock.url, BOBOS_API_TOKEN: mock.token };
    await runCli(["secrets", "set", "BOB_API_KEY"], { input: "k\n", env });
    await runCli(["apply", join(EXAMPLES, "hello"), "--yes"], { env });
  });
  afterAll(async () => {
    for (const c of children) c.kill();
    await mock.close();
  });

  interface Bridge {
    conn: ClientConnection;
    updates: SessionNotification[];
    extensions: { sessionId: string; _meta: { bobos: { event: SessionEvent } } }[];
    permissions: unknown[];
    answer: RequestPermissionResponse["outcome"];
    child: ChildProcess;
    stderr: () => string;
  }

  /** Start `bobos acp` and connect to it as an ACP client. */
  async function bridge(args: string[], extraEnv: Record<string, string | undefined> = {}): Promise<Bridge> {
    const child = spawn(join(CLI_DIR, "node_modules", ".bin", "tsx"), [join(CLI_DIR, "src", "index.ts"), "acp", ...args], {
      env: { ...process.env, NO_COLOR: "1", ...env, ...extraEnv },
      stdio: ["pipe", "pipe", "pipe"],
    });
    children.push(child);
    let stderr = "";
    child.stderr!.on("data", (d) => (stderr += d));
    const b = { updates: [], extensions: [], permissions: [], answer: { outcome: "selected", optionId: "allow" }, child, stderr: () => stderr } as unknown as Bridge;
    b.conn = client({ name: "test" })
      .onNotification(methods.client.session.update, ({ params }) => {
        b.updates.push(params);
      })
      .onNotification("_bobos/event", (p) => p as Bridge["extensions"][number], ({ params }) => {
        b.extensions.push(params);
      })
      .onRequest(methods.client.session.requestPermission, ({ params }) => {
        b.permissions.push(params);
        return { outcome: b.answer };
      })
      .connect(ndJsonStream(Writable.toWeb(child.stdin!) as WritableStream<Uint8Array>, Readable.toWeb(child.stdout!) as ReadableStream<Uint8Array>));
    return b;
  }

  const init = (b: Bridge) => b.conn.agent.request(methods.agent.initialize, { protocolVersion: PROTOCOL_VERSION, clientCapabilities: {} });
  const newSession = (b: Bridge) => b.conn.agent.request(methods.agent.session.new, { cwd: "/tmp", mcpServers: [] });
  const prompt = (b: Bridge, sessionId: string, text: string) =>
    b.conn.agent.request(methods.agent.session.prompt, { sessionId, prompt: [{ type: "text", text }] });
  const texts = (b: Bridge, kind: string) =>
    b.updates.flatMap((u) => (u.update.sessionUpdate === kind && "content" in u.update && !Array.isArray(u.update.content) ? [(u.update.content as { text: string }).text] : [])).join("");

  it("declares its capabilities", async () => {
    const b = await bridge(["--agent", "hello"]);
    const r = await init(b);
    expect(r.agentInfo).toMatchObject({ name: "bobos" });
    expect(r.agentCapabilities).toMatchObject({ loadSession: true, sessionCapabilities: { list: {}, resume: {} } });
    expect(r.authMethods).toEqual([]);
    b.conn.close();
  });

  it("fails initialize with a clear error when no server is set", async () => {
    const b = await bridge(["--agent", "hello"], { BOBOS_API_URL: undefined, BOBOS_HOME: tempHome() });
    await expect(init(b)).rejects.toMatchObject({ code: -32000, message: expect.stringContaining("No Bob OS server is selected") });
    b.conn.close();
  });

  it("starts the session on the first prompt and follows the turn to end_turn", async () => {
    const b = await bridge(["--agent", "hello", "--title", "acp test"]);
    await init(b);
    const { sessionId } = await newSession(b);
    expect(sessionId).toMatch(/^pending_/);
    expect(mock.sessions.size).toBe(0);

    const r = await prompt(b, sessionId, "say hello");
    expect(r.stopReason).toBe("end_turn");
    const real = (r._meta as any).bobos.session as string;
    expect(mock.sessions.get(real)?.obj).toMatchObject({ agent: "hello", title: "acp test" });
    expect((r._meta as any).agentSessionId).toBe(real);
    expect((r._meta as any).bobos.result).toMatchObject({ answer: "Done: say hello", workspace: { branch: expect.any(String) } });
    expect((r._meta as any).bobos.result.workspace.patch).toBeUndefined();

    expect(b.updates.every((u) => u.sessionId === sessionId)).toBe(true);
    expect(texts(b, "agent_message_chunk")).toBe("Done: say hello");
    expect(texts(b, "user_message_chunk")).toBe("");
    const kinds = b.updates.map((u) => u.update.sessionUpdate);
    expect(kinds).toContain("tool_call");
    expect(kinds).toContain("tool_call_update");
    expect(b.extensions.map((e) => e._meta.bobos.event.type)).toContain("turn.completed");

    // A second prompt goes to the same session.
    b.updates.length = 0;
    expect((await prompt(b, sessionId, "again")).stopReason).toBe("end_turn");
    expect(texts(b, "agent_message_chunk")).toBe("Done: again");
    expect(mock.sessions.size).toBe(1);
    b.conn.close();

    // A later run finds the session by the same pending id.
    const c = await bridge(["--agent", "hello"]);
    await init(c);
    const resumed = await c.conn.agent.request(methods.agent.session.resume, { sessionId, cwd: "/tmp" });
    expect((resumed._meta as any).agentSessionId).toBe(real);
    expect((await prompt(c, sessionId, "third")).stopReason).toBe("end_turn");
    expect(mock.sessions.size).toBe(1);
    c.conn.close();
  });

  it("asks the client about an approval and sends its answer", async () => {
    for (const [answer, text] of [
      [{ outcome: "selected", optionId: "allow" }, "Tests pass."],
      [{ outcome: "cancelled" }, "I did not run the tests."],
    ] as const) {
      const b = await bridge(["--agent", "hello"]);
      b.answer = answer;
      await init(b);
      const { sessionId } = await newSession(b);
      const r = await prompt(b, sessionId, "needs approval");
      expect(r.stopReason).toBe("end_turn");
      expect(b.permissions).toHaveLength(1);
      expect(b.permissions[0]).toMatchObject({
        sessionId,
        toolCall: { status: "pending", kind: "execute", rawInput: { command: "npm test" } },
        options: [{ kind: "allow_once" }, { kind: "reject_once" }],
      });
      expect(texts(b, "agent_message_chunk")).toBe(text);
      const real = (r._meta as any).bobos.session;
      const decision = mock.sessions.get(real)!.events.find((e) => e.type === "user.approval")!.data.decision;
      expect(decision).toBe(answer.outcome === "selected" ? "allow" : "deny");
      b.conn.close();
    }
  });

  it("interrupts the turn on cancel and answers cancelled", async () => {
    const b = await bridge(["--agent", "hello"]);
    await init(b);
    const { sessionId } = await newSession(b);
    const pending = prompt(b, sessionId, "slow");
    while (!b.updates.some((u) => u.update.sessionUpdate === "tool_call")) await new Promise((r) => setTimeout(r, 20));
    await b.conn.agent.notify(methods.agent.session.cancel, { sessionId });
    const r = await pending;
    expect(r.stopReason).toBe("cancelled");
    expect(mock.sessions.get((r._meta as any).bobos.session)!.obj).toMatchObject({ state: "idle", reason: "interrupted" });
    b.conn.close();
  });

  it("joins a session with --session, refuses a busy one, and leaves it running when the client goes", async () => {
    const started = JSON.parse((await runCli(["sessions", "start", "hello", "-m", "slow"], { env })).stdout);
    const b = await bridge(["--session", started.id]);
    await init(b);
    const { sessionId } = await newSession(b);
    expect(sessionId).toBe(started.id);
    await expect(prompt(b, sessionId, "hi")).rejects.toMatchObject({ code: -32010, message: expect.stringContaining("busy") });
    b.child.stdin!.end();
    await new Promise((r) => b.child.once("exit", r));
    expect(mock.sessions.get(started.id)!.obj.state).toBe("running");
    expect(b.child.exitCode).toBe(0);
  });

  it("answers a failed turn with an error that has the session's message", async () => {
    const b = await bridge(["--agent", "hello"]);
    await init(b);
    const { sessionId } = await newSession(b);
    await expect(prompt(b, sessionId, "crash")).rejects.toMatchObject({
      code: -32010,
      message: "Bob stopped with an error.",
      data: { bobos: { session: expect.stringMatching(/^sesn_/), state: "idle", reason: "error" } },
    });
    b.conn.close();
  });

  it("refuses an unknown session", async () => {
    const b = await bridge(["--session", "sesn_nope"]);
    await init(b);
    await expect(newSession(b)).rejects.toMatchObject({ code: -32002 });
    b.conn.close();
  });

  it("replays the log on load, and lists the caller's sessions", async () => {
    const started = JSON.parse((await runCli(["sessions", "start", "hello", "-m", "replay me"], { env })).stdout);
    while (mock.sessions.get(started.id)!.obj.state === "running") await new Promise((r) => setTimeout(r, 20));
    const b = await bridge(["--agent", "hello"]);
    await init(b);
    const r = await b.conn.agent.request(methods.agent.session.load, { sessionId: started.id, cwd: "/tmp", mcpServers: [] });
    expect((r as { _meta: any })._meta.agentSessionId).toBe(started.id);
    expect(texts(b, "user_message_chunk")).toBe("replay me");
    expect(texts(b, "agent_message_chunk")).toBe("Done: replay me");
    expect(b.updates.map((u) => u.update.sessionUpdate)).toEqual(
      expect.arrayContaining(["user_message_chunk", "tool_call", "tool_call_update", "agent_message_chunk"]),
    );

    const list = await b.conn.agent.request(methods.agent.session.list, { cwd: "/w" });
    expect(list.sessions.find((s) => s.sessionId === started.id)).toMatchObject({ cwd: "/w", _meta: { bobos: { agent: "hello" } } });
    b.conn.close();
  });

  it("needs --session or --agent", async () => {
    const r = await runCli(["acp"], { env });
    expect(r.code).toBe(1);
    expect(r.stdout).toBe("");
    expect(r.stderr).toContain("--session <id>");
  });
});
