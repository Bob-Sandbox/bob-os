import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { useCaller } from "../components/Layout";
import { Button, Empty, ErrorBox, Field, Loading, Modal, Notice, PageHeader, RawJson, Select, StatePill } from "../components/ui";
import { MemoryAttach } from "../components/MemoryAttach";
import { hasMembers } from "../lib/access";
import type { ForkSession, MemoryAttachment, Session } from "../lib/api";
import { ago, money, sessionStatus, shortId } from "../lib/format";
import { DEFAULT_PUSH, hasGitToken, newSessionBody, PUSH_RULES, type PushRule } from "../lib/git";
import { useAction, useApi, useAsync } from "../lib/hooks";
import { loadExpanded, saveExpanded, toggled } from "../lib/expanded";
import { readKept, writeKept } from "../lib/kept";
import { sessionTree, visibleRows, type SessionNode, type SessionRow } from "../lib/sessionTree";
import { ScrollTable } from "../components/ScrollTable";

const STATES = [
  { id: "", label: "All states" },
  { id: "running", label: "Running" },
  { id: "idle", label: "Idle" },
  { id: "awaiting", label: "Awaiting approval" },
  { id: "ended", label: "Ended" },
];

/**
 * The sessions as a table (ScrollTable). With `expanded` and `onToggle`, forks nest under their
 * parent session (sessionTree): a parent row has a chevron that shows or hides its forks, and a
 * parent with its forks is one row for paging, so a group never splits across pages.
 */
export function SessionTable({ sessions, showAgent = true, expanded, onToggle, pageKey, fill = true, tableId }: {
  sessions: Session[]; showAgent?: boolean; expanded?: ReadonlySet<string>; onToggle?: (id: string) => void;
  pageKey?: unknown; fill?: boolean; tableId?: string;
}) {
  const showStarter = hasMembers(useCaller());
  const tree = expanded !== undefined && onToggle !== undefined;
  const groups: SessionNode[] = tree
    ? sessionTree(sessions)
    : sessions.map((s) => ({ session: s, children: [], latest: s.updated_at }));
  const line = ({ node, depth }: SessionRow) => {
    const s = node.session;
    const forks = node.children.length;
    const open = !!expanded?.has(s.id);
    return (
      <tr key={s.id} className={depth ? "row-fork" : undefined}>
        <td className="cell-text">
          <div className={tree ? "tree-cell" : undefined} style={depth ? { paddingLeft: `${(depth - 1) * 20 + 4}px` } : undefined}>
            {depth > 0 && <span className="tree-marker" aria-hidden>└</span>}
            {tree && (forks > 0 ? (
              <button type="button" className={`tree-toggle${open ? " open" : ""}`} aria-expanded={open}
                aria-label={`${open ? "Hide" : "Show"} the forks of ${s.title || s.id}`} onClick={() => onToggle!(s.id)}>
                <svg viewBox="0 0 24 24" className="nav-icon" aria-hidden><path d="M9 6l6 6-6 6" /></svg>
              </button>
            ) : <span className="tree-toggle-space" aria-hidden />)}
            <div className="tree-body">
              <Link to={`/sessions/${encodeURIComponent(s.id)}`} className="row-title">{s.title || "Untitled session"}</Link>
              <div className="row-sub mono">
                {shortId(s.id)}
                {forks > 0 && <span className="tree-count"> · {forks} {forks === 1 ? "fork" : "forks"}</span>}
              </div>
            </div>
          </div>
        </td>
        <td className="nowrap"><StatePill session={s} /></td>
        {showAgent && (
          <td className="nowrap">
            <Link to={`/agents/${encodeURIComponent(s.agent)}`}>{s.agent}</Link>
            <span className="muted"> v{s.agent_version}</span>
          </td>
        )}
        {showStarter && <td className="nowrap">{s.created_by?.name}</td>}
        <td className="num">{s.turns}</td>
        <td className="num mono">{money(s.usage?.total_cost)}</td>
        <td className="nowrap" title={s.updated_at}>{ago(s.updated_at)}</td>
      </tr>
    );
  };
  return (
    <ScrollTable
      label="Sessions"
      id={tableId}
      items={groups}
      pageKey={pageKey}
      fill={fill}
      head={
        <tr>
          <th>Session</th>
          <th>State</th>
          {showAgent && <th>Agent</th>}
          {showStarter && <th>Started by</th>}
          <th className="num">Turns</th>
          <th className="num">Cost</th>
          <th>Updated</th>
        </tr>
      }
      row={(group) => visibleRows([group], expanded ?? new Set()).map(line)}
    />
  );
}

