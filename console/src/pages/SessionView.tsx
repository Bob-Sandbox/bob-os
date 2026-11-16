import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { Badge, Button, Confirm, Empty, ErrorBox, Facts, Json, Loading, RawJson, StatePill, Tabs, downloadText } from "../components/ui";
import { Logo, useCaller } from "../components/Layout";
import { DiffView, Markdown } from "../components/views";
import type { PendingApproval, Session, SessionEvent, SessionResult } from "../lib/api";
import { deleteBlock, messageBlock, pushBlock, startedBy, steerBlock } from "../lib/access";
import { dateTime, duration, money, time } from "../lib/format";
import { useAction, useApi } from "../lib/hooks";
import { safeHref } from "../lib/markdown";
import { followEvents, type StreamStatus } from "../lib/sse";
import { applyEvent, emptyTranscript, reasonText, refusalText, toolSummary, type Item, type PlanEntry, type SubagentGroup, type Transcript } from "../lib/transcript";
import { ACCESS_LABELS } from "../lib/memory";
import { ForkSessionDialog } from "./Sessions";
import { RestartDialog } from "./RestartDialog";

type Tab = "transcript" | "changes" | "log" | "raw";

/** Events that change the session object or its result. */
const REFRESH = new Set(["session.state", "turn.completed", "approval.requested", "user.approval", "session.error", "user.message", "user.interrupt"]);

function useSessionStream(id: string, onChange: (e: SessionEvent) => void) {
  const api = useApi();
  const [transcript, setTranscript] = useState<Transcript>(emptyTranscript);
  const [events, setEvents] = useState<SessionEvent[]>([]);
  const [status, setStatus] = useState<StreamStatus>("connecting");
  const [error, setError] = useState<Error>();
  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;

  useEffect(() => {
    const ctrl = new AbortController();
    setTranscript(emptyTranscript);
    setEvents([]);
    // Batch events into one render per frame: the backlog can be hundreds of events.
    let queue: SessionEvent[] = [];
    let scheduled = 0;
    const schedule = () => {
      if (!scheduled) scheduled = window.setTimeout(flush, 30);
    };
    const flush = () => {
      scheduled = 0;
      const batch = queue;
      queue = [];
      setTranscript((t) => batch.reduce(applyEvent, t));
      const stored = batch.filter((e) => e.seq != null);
      if (stored.length) setEvents((list) => [...list, ...stored]);
    };
    followEvents(api, id, {
      after: 0,
      signal: ctrl.signal,
      onEvent: (e) => {
        queue.push(e);
        schedule();
        if (REFRESH.has(e.type)) onChangeRef.current(e);
      },
      onStatus: (s, err) => {
        if (ctrl.signal.aborted) return;
        setStatus(s);
        setError(s === "failed" || s === "reconnecting" ? err : undefined);
      },
    });
    return () => {
      ctrl.abort();
      if (scheduled) clearTimeout(scheduled);
    };
  }, [api, id]);

  return { transcript, events, status, error };
}

const SIDE_KEY = "bobos.console.session-side-hidden";
const SIDE_MAX = 200;

/** The ids of the sessions whose details panel the user hid, oldest first. */
function hiddenSides(): string[] {
  try {
    const ids: unknown = JSON.parse(localStorage.getItem(SIDE_KEY) || "[]");
    return Array.isArray(ids) ? ids.filter((s): s is string => typeof s === "string") : [];
  } catch {
    return [];
  }
}

function saveHiddenSides(ids: string[]): void {
  try {
    localStorage.setItem(SIDE_KEY, JSON.stringify(ids.slice(-SIDE_MAX)));
  } catch {
    // The choice is then kept for this page only.
  }
}

