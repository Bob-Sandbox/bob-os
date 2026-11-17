import { createInterface, type Interface } from "node:readline";
import chalk from "chalk";
import type { Command } from "commander";
import { ApiError, enc, type ApiClient } from "../lib/api.js";
import { fetchEvents, followEvents, type Session, type SessionEvent } from "../lib/events.js";
import { printError } from "../lib/output.js";
import { groupSubagents, keepEvent, Renderer, shortCallId, toolSummary, type SubagentFilter } from "../lib/render.js";
import { showResult } from "./sessions.js";
import { targetFlag } from "../lib/context.js";

interface Approval {
  id: string;
  tool: string;
  input: unknown;
  subagent?: { name?: string | null; call_id?: string | null } | null;
}

const HELP = "Commands: /interrupt stops the turn, /result shows the result, /detach leaves (the session continues).";

/**
 * Attach the terminal to a session. Replays the log, then follows the live
 * stream. In a terminal it shows a prompt when the session is idle and asks
 * about approvals. Without a terminal, lines on stdin are sent as messages,
 * one per idle turn, and it returns when the session is idle and stdin is done.
 */
export async function connect(client: ApiClient, cmd: Command, id: string, filter: SubagentFilter = {}): Promise<void> {
  const interactive = Boolean(process.stdin.isTTY && process.stdout.isTTY);
  const out = process.stdout;
  const renderer = new Renderer(out);
  const back = `bobos${targetFlag(cmd)} sessions connect ${id}`;

  let session = await client.get<Session>(`/v1/sessions/${enc(id)}`);
  let state = session.state;
  let reason = session.reason ?? null;
  const pending = new Map<string, Approval>();
  for (const a of session.pending_approvals ?? []) pending.set(a.id, a);

  out.write(
    chalk.dim(`Connected to ${session.id}: agent ${session.agent}, ${state}${reason ? ` (${reason})` : ""}.`) + "\n",
  );
  if (interactive) out.write(chalk.dim(`${HELP} Ctrl-C detaches.`) + "\n");

  // 1. Replay the stored log.
  const replay = await fetchEvents(client, id, 0);
  let lastSeq = 0;
  for (const ev of groupSubagents(replay.events.filter((e) => keepEvent(e, filter)))) renderer.event(ev);
  for (const ev of replay.events) {
    if (typeof ev.seq === "number") lastSeq = Math.max(lastSeq, ev.seq);
  }
  // The session object is newer than the replay for state and approvals.
  session = await client.get<Session>(`/v1/sessions/${enc(id)}`);
  state = session.state;
  reason = session.reason ?? null;
  pending.clear();
  for (const a of session.pending_approvals ?? []) pending.set(a.id, a);

  if (state === "ended") {
    out.write(chalk.dim(`The session has ended${reason ? ` (${reason})` : ""}.`) + "\n");
    return;
  }

  const controller = new AbortController();
  const rl: Interface = createInterface({
    input: process.stdin,
    output: out,
    terminal: interactive,
  });
  rl.setPrompt(chalk.cyan.bold("you> "));

  let promptShown = false;
  let asking: string | undefined;
  let sending = false;
  let stdinDone = false;
  let finished = false;
  const queue: string[] = [];
  let finish!: (detached: boolean) => void;
  const done = new Promise<boolean>((res) => {
    finish = (detached) => {
      if (finished) return;
      finished = true;
      controller.abort();
      rl.close();
      res(detached);
    };
  });

  const clearPrompt = () => {
    if (interactive && promptShown) {
      out.write("\r\x1b[K");
      promptShown = false;
    }
  };

  const note = (text: string) => {
    clearPrompt();
    renderer.line(chalk.dim(text));
  };

  const fail = (err: unknown) => {
    clearPrompt();
    renderer.endLine();
    printError(err instanceof Error ? err.message : String(err));
  };

  let echoed: string | undefined;
  const send = async (text: string) => {
    sending = true;
    // In a terminal the user already sees the line they typed.
    if (interactive) echoed = text;
    try {
      const s = await client.post<Session>(`/v1/sessions/${enc(id)}/messages`, { message: text });
      state = s.state;
      reason = s.reason ?? null;
    } catch (err) {
      if (err instanceof ApiError && err.code === "session_busy") {
        note("Bob is still working on a turn. Wait for it, or /interrupt.");
      } else fail(err);
    } finally {
      sending = false;
      tick();
    }
  };

  const decide = async (a: Approval, decision: "allow" | "deny") => {
    try {
      const s = await client.post<Session>(`/v1/sessions/${enc(id)}/approvals/${enc(a.id)}`, { decision });
      pending.delete(a.id);
      state = s.state;
      reason = s.reason ?? null;
    } catch (err) {
      fail(err);
    }
  };

  /** Decide what the user sees next: an approval question, a prompt, or nothing. */
  function tick(): void {
    if (finished || sending || asking) return;
    if (state === "ended") return finish(false);

    if (pending.size > 0) {
      const a = pending.values().next().value as Approval;
      if (!interactive) {
        if (stdinDone && state === "idle") {
          note(`Approval ${a.id} waits for an answer: bobos sessions approve|deny ${id} ${a.id}`);
          finish(false);
        }
        return;
      }
      // Ask once the session is idle, so that the state line does not cut the question.
      if (state !== "idle") return;
      clearPrompt();
      renderer.endLine();
      asking = a.id;
      rl.question(
        chalk.yellow.bold(`Allow ${a.tool} `) + toolSummary(a.tool, a.input) +
          (a.subagent ? chalk.magenta(` for subagent ${a.subagent.name ?? "?"}`) +
            (a.subagent.call_id ? chalk.dim(` (call ${shortCallId(a.subagent.call_id)})`) : "") : "") +
          chalk.dim(` (${a.id})`) + chalk.yellow.bold(" ? [y/n] "),
        (answer) => {
          const t = answer.trim().toLowerCase();
          if (t !== "y" && t !== "yes" && t !== "n" && t !== "no") {
            asking = undefined;
            note("Answer y or n.");
            return tick();
          }
          void decide(a, t.startsWith("y") ? "allow" : "deny").finally(() => {
            asking = undefined;
            tick();
          });
        },
      );
      return;
    }

    if (state !== "idle") return;
    if (interactive) {
      if (!promptShown) {
        renderer.endLine();
        rl.prompt(true);
        promptShown = true;
      }
      return;
    }
    const next = queue.shift();
    if (next !== undefined) {
      void send(next);
    } else if (stdinDone) {
      finish(false);
    }
  }

  rl.on("line", (raw) => {
    promptShown = false;
    const line = raw.trim();
    if (!interactive) {
      if (line) queue.push(line);
      return tick();
    }
    if (line === "") return tick();
    if (line === "/detach" || line === "/quit" || line === "/exit") return finish(true);
    if (line === "/help") {
      note(HELP);
      return tick();
    }
    if (line === "/interrupt") {
      void client
        .post<Session>(`/v1/sessions/${enc(id)}/interrupt`)
        .then((s) => {
          state = s.state;
          reason = s.reason ?? null;
        })
        .catch(fail)
        .finally(tick);
      return;
    }
    if (line === "/result") {
      void showResult(client, cmd, id, false).catch(fail).finally(tick);
      return;
    }
    if (line.startsWith("/")) {
      note(`Unknown command ${line}. ${HELP}`);
      return tick();
    }
    if (state === "running") {
      note("Bob is working on a turn. Wait for it, or /interrupt.");
      return;
    }
    void send(line);
  });
  rl.on("SIGINT", () => finish(true));
  rl.on("close", () => {
    if (finished) return;
    if (interactive) return finish(true);
    stdinDone = true;
    tick();
  });
  const onSigint = () => finish(true);
  process.once("SIGINT", onSigint);

  const onEvent = (ev: SessionEvent) => {
    clearPrompt();
    if (ev.type === "user.message" && echoed !== undefined && ev.data?.text === echoed) {
      echoed = undefined;
    } else if (keepEvent(ev, filter) || ev.type === "agent.message_delta" || ev.type === "session.state") renderer.event(ev);
    const d = ev.data ?? {};
    if (ev.type === "session.state") {
      state = d.state;
      reason = d.reason ?? null;
      if (state === "running") pending.clear();
    } else if (ev.type === "approval.requested") {
      pending.set(d.approval_id, { id: d.approval_id, tool: d.tool, input: d.input, subagent: d.subagent });
    } else if (ev.type === "user.approval") {
      pending.delete(d.approval_id);
    }
    if (ev.type !== "agent.message_delta") tick();
  };

  // 2. Follow the live stream. It reconnects from the last seq on its own.
  const following = followEvents(client, id, {
    after: lastSeq,
    signal: controller.signal,
    onEvent,
    onReconnect: (seq) => note(`(the stream dropped; connecting again after event ${seq})`),
    until: (ev) => ev.type === "session.state" && ev.data?.state === "ended",
  })
    .then(() => {
      if (!finished) {
        state = "ended";
        clearPrompt();
        renderer.line(chalk.dim("The session has ended."));
        finish(false);
      }
    })
    .catch((err) => {
      fail(err);
      process.exitCode = err instanceof ApiError ? err.exitCode : 1;
      finish(false);
    });

  tick();
  const detached = await done;
  process.removeListener("SIGINT", onSigint);
  await following;
  clearPrompt();
  renderer.endLine();
  if (detached) {
    out.write(`Detached. The session continues on the server. Come back with: ${back}\n`);
  }
}
