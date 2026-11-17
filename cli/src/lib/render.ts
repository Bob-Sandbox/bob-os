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

/** `data.subagent` of an event that one of Bob's subagents made: `{name, call_id, at}`. */
export interface SubagentLink {
  name?: string | null;
  call_id?: string | null;
  at?: string | null;
}

export function subagentOf(ev: SessionEvent): SubagentLink | undefined {
  const s = ev.data?.subagent;
  return s && typeof s === "object" ? (s as SubagentLink) : undefined;
}

/** The subagent's work in the log: everything that carries `data.subagent`, except approvals. */
export function isSubagentWork(ev: SessionEvent): boolean {
  return subagentOf(ev) !== undefined && ev.type !== "approval.requested";
}

/**
 * A tool call id as the CLI shows it: its last 8 characters. Ids of one response can share a
 * long start (`call_<number>…`), so the end tells them apart. `--subagent` takes any part of it.
 */
export function shortCallId(id: unknown): string {
  const s = String(id ?? "?");
  return s.length > 16 ? "…" + s.slice(-8) : s;
}

function duration(ms: unknown): string {
  return typeof ms === "number" ? `${(ms / 1000).toFixed(1)}s` : "";
}

const SUB_PREFIX = "  | ";

/** One line of a subagent's work, indented under its spawn_subagent call and named. */
function subagentLine(ev: SessionEvent, link: SubagentLink, label?: string): string | undefined {
  const d = ev.data ?? {};
  const name = chalk.magenta(label ?? String(link.name ?? "subagent"));
  const pre = chalk.dim(SUB_PREFIX) + name;
  switch (ev.type) {
    case "agent.message":
      return `${pre}${chalk.magenta(">")} ${oneLine(d.text, 400)}`;
    case "agent.tool_call":
      return `${pre} ` + chalk.blue(`> ${d.tool} `) + chalk.dim(toolSummary(d.tool, d.input));
    case "agent.tool_result": {
      const out = typeof d.output === "string" ? d.output : JSON.stringify(d.output ?? "");
      const lines = out ? out.split("\n").length : 0;
      return `${pre} ` + (d.is_error
        ? chalk.red(`x ${d.tool} failed: ${oneLine(out, 140)}`)
        : chalk.dim(`ok ${d.tool} (${lines} line${lines === 1 ? "" : "s"}) ${oneLine(out, 80)}`));
    }
    case "session.error":
      return `${pre} ` + chalk.red(`! error: ${d.message ?? ""}`);
    case "subagent.completed": {
      const parts = [String(d.stop_reason ?? (d.is_error ? "failed" : "done"))];
      const u = usageLine({ cost: d.cost, num_turns: d.num_turns, num_tool_calls: d.num_tool_calls, duration_ms: d.duration_ms });
      if (u) parts.push(u);
      const verb = d.is_error ? chalk.red(" failed") : chalk.dim(" done");
      return chalk.dim(SUB_PREFIX.replace("|", "`")) + name + verb + chalk.dim(`: ${parts.join(", ")} (call ${shortCallId(link.call_id)})`);
    }
    default:
      return undefined;
  }
}

/**
 * The stored log with each subagent's work in the order Bob recorded it (`data.subagent.at`),
 * between its `spawn_subagent` call and that call's result. Bob reports some of a subagent's
 * work only when the turn ends, so the log stores it after later events of the agent.
 */