export function SessionView() {
  const { id = "" } = useParams();
  const api = useApi();
  const [session, setSession] = useState<Session>();
  const [loadError, setLoadError] = useState<Error>();
  const [result, setResult] = useState<SessionResult>();
  const [tab, setTab] = useState<Tab>("transcript");
  // The details panel is shown by default. Each session remembers if its panel was hidden.
  const [sideOpen, setSideOpen] = useState(() => !hiddenSides().includes(id));
  useEffect(() => setSideOpen(!hiddenSides().includes(id)), [id]);
  const toggleSide = () => {
    const open = !sideOpen;
    setSideOpen(open);
    saveHiddenSides(open ? hiddenSides().filter((s) => s !== id) : [...hiddenSides().filter((s) => s !== id), id]);
  };

  const refresh = useCallback(() => {
    api.session(id).then((s) => { setSession(s); setLoadError(undefined); }, (e: Error) => setLoadError(e));
  }, [api, id]);
  const refreshResult = useCallback(() => {
    api.result(id).then(setResult, () => undefined);
  }, [api, id]);

  // Coalesce refreshes: many events can arrive at once.
  const pending = useRef(0);
  const onChange = useCallback((e: SessionEvent) => {
    if (pending.current) clearTimeout(pending.current);
    pending.current = window.setTimeout(() => {
      pending.current = 0;
      refresh();
      if (e.type === "turn.completed" || e.type === "session.state") refreshResult();
    }, 150);
  }, [refresh, refreshResult]);

  const { transcript, events, status, error: streamError } = useSessionStream(id, onChange);

  useEffect(() => {
    setSession(undefined);
    setResult(undefined);
    refresh();
    refreshResult();
    const t = setInterval(refresh, 10000); // a fallback while the stream reconnects
    return () => clearInterval(t);
  }, [refresh, refreshResult]);

  if (loadError && !session) {
    return <div className="page"><ErrorBox error={loadError} title="Cannot load the session" onRetry={refresh} /><Link to="/sessions">Back to sessions</Link></div>;
  }
  if (!session) return <div className="page"><Loading label="Loading the session" /></div>;

  const changed = result?.workspace?.changed_files ?? [];
  return (
    <div className="page page-session">
      <div className="session-head">
        <div className="crumbs"><Link to="/sessions">Sessions</Link> <span>/</span></div>
        <div className="session-title-row">
          <h1 className="page-title">{session.title || "Untitled session"}</h1>
          <StatePill session={session} />
          <StreamBadge status={status} ended={session.state === "ended"} />
        </div>
        <div className="row-sub mono">{session.id}</div>
      </div>
      <div className={`session-grid${sideOpen ? "" : " side-closed"}`}>
        <section className="session-main">
          <Tabs<Tab>
            value={tab}
            onChange={setTab}
            tabs={[
              { id: "transcript", label: "Transcript" },
              { id: "changes", label: <>Changes{changed.length ? <span className="tab-count">{changed.length}</span> : null}</> },
              { id: "log", label: <>Event log<span className="tab-count">{events.length}</span></> },
              { id: "raw", label: "Raw JSON" },
            ]}
          />
          {streamError && status !== "live" && <ErrorBox error={streamError} title={status === "failed" ? "The event stream stopped" : "The event stream dropped. Reconnecting…"} />}
          {tab === "transcript" && <TranscriptPane session={session} transcript={transcript} onSession={setSession} />}
          {tab === "changes" && <ChangesPane result={result} />}
          {tab === "log" && <EventLog events={events} />}
          {tab === "raw" && <RawPane session={session} id={id} />}
        </section>
        <SidePanel open={sideOpen} onToggle={toggleSide} session={session} result={result} plan={transcript.plan} onSession={setSession} onShowChanges={() => setTab("changes")} />
      </div>
    </div>
  );
}

function StreamBadge({ status, ended }: { status: StreamStatus; ended: boolean }) {
  if (ended && status === "closed") return null;
  const map: Record<StreamStatus, [string, string]> = {
    connecting: ["neutral", "Connecting"],
    live: ["live", "Live"],
    reconnecting: ["warning", "Reconnecting"],
    closed: ["neutral", "Closed"],
    failed: ["error", "Stream stopped"],
  };
  const [tone, label] = map[status];
  return <Badge tone={tone} title="The live event stream of this session">{label}</Badge>;
}

// -- transcript --------------------------------------------------------------

/** Keep a scroll box at its bottom when `content` changes, unless the user scrolled up. */
function useStickToBottom(content: unknown, enabled = true) {
  const scroller = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const onScroll = () => {
    const el = scroller.current;
    if (el) stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  };
  useLayoutEffect(() => {
    const el = scroller.current;
    if (el && enabled && stick.current) el.scrollTop = el.scrollHeight;
  }, [content, enabled]);
  return { scroller, onScroll };
}

function TranscriptPane({ session, transcript, onSession }: { session: Session; transcript: Transcript; onSession: (s: Session) => void }) {
  const { scroller, onScroll } = useStickToBottom(transcript);

  const pending = new Map(session.pending_approvals.map((a) => [a.id, a]));
  const working = session.state === "running";
  return (
    <div className="transcript-pane">
      <div className="transcript" ref={scroller} onScroll={onScroll}>
        {!transcript.items.length && !transcript.live && (session.last_seq > 0 ? <Loading label="Loading the transcript" /> : <Empty title="No events yet" />)}
        {transcript.items.map((item) => <TranscriptItem key={item.key} item={item} session={session} pending={pending} onSession={onSession} />)}
        {transcript.live && (
          <div className="msg msg-agent">
            <div className="msg-author"><Logo size={18} />Bob</div>
            <Markdown text={transcript.live} live />
            {transcript.livePartial && <div className="muted small">You opened the stream while Bob was writing this message, so some of its text is missing here. The full text appears when Bob finishes the message.</div>}
          </div>
        )}
        {working && !transcript.live && <div className="working"><span className="spinner" aria-hidden /> Bob is working…</div>}
      </div>
      <Composer session={session} onSession={onSession} />
    </div>
  );
}