/** The filters of the Sessions page, in its URL and kept for the project in sessionStorage. */
const FILTERS = ["agent", "state", "limit", "mine"] as const;
const filtersKey = (project: string) => `bobos.console.sessions.filters.${project}`;

export function Sessions() {
  const api = useApi();
  const [urlParams, setParams] = useSearchParams();
  const caller = useCaller();
  // A plain /sessions (the menu link) gets the filters this tab had, so the kept page of the
  // table is a page of the same list. Only when the page opens: clearing the filters later stays clear.
  const opening = useRef(true);
  const [kept] = useState(() => {
    if (FILTERS.some((k) => urlParams.has(k))) return undefined;
    const v = readKept(filtersKey(caller.project));
    if (!v || typeof v !== "object") return undefined;
    const next = new URLSearchParams(urlParams);
    for (const k of FILTERS) {
      const x = (v as Record<string, unknown>)[k];
      if (typeof x === "string" && x) next.set(k, x);
    }
    return FILTERS.some((k) => next.has(k)) ? next : undefined;
  });
  const params = opening.current && kept ? kept : urlParams;
  useEffect(() => {
    if (opening.current && kept) setParams(kept, { replace: true });
    opening.current = false;
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const agent = params.get("agent") ?? "";
  const rawState = params.get("state") ?? "";
  const state = STATES.some((s) => s.id === rawState) ? rawState : ""; // an unknown state in the URL is ignored
  const limit = Number(params.get("limit") ?? 100) || 100;
  const members = hasMembers(caller);
  const mine = members && params.get("mine") === "1";
  useEffect(() => {
    writeKept(filtersKey(caller.project), Object.fromEntries(FILTERS.map((k) => [k, params.get(k) ?? ""])));
  }, [caller.project, params]);
  const [creating, setCreating] = useState(params.get("new") === "1");
  // The sessions whose forks are shown: kept for the project in sessionStorage, so the choice
  // outlives the 3-second refresh, opening a session and coming back, and a reload of the tab.
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(() => loadExpanded(caller.project));
  const toggle = (id: string) => setExpanded((old) => {
    const next = toggled(old, id);
    saveExpanded(caller.project, next);
    return next;
  });
  // Another project of the same tab has its own choice.
  useEffect(() => setExpanded(loadExpanded(caller.project)), [caller.project]);
  // The server has no filter for "awaiting approval": ask for the most idle sessions it gives
  // (500) and apply the limit after the filter, so older waiting sessions are not cut off.
  const awaiting = state === "awaiting";
  const serverState = awaiting ? "idle" : state;
  const serverLimit = awaiting ? 500 : limit;
  const sessions = useAsync(() => api.sessions({ agent: agent || undefined, state: serverState || undefined, limit: serverLimit, mine: mine || undefined }), [agent, serverState, serverLimit, mine], { pollMs: 3000 });
  const agents = useAsync(() => api.agents(), []);
  const secrets = useAsync(() => api.usableSecrets(), []);
  const noKey = secrets.data && !secrets.data.some((s) => s.name === "BOB_API_KEY");

  const set = (k: string, v: string) => {
    const next = new URLSearchParams(params);
    if (v) next.set(k, v);
    else next.delete(k);
    next.delete("new");
    setParams(next, { replace: true });
  };

  const rows = (sessions.data ?? []).filter((s) => !awaiting || sessionStatus(s).tone === "waiting").slice(0, limit);

  return (
    <div className="page page-fill">
      <PageHeader
        title="Sessions"
        subtitle="Trace and debug Bob agents"
        actions={<Button variant="primary" onClick={() => setCreating(true)}>New session</Button>}
      />
      {noKey && (
        <Notice tone="warning">
          There is no <code>BOB_API_KEY</code> secret, so a session cannot start. <Link to="/secrets">Set it on the Secrets page</Link>.
        </Notice>
      )}
      <div className="toolbar">
        <Select value={agent} onChange={(v) => set("agent", v)} aria-label="Agent"
          options={[{ value: "", label: "All agents" }, ...(agents.data ?? []).map((a) => ({ value: a.id, label: a.id }))]} />
        <Select value={state} onChange={(v) => set("state", v)} aria-label="State"
          options={STATES.map((s) => ({ value: s.id, label: s.label }))} />
        <Select value={String(limit)} onChange={(v) => set("limit", v === "100" ? "" : v)} aria-label="Limit"
          options={[20, 50, 100, 200, 500].map((n) => ({ value: String(n), label: `Load at most ${n}` }))} />
        {members && <label className="check"><input type="checkbox" checked={mine} onChange={(e) => set("mine", e.target.checked ? "1" : "")} /><span>Mine</span></label>}
        <span className="toolbar-note muted">
          {rows.length >= limit ? `The newest ${limit} sessions; load more to see older ones. ` : ""}Refreshes every 3 seconds
        </span>
      </div>
      <ErrorBox error={sessions.error} title="Cannot load the sessions" onRetry={sessions.reload} />
      {sessions.loading ? (
        <Loading label="Loading sessions" />
      ) : rows.length ? (
        <SessionTable sessions={rows} expanded={expanded} onToggle={toggle} pageKey={`${agent}|${state}|${limit}|${mine}`} tableId="sessions" />
      ) : (
        !sessions.error && (
          <Empty title={agent || state || mine ? "No sessions match the filters" : "No sessions yet"}>
            {agent || state || mine ? "Change the filters to see more." : <>Start one with <strong>New session</strong>, or run <code>bobos sessions start</code>.</>}
          </Empty>
        )
      )}
      {sessions.data && <RawJson value={{ sessions: sessions.data }} label="bobos sessions list" />}
      {creating && <NewSessionDialog defaultAgent={agent} onClose={() => setCreating(false)} />}
    </div>
  );
}

/** Fork a session: a new session from a copy of its workspace and Bob's conversation. */
export function ForkSessionDialog({ session, onClose }: { session: Session; onClose: () => void }) {
  const api = useApi();
  const navigate = useNavigate();
  const envs = useAsync(() => api.environments(), []);
  const versions = useAsync(() => api.agentVersions(session.agent), [session.agent]);
  const [agentVersion, setAgentVersion] = useState("");
  const [environment, setEnvironment] = useState(session.environment);
  const [title, setTitle] = useState("");
  const [message, setMessage] = useState("");
  const [conversation, setConversation] = useState(true);
  const action = useAction();
  const forking = useRef(false);

  const fork = async () => {
    if (forking.current || action.busy) return;
    forking.current = true;
    const body: ForkSession = {};
    if (agentVersion) body.agent_version = agentVersion === "latest" ? "latest" : Number(agentVersion);
    if (environment !== session.environment) body.environment = environment;
    if (title.trim()) body.title = title.trim();
    if (message.trim()) body.message = message;
    if (!conversation) body.empty = true;
    const s = await action.run(() => api.forkSession(session.id, body));
    forking.current = false;
    if (s) {
      onClose();
      navigate(`/sessions/${encodeURIComponent(s.id)}`);
    }
  };

  return (
    <Modal
      title="Fork the session"
      onClose={onClose}
      wide
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={fork} disabled={action.busy}>{action.busy ? "Forking…" : "Fork"}</Button>
        </>
      }
    >
      <p className="muted">
        The new session gets a copy of this session's workspace, with every change and every uncommitted file, on a branch of its own.
        It has the same agent, repository and memory stores, and it uses your secrets. This session does not change.
      </p>
      <div className="form-grid">
        <Field label="Agent version">
          <Select value={agentVersion} onChange={setAgentVersion} aria-label="Agent version"
            options={[{ value: "", label: `Same as the session (v${session.agent_version})` }, { value: "latest", label: "Latest version" },
              ...[...(versions.data ?? [])].reverse().map((v) => ({ value: String(v.version), label: `v${v.version}` }))]} />
        </Field>
        <Field label="Environment">
          <Select value={environment} onChange={setEnvironment}
            options={(envs.data ?? [{ name: session.environment, status: "ready" }]).filter((e) => !("archived" in e && e.archived)).map((e) => (
              { value: e.name, label: `${e.name}${e.status !== "ready" ? ` (${e.status})` : ""}`, disabled: e.status !== "ready" }
            ))} />
        </Field>
      </div>
      <Field label="Title" hint="Optional.">
        <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder={`${session.title || "Untitled session"} (fork)`} />
      </Field>
      <Field label="First message" hint="Optional. Without it, the new session waits for a message.">
        <textarea rows={4} value={message} onChange={(e) => setMessage(e.target.value)} placeholder="What should Bob do next?"
          onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); fork(); } }} />
      </Field>
      <label className="check">
        <input type="checkbox" checked={conversation} onChange={(e) => setConversation(e.target.checked)} />
        <span>Copy Bob's conversation (without it, Bob starts a new conversation on the copied workspace: <code>--empty</code>)</span>
      </label>
      <ErrorBox error={action.error} title="The session was not forked" />
    </Modal>
  );
}

