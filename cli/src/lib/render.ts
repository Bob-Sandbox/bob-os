import chalk from "chalk";
import type { SessionEvent } from "./events.js";

const MAX_LINE = 160;

export function oneLine(value: unknown, max = MAX_LINE): string {
  let s = typeof value === "string" ? value : JSON.stringify(value ?? "");
  s = s.replace(/\s+/g, " ").trim();
  return s.length > max ? s.slice(0, max - 1) + "…" : s;
}

/** A short form of a tool's input: the most telling field, or the JSON. */
export function toolSummary(tool: string, input: unknown): string {
  if (input && typeof input === "object" && !Array.isArray(input)) {
    const o = input as Record<string, unknown>;
    for (const k of ["command", "path", "file_path", "pattern", "query", "url", "description"]) {
      if (typeof o[k] === "string") return oneLine(o[k], 120);
    }
  }
  return oneLine(input, 120);
}

export function usageLine(usage: Record<string, any> | undefined): string {
  if (!usage) return "";
  const parts: string[] = [];
  if (typeof usage.cost === "number") parts.push(`$${usage.cost.toFixed(2)}`);
  if (typeof usage.total_cost === "number") parts.push(`total $${usage.total_cost.toFixed(2)}`);
  if (typeof usage.num_turns === "number") parts.push(`${usage.num_turns} model turn${usage.num_turns === 1 ? "" : "s"}`);
  if (typeof usage.num_tool_calls === "number") parts.push(`${usage.num_tool_calls} tool call${usage.num_tool_calls === 1 ? "" : "s"}`);
  if (typeof usage.duration_ms === "number") parts.push(`${(usage.duration_ms / 1000).toFixed(1)}s`);
  return parts.join(", ");
}

interface PushedRef {
  ref?: string;
  old?: string;
  new?: string;
  created?: boolean;
}

/** `main` for refs/heads/main, `tag v1` for refs/tags/v1, else the ref as it is. */
export function refName(ref: string | undefined): string {
  const r = String(ref ?? "?");
  if (r.startsWith("refs/heads/")) return r.slice("refs/heads/".length);
  if (r.startsWith("refs/tags/")) return `tag ${r.slice("refs/tags/".length)}`;
  return r;
}

/** The GitHub compare page of a new branch, or undefined for another host or a tag. */
export function compareLink(repository: unknown, ref: string | undefined): string | undefined {
  if (typeof repository !== "string" || !ref?.startsWith("refs/heads/")) return undefined;
  const m = /^https:\/\/github\.com\/([^/]+)\/([^/]+?)(?:\.git)?\/?$/.exec(repository);
  return m ? `https://github.com/${m[1]}/${m[2]}/compare/${ref.slice("refs/heads/".length)}` : undefined;
}

function isZero(oid: string | undefined): boolean {
  return !!oid && /^0+$/.test(oid);
}

function pushedLine(r: PushedRef, repository: unknown): string {
  if (isZero(r.new)) return chalk.green(`✓ deleted ${refName(r.ref)}`);
  const sha = chalk.dim(String(r.new ?? "").slice(0, 7));
  const link = r.created ? compareLink(repository, r.ref) : undefined;
  return chalk.green(`✓ pushed ${refName(r.ref)}${r.created && r.ref?.startsWith("refs/heads/") ? " (new branch)" : ""} `) + sha +
    (link ? `\n  ${chalk.cyan(link)}` : "");
}

const PLAN_MARK: Record<string, string> = {
  completed: "[x]",
  in_progress: "[~]",
  pending: "[ ]",
};

/**
 * Format one stored event as text lines. Returns undefined for events that
 * are not shown (deltas are handled by the Renderer).
 */