function TranscriptItem({ item, session, pending, onSession }: { item: Item; session: Session; pending: Map<string, PendingApproval>; onSession: (s: Session) => void }) {
  const caller = useCaller();
  switch (item.kind) {
    case "user":
      return (
        <div className="msg msg-user">
          <div className="msg-author">{startedBy(caller, session) ? "You" : session.created_by!.name} <span className="msg-time">{time(item.at)}</span></div>
          <div className="msg-bubble">{item.text}</div>
        </div>
      );
    case "agent":
      return (
        <div className="msg msg-agent">
          <div className="msg-author"><Logo size={18} />Bob <span className="msg-time">{time(item.at)}</span></div>
          <Markdown text={item.text} />
        </div>
      );
    case "tool":
      return <ToolRow item={item} />;
    case "plan":
      return <PlanRow entries={item.entries} />;
    case "approval":
      return <ApprovalCard item={item} session={session} pending={pending.get(item.approvalId)} onSession={onSession} />;
    case "state":
      if (item.state === "running") return <div className="divider"><span>Running</span></div>;
      if (item.state === "idle" && item.reason === "awaiting_approval") return null; // the approval card shows it
      return <div className={`divider${item.reason === "error" ? " divider-error" : ""}`}><span>{item.state === "ended" ? "Ended" : "Idle"} · {reasonText(item.reason)}</span></div>;
    case "turn":
      return (
        <div className="turn-line mono">
          Turn complete · {item.stopReason}
          {typeof item.usage.cost === "number" ? ` · ${money(item.usage.cost)}` : ""}
          {item.usage.duration_ms ? ` · ${duration(item.usage.duration_ms)}` : ""}
          {item.changedFiles.length ? ` · ${item.changedFiles.length} changed file${item.changedFiles.length === 1 ? "" : "s"}` : ""}
        </div>
      );
    case "error":
      return <div className="notice notice-error"><div><strong>Error</strong><div className="notice-text">{item.message}</div></div></div>;
    case "interrupt":
      return <div className="divider"><span>You interrupted the turn</span></div>;
    case "pushed":
      return (
        <div className="notice">
          <div>
            {item.refs.map((r, i) => (
              <div key={i} className="mono">
                <strong>{r.deleted ? "Deleted" : "Pushed"}</strong> {r.name}{r.created && !r.name.startsWith("tag ") ? " (new branch)" : ""} <span className="muted">{r.sha}</span>
                {r.compare && <> · <a href={safeHref(r.compare)} target="_blank" rel="noreferrer">Compare</a></>}
              </div>
            ))}
          </div>
        </div>
      );
    case "push_refused":
      return (
        <div className="notice notice-error">
          <div><strong>Push refused</strong>{item.refs.length ? <span className="mono"> {item.refs.join(", ")}</span> : null}<div className="notice-text">{item.reason}</div></div>
        </div>
      );
    case "pull_request":
      return (
        <div className="notice">
          <div>
            <strong>Pull request {item.number != null ? `#${item.number}` : ""}</strong> {item.title} <span className="mono muted">{item.head} → {item.base}</span>
            {item.url && <div><a href={safeHref(item.url)} target="_blank" rel="noreferrer" className="mono break">{item.url}</a></div>}
          </div>
        </div>
      );
    case "memory_updated":
    case "memory_refused":
    case "memory_conflict":
      return <MemoryEventRow item={item} />;
    case "fork":
      return (
        <div className="divider">
          <span>
            {item.direction === "from" ? "Forked from " : "Forked to "}
            <Link className="mono" to={`/sessions/${encodeURIComponent(item.session)}`}>{item.session}</Link>
            {item.direction === "from" && item.seq != null ? ` at event ${item.seq}` : ""}
          </span>
        </div>
      );
    case "agent_version":
      return <div className="divider"><span>Agent version {item.from ?? "?"} → {item.to ?? "?"} from the next turn</span></div>;
  }
}