export function NewSessionDialog({ defaultAgent, defaultVersion, onClose }: { defaultAgent?: string; defaultVersion?: number; onClose: () => void }) {
  const api = useApi();
  const navigate = useNavigate();
  const agents = useAsync(() => api.agents(), []);
  const envs = useAsync(() => api.environments(), []);
  const secrets = useAsync(() => api.usableSecrets(), []);
  const gitToken = hasGitToken(secrets.data);
  const live = (agents.data ?? []).filter((a) => !a.archived);
  const [agent, setAgent] = useState(defaultAgent ?? "");
  const [environment, setEnvironment] = useState("default");
  const [repo, setRepo] = useState("");
  const [ref, setRef] = useState("");
  const [push, setPush] = useState<PushRule>(DEFAULT_PUSH);
  const [title, setTitle] = useState("");
  const [message, setMessage] = useState("");
  const [agentVersion, setAgentVersion] = useState(defaultVersion ? String(defaultVersion) : "");
  const [connect, setConnect] = useState(true);
  const [memoryStores, setMemoryStores] = useState<MemoryAttachment[]>([]);
  const action = useAction();
  const chosen = agent || live[0]?.id || "";
  const versions = useAsync(() => (chosen ? api.agentVersions(chosen) : Promise.resolve([])), [chosen]);

  // A ref, not action.busy: repeated key presses can arrive before React re-renders.
  const starting = useRef(false);
  const canStart = !action.busy && !!chosen && !!message.trim();

  const start = async () => {
    if (starting.current || !canStart) return;
    starting.current = true;
    const body = newSessionBody({ agent: chosen, message, environment, repo, ref, push, title, agentVersion, memoryStores });
    const s = await action.run(() => api.startSession(body));
    starting.current = false;
    if (s) {
      if (connect) navigate(`/sessions/${encodeURIComponent(s.id)}`);
      else onClose();
    }
  };

  return (
    <Modal
      title="New session"
      onClose={onClose}
      wide
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={start} disabled={!canStart}>{action.busy ? "Starting…" : "Start session"}</Button>
        </>
      }
    >
      {agents.data && !live.length && <Notice tone="warning">There is no agent yet. <Link to="/agents/new" onClick={onClose}>Create one</Link> first.</Notice>}
      <div className="form-grid">
        <Field label="Agent">
          <Select value={chosen} onChange={(v) => { setAgent(v); setAgentVersion(""); }} placeholder="No agent"
            options={live.map((a) => ({ value: a.id, label: `${a.id} (v${a.version})` }))} />
        </Field>
        <Field label="Agent version">
          <Select value={agentVersion} onChange={setAgentVersion}
            options={[{ value: "", label: "Current version" }, ...[...(versions.data ?? [])].reverse().map((v) => ({ value: String(v.version), label: `v${v.version}` }))]} />
        </Field>
        <Field label="Environment">
          <Select value={environment} onChange={setEnvironment}
            options={(envs.data ?? [{ name: "default", status: "ready" }]).filter((e) => !("archived" in e && e.archived)).map((e) => (
              { value: e.name, label: `${e.name}${e.status !== "ready" ? ` (${e.status})` : ""}`, disabled: e.status !== "ready" }
            ))} />
        </Field>
        <Field label="Repository URL" hint="Optional.">
          <input value={repo} onChange={(e) => setRepo(e.target.value)} placeholder="https://github.com/acme/shop-api" spellCheck={false} />
        </Field>
        <Field label="Branch or ref" hint="Optional.">
          <input value={ref} onChange={(e) => setRef(e.target.value)} placeholder="main" spellCheck={false} disabled={!repo.trim()} />
        </Field>
        {repo.trim() && (
          <Field label="Push" hint={PUSH_RULES.find((r) => r.id === push)?.sentence}>
            <Select<PushRule> value={push} onChange={setPush}
              options={PUSH_RULES.map((r) => ({ value: r.id, label: r.label }))} />
          </Field>
        )}
      </div>
      {repo.trim() && gitToken === false && (
        <Notice tone="warning">
          <div>No <code>GIT_TOKEN</code>: private repositories and push will not work. <Link to="/secrets" onClick={onClose}>Set it in Secrets</Link>.</div>
        </Notice>
      )}
      <MemoryAttach value={memoryStores} onChange={setMemoryStores} />
      <Field label="Title" hint="Optional.">
        <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Review pull request 42" />
      </Field>
      <Field label="First message">
        <textarea rows={5} value={message} onChange={(e) => setMessage(e.target.value)} placeholder="What should Bob do?"
          onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); start(); } }} />
      </Field>
      <label className="check"><input type="checkbox" checked={connect} onChange={(e) => setConnect(e.target.checked)} /><span>Open the session at once (<code>--connect</code>)</span></label>
      <ErrorBox error={action.error} title="The session did not start" />
    </Modal>
  );
}