export function groupSubagents(events: SessionEvent[]): SessionEvent[] {
  const spawns = new Set(events.filter((e) => e.type === "agent.tool_call" && !subagentOf(e) && e.data?.tool === "spawn_subagent")
    .map((e) => String(e.data?.tool_call_id)));
  const rest: SessionEvent[] = [];
  const work: SessionEvent[] = [];
  // Work whose spawn call is not in this part of the log stays where it was stored.
  for (const ev of events) (isSubagentWork(ev) && spawns.has(String(subagentOf(ev)?.call_id)) ? work : rest).push(ev);
  const callAt = new Map<string, number>();
  const resultAt = new Map<string, number>();
  rest.forEach((ev, i) => {
    if (subagentOf(ev) || ev.data?.tool !== "spawn_subagent") return;
    const id = String(ev.data?.tool_call_id);
    if (ev.type === "agent.tool_call") callAt.set(id, i);
    if (ev.type === "agent.tool_result") resultAt.set(id, i);
  });
  const time = (iso: unknown) => Date.parse(String(iso ?? "")) || 0;
  const when = (e: SessionEvent) => (e.type === "subagent.completed" ? Infinity : time(subagentOf(e)?.at ?? e.created_at));
  // Each event goes after the last event of the agent that came before it, but after its
  // spawn call and before that call's result.
  const after = new Map<number, { e: SessionEvent; t: number; n: number }[]>();
  work.forEach((e, n) => {
    const call = String(subagentOf(e)?.call_id ?? "");
    const first = callAt.get(call)!;
    const last = (resultAt.get(call) ?? rest.length) - 1;
    const t = when(e);
    let anchor = first;
    while (anchor < last && time(rest[anchor + 1].created_at) <= t) anchor++;
    if (!after.has(anchor)) after.set(anchor, []);
    after.get(anchor)!.push({ e, t, n });
  });
  const out: SessionEvent[] = [];
  rest.forEach((ev, i) => {
    out.push(ev);
    const placed = after.get(i);
    if (placed) out.push(...placed.sort((a, b) => a.t - b.t || a.n - b.n).map((x) => x.e));
  });
  return out;
}

/** What `--no-subagents` and `--subagent <call_id>` keep. */
export interface SubagentFilter {
  /** false: leave out the subagents' work. */
  subagents?: boolean;
  /** Only this subagent (its spawn_subagent call id, or a part of it), with its call and result. */
  subagent?: string;
}

export function keepEvent(ev: SessionEvent, filter: SubagentFilter): boolean {
  if (filter.subagent !== undefined) {
    const part = filter.subagent;
    const call = String(subagentOf(ev)?.call_id ?? "");
    if (isSubagentWork(ev) || ev.type === "approval.requested") return call !== "" && call.includes(part);
    if ((ev.type === "agent.tool_call" || ev.type === "agent.tool_result") && ev.data?.tool === "spawn_subagent") {
      return String(ev.data?.tool_call_id ?? "").includes(part);
    }
    return false;
  }
  return filter.subagents !== false || !isSubagentWork(ev);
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
export function formatEvent(ev: SessionEvent, labels?: Map<string, string>): string | undefined {
  const d = ev.data ?? {};
  const link = subagentOf(ev);
  const label = link?.call_id ? labels?.get(link.call_id) : undefined;
  if (link && ev.type !== "approval.requested") return subagentLine(ev, link, label);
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
      return chalk.blue(`> ${d.tool} `) + chalk.dim(toolSummary(d.tool, d.input)) +
        (d.tool === "spawn_subagent"
          ? chalk.dim(` (${labels?.get(String(d.tool_call_id)) ?? d.input?.name ?? "general"}, call ${shortCallId(d.tool_call_id)})`)
          : "");
    case "agent.tool_result": {
      const out = typeof d.output === "string" ? d.output : JSON.stringify(d.output ?? "");
      const lines = out ? out.split("\n").length : 0;
      return d.is_error
        ? chalk.red(`  x ${d.tool} failed: ${oneLine(out, 140)}`)
        : chalk.dim(`  ok ${d.tool} (${lines} line${lines === 1 ? "" : "s"}) ${oneLine(out, 80)}`);
    }
    case "approval.requested":
      return chalk.yellow.bold(`? approval ${d.approval_id}: ${d.tool} `) + toolSummary(d.tool, d.input) +
        (link ? chalk.magenta(` (subagent ${label ?? link.name ?? "?"}${link.call_id ? `, call ${shortCallId(link.call_id)}` : ""})`) : "");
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
  /** The name each subagent shows: its own, numbered when another one has the same name. */
  private labels = new Map<string, string>();
  private names = new Map<string, number>();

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
    if (ev.type === "agent.message" && this.streamed && !subagentOf(ev)) {
      const text = String(ev.data?.text ?? "");
      const same = text.trim() === this.streamed.trim();
      this.endLine();
      this.streamed = "";
      if (same) return;
      // The stored message differs from what was streamed: print it in full.
    }
    if (ev.type === "agent.tool_call" && ev.data?.tool === "spawn_subagent" && !subagentOf(ev)) {
      const id = String(ev.data?.tool_call_id);
      if (!this.labels.has(id)) {
        const name = String(ev.data?.input?.name || "general");
        const n = (this.names.get(name) ?? 0) + 1;
        this.names.set(name, n);
        this.labels.set(id, n === 1 ? name : `${name} ${n}`);
      }
    }
    const line = formatEvent(ev, this.labels);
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