/** A link to a memory in its store's page. */
function MemoryPath({ store, path }: { store: string; path: string }) {
  return <Link className="mono break" to={`/memory/${encodeURIComponent(store)}?path=${encodeURIComponent(path)}`}>{path}</Link>;
}

/** Memory changes that Bob OS saved, refused or dropped at the end of a turn. */
export function MemoryEventRow({ item }: { item: Extract<Item, { kind: "memory_updated" | "memory_refused" | "memory_conflict" }> }) {
  const store = <Link className="mono" to={`/memory/${encodeURIComponent(item.store)}`}>{item.store}</Link>;
  if (item.kind === "memory_updated") {
    const groups: [string, string[]][] = [["Created", item.created], ["Updated", item.updated], ["Deleted", item.deleted]];
    return (
      <div className="notice memory-event">
        <div>
          <strong>Memory saved</strong> in {store}
          {groups.filter(([, paths]) => paths.length).map(([label, paths]) => (
            <div key={label} className="memory-event-line">
              <span className="muted">{label}:</span>{" "}
              {paths.map((p, i) => <span key={p}>{i > 0 && ", "}{label === "Deleted" ? <span className="mono">{p}</span> : <MemoryPath store={item.store} path={p} />}</span>)}
            </div>
          ))}
        </div>
      </div>
    );
  }
  if (item.kind === "memory_refused") {
    return (
      <div className="notice notice-warning memory-event">
        <div>
          <strong>Memory change not saved</strong> in {store}{item.path && <>: <span className="mono break">{item.path}</span></>}
          <div className="notice-text">Bob OS did not save {item.path ? "this change" : "the changes"}: {refusalText(item.reason)}.</div>
        </div>
      </div>
    );
  }
  return (
    <div className="notice notice-warning memory-event">
      <div>
        <strong>Memory conflict</strong> in {store}: <MemoryPath store={item.store} path={item.path} />
        <div className="notice-text">The memory changed in the store after this session got its copy. The store's version is kept, and Bob's change was not saved.</div>
      </div>
    </div>
  );
}

export function ToolRow({ item }: { item: Extract<Item, { kind: "tool" }> }) {
  if (item.sub) return <SubagentRow item={item} group={item.sub} />;
  return <PlainToolRow item={item} />;
}

/** A `spawn_subagent` call as a collapsible group with the subagent's own work. */
function SubagentRow({ item, group }: { item: Extract<Item, { kind: "tool" }>; group: SubagentGroup }) {
  const [open, setOpen] = useState(false);
  const failed = item.isError || group.summary?.isError;
  const ms = group.summary?.durationMs ?? (item.done && item.doneAt ? Date.parse(item.doneAt) - Date.parse(item.at) : null);
  const s = group.summary;
  const facts = s ? [
    s.numTurns != null ? `${s.numTurns} model request${s.numTurns === 1 ? "" : "s"}` : "",
    s.numToolCalls != null ? `${s.numToolCalls} tool call${s.numToolCalls === 1 ? "" : "s"}` : "",
    s.cost != null ? money(s.cost) : "",
  ].filter(Boolean).join(" · ") : "";
  return (
    <div className={`tool subagent${failed ? " tool-error" : ""}`}>
      <button type="button" className="tool-head" onClick={() => setOpen(!open)} aria-expanded={open}>
        <span className="caret">{open ? "▾" : "▸"}</span>
        <span className={`tool-state ${!item.done ? "running" : failed ? "error" : "ok"}`} aria-hidden />
        <span className="tool-name">Subagent <span className="mono">{group.name}</span></span>
        <span className="tool-summary">{toolSummary(item.input)}</span>
        <span className="tool-status">
          {!item.done ? "running" : failed ? "failed" : "done"}{item.done && ms != null && ms >= 0 ? ` · ${duration(ms)}` : ""}
        </span>
      </button>
      {open && (
        <div className="tool-body">
          {group.items.length === 0 && <div className="muted small">{item.done ? "Bob reported no work of this subagent." : "Nothing reported yet."}</div>}
          <div className="subagent-items">
            {group.items.map((sub) => <SubagentItem key={sub.key} item={sub} />)}
          </div>
          {facts && <div className="muted small">{facts}</div>}
          {item.done && <><div className="tool-label">Result</div><pre className={`code-block${item.isError ? " code-error" : ""}`}>{item.output || "(no output)"}</pre></>}
        </div>
      )}
    </div>
  );
}

function SubagentItem({ item }: { item: Item }) {
  switch (item.kind) {
    case "agent":
      return <div className="subagent-message"><Markdown text={item.text} /></div>;
    case "tool":
      return <PlainToolRow item={item} />;
    case "error":
      return <ErrorBox error={item.message} title="The subagent failed" />;
    default:
      return null;
  }
}