export function formatEvent(ev: SessionEvent): string | undefined {
  const d = ev.data ?? {};
  switch (ev.type) {
    case "user.message":
      return `${chalk.cyan.bold("you>")} ${d.text ?? ""}`;
    case "user.interrupt":
      return chalk.yellow("· you interrupted the turn");
    case "user.approval":
      return chalk.yellow(`· you answered ${d.approval_id}: ${d.decision}`);
    case "agent.message":
      return `${chalk.green.bold("bob>")} ${d.text ?? ""}`;
    case "agent.plan": {
      const entries = (d.entries ?? []) as { content: string; status: string }[];
      return [
        chalk.magenta("plan:"),
        ...entries.map((e) => `  ${PLAN_MARK[e.status] ?? "[?]"} ${e.content}`),
      ].join("\n");
    }
    case "agent.tool_call":
      return chalk.blue(`> ${d.tool} `) + chalk.dim(toolSummary(d.tool, d.input));
    case "agent.tool_result": {
      const out = typeof d.output === "string" ? d.output : JSON.stringify(d.output ?? "");
      const lines = out ? out.split("\n").length : 0;
      return d.is_error
        ? chalk.red(`  x ${d.tool} failed: ${oneLine(out, 140)}`)
        : chalk.dim(`  ok ${d.tool} (${lines} line${lines === 1 ? "" : "s"}) ${oneLine(out, 80)}`);
    }
    case "approval.requested":
      return chalk.yellow.bold(`? approval ${d.approval_id}: ${d.tool} `) + toolSummary(d.tool, d.input);
    case "session.state":
      return chalk.dim(`· ${d.state}${d.reason ? ` (${d.reason})` : ""}`);
    case "turn.completed": {
      const files = (d.workspace?.changed_files ?? []) as unknown[];
      const u = usageLine(d.usage);
      const warnings = (Array.isArray(d.warnings) ? d.warnings : []) as unknown[];
      return [
        chalk.dim(
          `· turn done: ${d.stop_reason ?? "?"}${u ? `, ${u}` : ""}, ${files.length} file${files.length === 1 ? "" : "s"} changed`,
        ),
        ...warnings.map((w) => chalk.yellow(`· warning: ${String(w)}`)),
      ].join("\n");
    }
    case "session.error":
      return chalk.red(`! error: ${d.message ?? ""}`);
    case "repository.pushed": {
      const refs = (Array.isArray(d.refs) ? d.refs : []) as PushedRef[];
      return refs.map((r) => pushedLine(r, d.repository)).join("\n") || chalk.dim("· pushed");
    }
    case "repository.push_refused": {
      const refs = (Array.isArray(d.refs) ? d.refs : []) as PushedRef[];
      const names = refs.map((r) => refName(r.ref)).join(", ");
      return chalk.red(`x push refused${names ? `: ${names}` : ""}`) + (d.reason ? chalk.dim(` (${d.reason})`) : "");
    }
    case "repository.pull_request":
      return chalk.green(`✓ pull request #${d.number ?? "?"} ${d.title ?? ""}`) +
        chalk.dim(` ${d.head ?? "?"} -> ${d.base ?? "?"}`) + (d.url ? `\n  ${chalk.cyan(d.url)}` : "");
    case "memory.updated": {
      const parts = (["created", "updated", "deleted"] as const).flatMap((k) => {
        const paths = (Array.isArray(d[k]) ? d[k] : []) as unknown[];
        return paths.length ? [`${k} ${paths.map(String).join(", ")}`] : [];
      });
      return chalk.dim(`· memory ${d.store ?? "?"}: ${parts.join("; ") || "updated"}`);
    }
    case "memory.refused":
      return chalk.yellow(`! memory ${d.store ?? "?"}: refused ${d.path ? `${d.path} ` : ""}(${d.reason ?? "?"})`);
    case "session.forked":
      return chalk.dim(`· forked from session ${d.from_session ?? "?"} at event ${d.from_seq ?? "?"}`);
    case "session.forked_to":
      return chalk.dim(`· forked to session ${d.to_session ?? "?"}`);
    case "session.agent_version":
      return chalk.dim(`· agent version ${d.from ?? "?"} -> ${d.to ?? "?"}`);
    case "memory.conflict":
      return chalk.yellow(`! memory ${d.store ?? "?"}: conflict on ${d.path ?? "?"}; the store changed first and keeps its version`);
    case "agent.message_delta":
    case "stream.joined": // stream only: whether the stream opened in the middle of a message
      return undefined;
    default:
      return chalk.dim(`· ${ev.type} ${oneLine(d, 120)}`);
  }
}

/**
 * Writes events to a stream. Live deltas are printed as they arrive; the
 * stored `agent.message` that follows them is then not printed again.
 */
export class Renderer {
  private streamed = "";
  private midLine = false;
  /** Deltas belong to a running turn. A delta after the turn is idle is late; skip it. */
  private running = true;

  constructor(private out: NodeJS.WritableStream = process.stdout) {}

  event(ev: SessionEvent): void {
    if (ev.type === "session.state") {
      this.running = ev.data?.state === "running";
      // A new turn starts a new message.
      if (this.running) this.streamed = "";
    }
    if (ev.type === "agent.message_delta") {
      const text = String(ev.data?.text ?? "");
      if (!text || !this.running) return;
      if (!this.midLine) {
        this.out.write(`${chalk.green.bold("bob>")} `);
        this.midLine = true;
      }
      this.out.write(text);
      this.streamed += text;
      return;
    }
    if (ev.type === "agent.message" && this.streamed) {
      const text = String(ev.data?.text ?? "");
      const same = text.trim() === this.streamed.trim();
      this.endLine();
      this.streamed = "";
      if (same) return;
      // The stored message differs from what was streamed: print it in full.
    }
    const line = formatEvent(ev);
    if (line === undefined) return;
    this.line(line);
  }

  /** Print a full line. Text streamed so far stays known, so the stored message is not repeated. */
  line(text: string): void {
    this.endLine();
    this.out.write(text + "\n");
  }

  endLine(): void {
    if (this.midLine) {
      this.out.write("\n");
      this.midLine = false;
    }
  }
}
