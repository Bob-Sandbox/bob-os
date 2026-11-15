import { useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { Button, Empty, ErrorBox, Field, Loading, Modal, Notice, PageHeader, RawJson, StatePill } from "../components/ui";
import type { Session } from "../lib/api";
import { ago, money, sessionStatus, shortId } from "../lib/format";
import { DEFAULT_PUSH, hasGitToken, newSessionBody, PUSH_RULES, type PushRule } from "../lib/git";
import { useAction, useApi, useAsync } from "../lib/hooks";

const STATES = [
  { id: "", label: "All states" },
  { id: "running", label: "Running" },
  { id: "idle", label: "Idle" },
  { id: "awaiting", label: "Awaiting approval" },
  { id: "ended", label: "Ended" },
];

export function SessionTable({ sessions, showAgent = true }: { sessions: Session[]; showAgent?: boolean }) {
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            <th>Session</th>
            <th>State</th>
            {showAgent && <th>Agent</th>}
            <th className="num">Turns</th>
            <th className="num">Cost</th>
            <th>Updated</th>
          </tr>
        </thead>
        <tbody>
          {sessions.map((s) => (
            <tr key={s.id}>
              <td className="cell-text">
                <Link to={`/sessions/${encodeURIComponent(s.id)}`} className="row-title">{s.title || "Untitled session"}</Link>
                <div className="row-sub mono">{shortId(s.id)}</div>
              </td>
              <td className="nowrap"><StatePill session={s} /></td>
              {showAgent && (
                <td className="nowrap">
                  <Link to={`/agents/${encodeURIComponent(s.agent)}`}>{s.agent}</Link>
                  <span className="muted"> v{s.agent_version}</span>
                </td>
              )}
              <td className="num">{s.turns}</td>
              <td className="num mono">{money(s.usage?.total_cost)}</td>
              <td className="nowrap" title={s.updated_at}>{ago(s.updated_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Sessions() {
  const api = useApi();
  const [params, setParams] = useSearchParams();
  const agent = params.get("agent") ?? "";
  const rawState = params.get("state") ?? "";
  const state = STATES.some((s) => s.id === rawState) ? rawState : ""; // an unknown state in the URL is ignored
  const limit = Number(params.get("limit") ?? 100) || 100;
  const [creating, setCreating] = useState(params.get("new") === "1");
  // The server has no filter for "awaiting approval": ask for the most idle sessions it gives
  // (500) and apply the limit after the filter, so older waiting sessions are not cut off.
  const awaiting = state === "awaiting";
  const serverState = awaiting ? "idle" : state;
  const serverLimit = awaiting ? 500 : limit;
  const sessions = useAsync(() => api.sessions({ agent: agent || undefined, state: serverState || undefined, limit: serverLimit }), [agent, serverState, serverLimit], { pollMs: 3000 });
  const agents = useAsync(() => api.agents(), []);
  const secrets = useAsync(() => api.secrets(), []);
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
    <div className="page">
      <PageHeader
        title="Sessions"
        subtitle="Every Bob session on this stack. A session keeps running when you close the console."
        actions={<Button variant="primary" onClick={() => setCreating(true)}>New session</Button>}
      />
      {noKey && (
        <Notice tone="warning">
          There is no <code>BOB_API_KEY</code> secret, so a session cannot start. <Link to="/secrets">Set it on the Secrets page</Link>.
        </Notice>
      )}
      <div className="toolbar">
        <select value={agent} onChange={(e) => set("agent", e.target.value)} aria-label="Agent">
          <option value="">All agents</option>
          {(agents.data ?? []).map((a) => <option key={a.id} value={a.id}>{a.id}</option>)}
        </select>
        <select value={state} onChange={(e) => set("state", e.target.value)} aria-label="State">
          {STATES.map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
        </select>
        <select value={String(limit)} onChange={(e) => set("limit", e.target.value === "100" ? "" : e.target.value)} aria-label="Limit">
          {[20, 50, 100, 200, 500].map((n) => <option key={n} value={n}>At most {n}</option>)}
        </select>
        <span className="toolbar-note muted">Refreshes every 3 seconds</span>
      </div>
      <ErrorBox error={sessions.error} title="Cannot load the sessions" onRetry={sessions.reload} />
      {sessions.loading ? (
        <Loading label="Loading sessions" />
      ) : rows.length ? (
        <SessionTable sessions={rows} />
      ) : (
        !sessions.error && (
          <Empty title={agent || state ? "No sessions match the filters" : "No sessions yet"}>
            {agent || state ? "Change the filters to see more." : <>Start one with <strong>New session</strong>, or run <code>bobos sessions start</code>.</>}
          </Empty>
        )
      )}
      {sessions.data && <RawJson value={{ sessions: sessions.data }} label="bobos sessions list" />}
      {creating && <NewSessionDialog defaultAgent={agent} onClose={() => setCreating(false)} />}
    </div>
  );
}

export function NewSessionDialog({ defaultAgent, defaultVersion, onClose }: { defaultAgent?: string; defaultVersion?: number; onClose: () => void }) {
  const api = useApi();
  const navigate = useNavigate();
  const agents = useAsync(() => api.agents(), []);
  const envs = useAsync(() => api.environments(), []);
  const secrets = useAsync(() => api.secrets(), []);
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
  const action = useAction();
  const chosen = agent || live[0]?.id || "";
  const versions = useAsync(() => (chosen ? api.agentVersions(chosen) : Promise.resolve([])), [chosen]);

  // A ref, not action.busy: repeated key presses can arrive before React re-renders.
  const starting = useRef(false);
  const canStart = !action.busy && !!chosen && !!message.trim();

  const start = async () => {
    if (starting.current || !canStart) return;
    starting.current = true;
    const body = newSessionBody({ agent: chosen, message, environment, repo, ref, push, title, agentVersion });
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
          <select value={chosen} onChange={(e) => { setAgent(e.target.value); setAgentVersion(""); }}>
            {live.map((a) => <option key={a.id} value={a.id}>{a.id} (v{a.version})</option>)}
          </select>
        </Field>
        <Field label="Agent version" hint="The current version if empty.">
          <select value={agentVersion} onChange={(e) => setAgentVersion(e.target.value)}>
            <option value="">Current version</option>
            {[...(versions.data ?? [])].reverse().map((v) => <option key={v.version} value={v.version}>v{v.version}</option>)}
          </select>
        </Field>
        <Field label="Environment">
          <select value={environment} onChange={(e) => setEnvironment(e.target.value)}>
            {(envs.data ?? [{ name: "default", status: "ready" }]).filter((e) => !("archived" in e && e.archived)).map((e) => (
              <option key={e.name} value={e.name} disabled={e.status !== "ready"}>{e.name}{e.status !== "ready" ? ` (${e.status})` : ""}</option>
            ))}
          </select>
        </Field>
        <Field label="Repository URL" hint="Optional. Bob clones it and works on a branch of its own.">
          <input value={repo} onChange={(e) => setRepo(e.target.value)} placeholder="https://github.com/acme/shop-api" spellCheck={false} />
        </Field>
        <Field label="Branch or ref" hint="Optional. The default branch if empty.">
          <input value={ref} onChange={(e) => setRef(e.target.value)} placeholder="main" spellCheck={false} disabled={!repo.trim()} />
        </Field>
        {repo.trim() && (
          <Field label="Push" hint={PUSH_RULES.find((r) => r.id === push)?.sentence}>
            <select value={push} onChange={(e) => setPush(e.target.value as PushRule)}>
              {PUSH_RULES.map((r) => <option key={r.id} value={r.id} title={r.sentence}>{r.label}</option>)}
            </select>
          </Field>
        )}
      </div>
      {repo.trim() && gitToken === true && (
        <div className="muted small"><code>GIT_TOKEN</code> is in the vault. The git proxy adds it to this repository's requests, and it stays outside the sandbox.</div>
      )}
      {repo.trim() && gitToken === false && (
        <Notice tone="warning">
          <div>
            There is no <code>GIT_TOKEN</code> secret. Bob can clone a public repository, but not a private one, and no push or pull request will work. <Link to="/secrets" onClick={onClose}>Set it on the Secrets page</Link>.
            <div className="small muted"><code>GIT_USERNAME</code> is optional. The default is <code>x-access-token</code>.</div>
          </div>
        </Notice>
      )}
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