function PlainToolRow({ item }: { item: Extract<Item, { kind: "tool" }> }) {
  const [open, setOpen] = useState(false);
  const summary = toolSummary(item.input);
  return (
    <div className={`tool${item.isError ? " tool-error" : ""}`}>
      <button type="button" className="tool-head" onClick={() => setOpen(!open)} aria-expanded={open}>
        <span className="caret">{open ? "▾" : "▸"}</span>
        <span className={`tool-state ${!item.done ? "running" : item.isError ? "error" : "ok"}`} aria-hidden />
        <span className="tool-name mono">{item.tool}</span>
        <span className="tool-summary mono">{summary}</span>
        <span className="tool-status">{!item.done ? "running" : item.isError ? "failed" : "done"}</span>
      </button>
      {open && (
        <div className="tool-body">
          {item.input !== undefined && <><div className="tool-label">Input</div><Json value={item.input} /></>}
          {item.done && <><div className="tool-label">Output</div><pre className={`code-block${item.isError ? " code-error" : ""}`}>{item.output || "(no output)"}</pre></>}
        </div>
      )}
    </div>
  );
}

function PlanList({ entries }: { entries: PlanEntry[] }) {
  return (
    <ul className="plan">
      {entries.map((e, i) => (
        <li key={i} className={`plan-${e.status}`}>
          <span className="plan-mark" aria-hidden>{e.status === "completed" ? "✓" : e.status === "in_progress" ? "●" : "○"}</span>
          <span>{e.content}</span>
        </li>
      ))}
    </ul>
  );
}

function PlanRow({ entries }: { entries: PlanEntry[] }) {
  const [open, setOpen] = useState(false);
  const done = entries.filter((e) => e.status === "completed").length;
  return (
    <div className="tool">
      <button type="button" className="tool-head" onClick={() => setOpen(!open)} aria-expanded={open}>
        <span className="caret">{open ? "▾" : "▸"}</span>
        <span className="tool-name">Plan</span>
        <span className="tool-summary">{done} of {entries.length} done</span>
      </button>
      {open && <div className="tool-body"><PlanList entries={entries} /></div>}
    </div>
  );
}

function ApprovalCard({ item, session, pending, onSession }: { item: Extract<Item, { kind: "approval" }>; session: Session; pending?: PendingApproval; onSession: (s: Session) => void }) {
  const api = useApi();
  const block = steerBlock(useCaller(), session);
  const action = useAction();
  const open = Boolean(pending) && session.state !== "ended";
  const decide = (d: "allow" | "deny") => action.run(async () => onSession(await api.decide(session.id, item.approvalId, d)));
  return (
    <div className={`approval${open ? " approval-open" : ""}`}>
      <div className="approval-head">
        <span className="approval-title">
          {item.subagent ? <>The subagent <span className="mono">{item.subagent.name || "(unknown)"}</span> asks</> : "Bob asks"} to use <span className="mono">{item.tool}</span>
        </span>
        {item.decision ? (
          <Badge tone={item.decision === "allow" ? "success" : "error"}>{item.decision === "allow" ? "Allowed" : "Denied"}</Badge>
        ) : !open ? <Badge>Not answered</Badge> : null}
      </div>
      <Json value={item.input} />
      {open && (
        <div className="approval-actions">
          <Button variant="primary" onClick={() => decide("allow")} disabled={action.busy || !!block} title={block}>Allow</Button>
          <Button variant="danger" onClick={() => decide("deny")} disabled={action.busy || !!block} title={block}>Deny</Button>
          {block ? <span className="muted small">{block}</span> : <span className="muted mono">{item.approvalId}</span>}
        </div>
      )}
      <ErrorBox error={action.error} title="The answer was not sent" />
    </div>
  );
}

