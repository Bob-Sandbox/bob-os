import { ScrollTable } from "../components/ScrollTable";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { Badge, Button, Empty, ErrorBox, Loading, PageHeader, RawJson, Token } from "../components/ui";
import { ago } from "../lib/format";
import { useApi, useAsync } from "../lib/hooks";

export function Agents() {
  const api = useApi();
  const navigate = useNavigate();
  const agents = useAsync(() => api.agents(), []);
  const [showArchived, setShowArchived] = useState(false);
  const all = agents.data ?? [];
  const rows = all.filter((a) => showArchived || !a.archived);
  const archived = all.filter((a) => a.archived).length;

  return (
    <div className="page page-fill">
      <PageHeader
        title="Agents"
        subtitle="Create and manage Bob agents"
        actions={<><Button onClick={() => navigate("/apply")}>Apply from files</Button><Button variant="primary" onClick={() => navigate("/agents/new")}>Create agent</Button></>}
      />
      {archived > 0 && (
        <div className="toolbar">
          <label className="check"><input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} /> Show archived agents ({archived})</label>
        </div>
      )}
      <ErrorBox error={agents.error} title="Cannot load the agents" onRetry={agents.reload} />
      {agents.loading ? <Loading label="Loading agents" /> : rows.length ? (
        <ScrollTable
          label="Agents"
          id="agents"
          pageKey={showArchived}
          items={rows}
          head={<tr><th>Agent</th><th>Description</th><th className="num">Version</th><th>Updated</th></tr>}
          row={(a) => (
                <tr key={a.id}>
                  <td className="cell-token"><Link className="row-title mono" to={`/agents/${encodeURIComponent(a.id)}`}><Token text={a.id} /></Link> {a.archived && <Badge>archived</Badge>}</td>
                  <td className="muted cell-text">{a.description}</td>
                  <td className="num mono">v{a.version}</td>
                  <td className="nowrap" title={a.updated_at ?? ""}>{ago(a.updated_at)}</td>
                </tr>
          )}
        />
      ) : !agents.error && (
        <Empty title="No agents yet">
          Create one with <strong>Create agent</strong>: fill in a form, or start from a template or a file. Or run <code>bobos apply examples/hello</code>.
        </Empty>
      )}
      {agents.data && <RawJson value={{ agents: showArchived ? all : rows }} label={`bobos agents list${showArchived ? " --all" : ""}`} />}
    </div>
  );
}
