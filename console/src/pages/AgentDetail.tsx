import { useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { Badge, Button, Chips, Confirm, Empty, ErrorBox, Facts, Json, Loading, Notice, PageHeader, RawJson, Tabs } from "../components/ui";
import { Markdown } from "../components/views";
import type { Definition } from "../lib/api";
import { dateTime, money } from "../lib/format";
import { useApi, useAsync } from "../lib/hooks";
import { manifestFromDefinition } from "../lib/manifest";
import { NewSessionDialog, SessionTable } from "./Sessions";

type Tab = "definition" | "manifest" | "files" | "versions" | "sessions";

function DefinitionView({ d }: { d: Definition }) {
  const hooks = Object.entries(d.hooks ?? {});
  const mcp = Object.entries(d.mcp_servers ?? {});
  return (
    <div className="stack">
      <div className="card">
        <div className="card-title">Instructions</div>
        {d.instructions ? <Markdown text={d.instructions} /> : <div className="muted">No instructions; the agent starts in the mode <span className="mono">{d.mode}</span>.</div>}
      </div>
      <div className="grid-2">
        <div className="card">
          <div className="card-title">Mode and tools</div>
          <Facts rows={[
            ["Tool groups", <Chips items={d.groups} mono />],
            ["Start mode", d.mode ? <span className="mono">{d.mode}</span> : <span className="muted">the agent's own mode</span>],
            ["Skills", <Chips items={d.skills} mono />],
            ["Subagents", <Chips items={d.subagents} mono />],
            ["Extra modes", d.files && "modes.yaml" in d.files ? <span className="mono">modes.yaml</span> : <span className="muted">none</span>],
          ]} />
        </div>
        <div className="card">
          <div className="card-title">Platform settings</div>
          <Facts rows={[
            ["Approval", d.approval === "ask" ? "ask a person" : "Bob decides (auto)"],
            ["Max turns", d.max_turns ?? <span className="muted">no limit</span>],
            ["Max cost", d.max_cost != null ? money(d.max_cost) : <span className="muted">no limit</span>],
            ["Secrets", <Chips items={d.secrets} mono />],
          ]} />
        </div>
      </div>
      <div className="grid-2">
        <div className="card">
          <div className="card-title">MCP servers</div>
          {mcp.length ? mcp.map(([name, def]) => (
            <div key={name} className="sub-block"><div className="mono strong">{name}</div><Json value={def} /></div>
          )) : <div className="muted">none</div>}
        </div>
        <div className="card">
          <div className="card-title">Hooks</div>
          {hooks.length ? hooks.map(([event, list]) => (
            <div key={event} className="sub-block">
              <div className="mono strong">{event}</div>
              <ul className="plain-list mono">
                {list.map((h, i) => <li key={i}>{h.matcher ? `${h.matcher} → ` : ""}{h.command}{h.timeout ? ` (timeout ${h.timeout}s)` : ""}</li>)}
              </ul>
            </div>
          )) : <div className="muted">none</div>}
        </div>
      </div>
    </div>
  );
}

function FilesView({ files }: { files: Record<string, string> }) {
  const paths = Object.keys(files).sort();
  const [current, setCurrent] = useState(paths[0]);
  if (!paths.length) return <Empty title="No files">This agent is one file: its manifest.</Empty>;
  const path = current && current in files ? current : paths[0];
  return (
    <div className="files-view">
      <ul className="file-list mono">
        {paths.map((p) => <li key={p}><button type="button" className={p === path ? "active" : ""} onClick={() => setCurrent(p)}>{p}</button></li>)}
      </ul>
      <pre className="code-block file-text">{files[path]}</pre>
    </div>
  );
}

export function AgentDetail() {
  const { id = "" } = useParams();
  const api = useApi();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const version = params.get("version") ? Number(params.get("version")) : undefined;
  const [tab, setTab] = useState<Tab>("definition");
  const [archiving, setArchiving] = useState(false);
  const [starting, setStarting] = useState(false);
  const agent = useAsync(() => api.agent(id, version), [id, version]);
  const latest = useAsync(() => api.agent(id), [id]);
  const versions = useAsync(() => api.agentVersions(id), [id]);
  const sessions = useAsync(() => api.sessions({ agent: id, limit: 100 }), [id], { pollMs: 5000, poll: tab === "sessions" });

  if (agent.error && !agent.data) return <div className="page"><ErrorBox error={agent.error} title={`Cannot load the agent ${id}`} onRetry={agent.reload} /><Link to="/agents">Back to agents</Link></div>;
  if (!agent.data) return <div className="page"><Loading label="Loading the agent" /></div>;
  const a = agent.data;
  const isLatest = !latest.data || latest.data.version === a.version;

  return (
    <div className="page">
      <div className="crumbs"><Link to="/agents">Agents</Link> <span>/</span></div>
      <PageHeader
        title={<span className="mono">{a.id}</span>}
        subtitle={<>{a.definition.description || <span className="muted">No description</span>}</>}
        actions={
          <>
            <Button onClick={() => setStarting(true)} disabled={a.archived && isLatest}>Start session</Button>
            <Button variant="primary" onClick={() => navigate(`/agents/${encodeURIComponent(a.id)}/edit${isLatest ? "" : `?version=${a.version}`}`)}>
              {isLatest ? "Edit" : "Edit from this version"}
            </Button>
            <Button variant="danger" onClick={() => setArchiving(true)} disabled={a.archived}>Archive</Button>
          </>
        }
      />
      <div className="meta-row">
        <Badge tone="accent">v{a.version}</Badge>
        {!isLatest && <Badge tone="warning">older version; the current one is v{latest.data?.version}</Badge>}
        {a.archived && <Badge>archived</Badge>}
        <span className="muted">Updated {dateTime(a.updated_at)}</span>
      </div>
      {a.archived && <Notice tone="info">This agent is archived. New sessions cannot use it. Apply it again (Edit, then Apply) to restore it.</Notice>}
      <Tabs<Tab>
        value={tab}
        onChange={setTab}
        tabs={[
          { id: "definition", label: "Definition" },
          { id: "manifest", label: "agent.md" },
          { id: "files", label: <>Files<span className="tab-count">{Object.keys(a.definition.files ?? {}).length}</span></> },
          { id: "versions", label: <>Versions<span className="tab-count">{versions.data?.length ?? ""}</span></> },
          { id: "sessions", label: "Sessions" },
        ]}
      />
      {tab === "definition" && <><DefinitionView d={a.definition} /><RawJson value={a} label={`bobos agents get ${a.id}${isLatest ? "" : ` --version ${a.version}`}`} /></>}
      {tab === "manifest" && (
        <div className="card">
          <div className="muted small">The manifest as the console rebuilds it from the stored definition. It applies to the same definition.</div>
          <pre className="code-block file-text">{manifestFromDefinition(a.definition)}</pre>
        </div>
      )}
      {tab === "files" && <FilesView files={a.definition.files ?? {}} />}
      {tab === "versions" && (
        versions.error ? <ErrorBox error={versions.error} /> : !versions.data ? <Loading /> : (
          <>
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>Version</th><th>Created</th><th /></tr></thead>
              <tbody>
                {[...versions.data].reverse().map((v) => (
                  <tr key={v.version} className={v.version === a.version ? "row-active" : ""}>
                    <td className="mono">v{v.version}{v.version === latest.data?.version && <Badge tone="accent">current</Badge>}</td>
                    <td>{dateTime(v.created_at)}</td>
                    <td className="num">
                      {v.version === a.version ? <span className="muted">shown</span> : (
                        <Button small onClick={() => { setParams(v.version === latest.data?.version ? {} : { version: String(v.version) }); setTab("definition"); }}>View</Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <RawJson value={{ versions: versions.data }} label={`bobos agents versions ${a.id}`} />
          </>
        )
      )}
      {tab === "sessions" && (
        sessions.error ? <ErrorBox error={sessions.error} /> : !sessions.data ? <Loading /> :
          sessions.data.length ? <SessionTable sessions={sessions.data} showAgent={false} /> : <Empty title="No sessions">This agent has not run yet.</Empty>
      )}
      {archiving && (
        <Confirm title={`Archive ${a.id}`} confirmLabel="Archive" danger onClose={() => setArchiving(false)} onConfirm={async () => {
          await api.archiveAgent(a.id);
          agent.reload();
          latest.reload();
        }}>
          New sessions cannot use an archived agent. Its versions and sessions stay readable. Applying the agent again restores it.
        </Confirm>
      )}
      {starting && <NewSessionDialog defaultAgent={a.id} defaultVersion={isLatest ? undefined : a.version} onClose={() => setStarting(false)} />}
    </div>
  );
}