function Composer({ session, onSession }: { session: Session; onSession: (s: Session) => void }) {
  const api = useApi();
  const caller = useCaller();
  const [text, setText] = useState("");
  const send = useAction();
  const stop = useAction();
  const notMine = messageBlock(caller, session);
  const stopBlock = steerBlock(caller, session);
  const ended = session.state === "ended";
  const waiting = session.state === "idle" && session.reason === "awaiting_approval";
  const busy = session.state === "running" || waiting;
  const canSend = session.state === "idle" && !waiting && text.trim() !== "" && !send.busy;

  const submit = async () => {
    if (!canSend) return;
    const message = text.trim();
    const s = await send.run(() => api.sendMessage(session.id, message));
    if (s) {
      setText("");
      onSession(s);
    }
  };

  if (ended) return <div className="composer composer-ended muted">The session is archived. Its event log stays readable.</div>;
  const interrupt = busy && (
    <Button variant="danger" onClick={() => stop.run(async () => onSession(await api.interrupt(session.id)))} disabled={stop.busy || !!stopBlock} title={stopBlock}>
      {stop.busy ? "Stopping…" : "Interrupt"}
    </Button>
  );
  if (notMine) {
    return (
      <div className="composer">
        <ErrorBox error={stop.error} title="The turn was not interrupted" />
        <div className="composer-row composer-notice">
          <span className="muted">{notMine}</span>
          {interrupt}
        </div>
      </div>
    );
  }
  return (
    <div className="composer">
      <ErrorBox error={send.error ?? stop.error} title={send.error ? "The message was not sent" : "The turn was not interrupted"} />
      <div className="composer-row">
        <textarea
          rows={2}
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder={waiting ? "Answer the approval request first" : busy ? "Bob is working. You can write the next message now." : "Message Bob (Enter sends, Shift+Enter for a new line)"}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              submit();
            }
          }}
          aria-label="Message"
        />
        <div className="composer-buttons">
          {interrupt}
          <Button variant="primary" onClick={submit} disabled={!canSend}>{send.busy ? "Sending…" : "Send"}</Button>
        </div>
      </div>
    </div>
  );
}

// -- changes, event log, side panel ---------------------------------------------

function patchText(result: SessionResult): string {
  return result.workspace?.patch ?? "";
}

function ChangesPane({ result }: { result?: SessionResult }) {
  if (!result) return <Loading label="Loading the result" />;
  const ws = result.workspace ?? {};
  const files = ws.changed_files ?? [];
  if (!files.length && !patchText(result)) return <Empty title="No changes yet">Bob has not changed any files in this session.</Empty>;
  const download = () => downloadText(patchText(result), `${result.session.id}.patch`, "text/x-diff");
  return (
    <div className="changes">
      <div className="toolbar">
        <span>
          {files.length} changed file{files.length === 1 ? "" : "s"} on <span className="mono">{ws.branch}</span>
          {ws.pushed && <> · <Badge tone="success">pushed</Badge></>}
        </span>
        <span className="toolbar-spacer" />
        <Button small onClick={download} disabled={!patchText(result)}>Download patch</Button>
      </div>
      <DiffView patch={patchText(result)} truncated={ws.patch_truncated} />
    </div>
  );
}

function EventLog({ events }: { events: SessionEvent[] }) {
  const [open, setOpen] = useState<Set<number>>(new Set());
  const [after, setAfter] = useState("");
  const [follow, setFollow] = useState(true);
  const [frozen, setFrozen] = useState<number>();
  const [copied, setCopied] = useState(false);
  const afterSeq = Number(after) || 0;
  // Without follow, the list stops at the last event seen when follow was turned off.
  const shown = events.filter((e) => (e.seq ?? 0) > afterSeq && (follow || frozen === undefined || (e.seq ?? 0) <= frozen));
  const { scroller, onScroll } = useStickToBottom(shown.length, follow);
  const jsonl = shown.map((e) => JSON.stringify(e)).join("\n") + (shown.length ? "\n" : "");
  const toggle = (seq: number) => setOpen((s) => {
    const next = new Set(s);
    if (next.has(seq)) next.delete(seq);
    else next.add(seq);
    return next;
  });
  return (
    <div className="eventlog-wrap">
      <div className="toolbar">
        <label className="inline-field">After seq <input className="mono small-input" inputMode="numeric" value={after} onChange={(e) => setAfter(e.target.value.replace(/\D/g, ""))} placeholder="0" /></label>
        <label className="check"><input type="checkbox" checked={follow} onChange={(e) => { setFollow(e.target.checked); setFrozen(e.target.checked ? undefined : events.at(-1)?.seq ?? 0); }} /><span>Follow new events</span></label>
        <span className="toolbar-spacer" />
        <span className="muted small">{shown.length} events</span>
        <Button small disabled={!shown.length} onClick={() => navigator.clipboard?.writeText(jsonl).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); })}>{copied ? "Copied" : "Copy as JSON lines"}</Button>
        <Button small disabled={!shown.length} onClick={() => downloadText(jsonl, `${events[0]?.session_id ?? "session"}.events.jsonl`, "application/x-ndjson")}>Download</Button>
      </div>
      {!shown.length ? <Empty title="No events" /> : (
        <div className="eventlog mono" ref={scroller} onScroll={onScroll}>
          {shown.map((e) => {
            const seq = e.seq ?? 0;
            const isOpen = open.has(seq);
            return (
              <div key={seq} className="eventlog-row">
                <button type="button" className="eventlog-head" onClick={() => toggle(seq)} aria-expanded={isOpen}>
                  <span className="eventlog-seq">{seq}</span>
                  <span className="eventlog-time">{time(e.created_at)}</span>
                  <span className={`eventlog-type type-${e.type.split(".")[0]}`}>{e.type}</span>
                  {!isOpen && <span className="eventlog-data">{JSON.stringify(e.data)}</span>}
                </button>
                {isOpen && <Json value={e} />}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

function RawPane({ session, id }: { session: Session; id: string }) {
  const api = useApi();
  const [withPatch, setWithPatch] = useState(false);
  const [result, setResult] = useState<SessionResult>();
  const [error, setError] = useState<Error>();
  useEffect(() => {
    api.result(id, withPatch).then((r) => { setResult(r); setError(undefined); }, (e: Error) => setError(e));
  }, [api, id, withPatch, session.last_seq]);
  return (
    <div className="stack">
      <RawJson value={session} label={`bobos sessions get ${id}`} filename={`${id}.json`} />
      <label className="check"><input type="checkbox" checked={withPatch} onChange={(e) => setWithPatch(e.target.checked)} /><span>Include the patch (<code>--patch</code>)</span></label>
      <ErrorBox error={error} title="Cannot load the result" />
      {result && <RawJson value={result} label={`bobos sessions result ${id}${withPatch ? " --patch" : ""}`} filename={`${id}.result.json`} />}
    </div>
  );
}

function SidePanel({ open, onToggle, session, result, plan, onSession, onShowChanges }: {
  open: boolean;
  onToggle: () => void;
  session: Session; result?: SessionResult; plan: PlanEntry[] | null; onSession: (s: Session) => void; onShowChanges: () => void;
}) {
  const api = useApi();
  const caller = useCaller();
  const noPush = pushBlock(caller, session);
  const navigate = useNavigate();
  const noArchive = steerBlock(caller, session);
  const noDelete = deleteBlock(caller, session);
  const [confirm, setConfirm] = useState<"push" | "archive" | "delete" | "fork" | "restart">();
  const ws = result?.workspace ?? {};
  const files = ws.changed_files ?? [];
  const usage = session.usage ?? {};
  const free = session.state === "idle" && session.reason !== "awaiting_approval";
  const readOnly = session.repository?.push === "off";
  return (
    <aside className={`side${open ? "" : " closed"}`} aria-label="Session details">
      <button type="button" className="side-toggle" onClick={onToggle} aria-expanded={open} title={open ? "Hide the details" : "Show the details"}>
        <svg viewBox="0 0 24 24" className="nav-icon" aria-hidden><path d={open ? "M10 6l6 6-6 6" : "M14 6l-6 6 6 6"} /></svg>
        {open && <span>Details</span>}
      </button>
      {open && <>
      <div className="card">
        <div className="card-title">Session</div>
        <Facts rows={[
          ["Agent", <><Link to={`/agents/${encodeURIComponent(session.agent)}`}>{session.agent}</Link> <Link className="muted" to={`/agents/${encodeURIComponent(session.agent)}?version=${session.agent_version}`}>v{session.agent_version}</Link></>],
          ["Environment", <Link to={`/environments/${encodeURIComponent(session.environment)}`}>{session.environment}</Link>],
          ["Started by", session.created_by?.name],
          ["Forked from", session.forked_from ? <><Link className="mono" to={`/sessions/${encodeURIComponent(session.forked_from.session)}`}>{session.forked_from.session}</Link> <span className="muted">at event {session.forked_from.seq}</span></> : undefined],
          ["Repository", session.repository ? <span className="mono break">{session.repository.url}{session.repository.ref ? ` @ ${session.repository.ref}` : ""}</span> : <span className="muted">none (Bob works in an empty folder)</span>],
          ["Push", session.repository ? <span className="mono">{session.repository.push ?? "branches"}{readOnly ? " (read-only)" : ""}</span> : undefined],
          ["Branch", ws.branch ? <span className="mono">{ws.branch}</span> : undefined],
          ["State", session.reason ? reasonText(session.reason) : session.state === "running" ? "Bob is working on a turn" : undefined],
          ["Created", dateTime(session.created_at)],
          ["Updated", dateTime(session.updated_at)],
        ]} />
      </div>
      {(session.memory_stores?.length ?? 0) > 0 && (
        <div className="card">
          <div className="card-title">Memory stores</div>
          <ul className="memory-attached">
            {session.memory_stores!.map((m) => (
              <li key={m.store}>
                <Link className="mono" to={`/memory/${encodeURIComponent(m.store)}`}>{m.store}</Link>
                <span className="muted small"> {ACCESS_LABELS[m.access] ?? m.access}</span>
                {m.instructions && <div className="muted small">{m.instructions}</div>}
              </li>
            ))}
          </ul>
        </div>
      )}
      <div className="card">
        <div className="card-title">Usage</div>
        <div className="stats">
          <div className="stat"><span className="stat-value mono">{money(usage.total_cost)}</span><span className="stat-label">cost</span></div>
          <div className="stat"><span className="stat-value mono">{session.turns}</span><span className="stat-label">turns</span></div>
          <div className="stat"><span className="stat-value mono">{usage.num_tool_calls ?? 0}</span><span className="stat-label">tool calls</span></div>
        </div>
        {usage.duration_ms ? <div className="muted small">Bob worked {duration(usage.duration_ms)} in all.</div> : null}
      </div>
      {plan && plan.length > 0 && (
        <div className="card">
          <div className="card-title">Plan</div>
          <PlanList entries={plan} />
        </div>
      )}
      <div className="card">
        <div className="card-title">Result</div>
        {files.length ? (
          <>
            <ul className="files mono">
              {files.slice(0, 12).map((f) => <li key={f.path}><span className={`fstatus fstatus-${f.status[0]}`}>{f.status}</span> {f.path}</li>)}
              {files.length > 12 && <li className="muted">and {files.length - 12} more</li>}
            </ul>
            <Button small onClick={onShowChanges}>View the changes</Button>
          </>
        ) : <div className="muted small">No changed files yet.</div>}
      </div>
      <div className="card">
        <div className="card-title">Actions</div>
        <div className="side-actions">
          <Button onClick={() => setConfirm("push")} disabled={!free || !session.repository || readOnly || !!noPush} title={!session.repository ? "The session has no repository" : readOnly ? "The session is read-only (push rule off)" : noPush ?? (!free ? "Wait until the session is idle" : "")}>Push branch</Button>
          <Button onClick={() => setConfirm("fork")} disabled={!free && session.state !== "ended"} title={!free && session.state !== "ended" ? "Wait until the session is idle" : "A new session from a copy of this one"}>Fork</Button>
          <Button onClick={() => setConfirm("restart")} disabled={session.state === "ended" || !!noArchive}
            title={noArchive ?? "Stop the turn, clear a stuck run, and optionally move to another agent version"}>Restart</Button>
          <Button variant="danger" onClick={() => setConfirm("archive")} disabled={session.state === "ended" || !!noArchive} title={noArchive}>Archive</Button>
          {!noDelete && <Button variant="danger" onClick={() => setConfirm("delete")}>Delete</Button>}
        </div>
        {!session.repository && <div className="muted small">Push needs a session with a repository.</div>}
        {readOnly && <div className="muted small">This session is read-only (push rule <code>off</code>): it cannot push.</div>}
        {session.repository && !readOnly && noPush && <div className="muted small">{noPush}</div>}
      </div>
      {confirm === "push" && (
        <Confirm title="Push the branch" confirmLabel="Push" onClose={() => setConfirm(undefined)} onConfirm={async () => onSession(await api.push(session.id))}>
          Bob OS commits any pending changes and pushes <span className="mono">{ws.branch || "the session branch"}</span> to <span className="mono break">{session.repository?.url}</span>, through the session's git proxy. The proxy uses the <code>GIT_TOKEN</code> secret, which needs write access.
        </Confirm>
      )}
      {confirm === "fork" && <ForkSessionDialog session={session} onClose={() => setConfirm(undefined)} />}
      {confirm === "restart" && <RestartDialog session={session} onSession={onSession} onClose={() => setConfirm(undefined)} />}
      {confirm === "archive" && (
        <Confirm title="Archive the session" confirmLabel="Archive" danger onClose={() => setConfirm(undefined)} onConfirm={async () => onSession(await api.archiveSession(session.id))}>
          Archiving ends the session for good. A running turn is stopped, and the sandbox and its workspace are removed. The event log and the last result, with its patch, stay readable.
        </Confirm>
      )}
      {confirm === "delete" && (
        <Confirm title="Delete the session" confirmLabel="Delete" danger onClose={() => setConfirm(undefined)} onConfirm={async () => { await api.deleteSession(session.id); navigate("/sessions"); }}>
          Deleting removes the session for good, and it cannot be undone. Its events, result and workspace are removed. A session that is not ended is archived first.
        </Confirm>
      )}
      </>}
    </aside>
  );
}
