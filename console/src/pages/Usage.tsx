import { Link } from "react-router";
import { useCaller } from "../components/Layout";
import { Empty, ErrorBox, Loading, PageHeader } from "../components/ui";
import { BarList, ColumnChart, ColumnLabels } from "../components/views";
import { hasMembers } from "../lib/access";
import { money } from "../lib/format";
import { useApi, useAsync } from "../lib/hooks";
import { summarize } from "../lib/usage";

const LIMIT = 500;
const DAYS = 14;

export function Usage() {
  const api = useApi();
  const sessions = useAsync(() => api.sessions({ limit: LIMIT }), [], { pollMs: 15000 });
  const members = hasMembers(useCaller());
  const report = useAsync(() => (members ? api.usage(DAYS) : Promise.resolve(undefined)), [], { pollMs: 15000 });
  const byMember = report.data?.by_member ?? [];
  if (sessions.error && !sessions.data) return <div className="page"><PageHeader title="Usage" /><ErrorBox error={sessions.error} title="Cannot load the sessions" onRetry={sessions.reload} /></div>;
  if (!sessions.data) return <div className="page"><PageHeader title="Usage" /><Loading /></div>;
  const u = summarize(sessions.data, DAYS);
  const dayLabel = (k: string) => k.slice(5).replace("-", "/");
  return (
    <div className="page">
      <PageHeader title="Usage" subtitle={`Cost and activity from the last ${LIMIT} sessions. A session counts on the day it started.`} />
      <div className="stat-cards">
        <div className="card stat-card"><span className="stat-value mono">{money(u.total.cost)}</span><span className="stat-label">total cost</span></div>
        <div className="card stat-card"><span className="stat-value mono">{u.total.sessions}</span><span className="stat-label">sessions</span></div>
        <div className="card stat-card"><span className="stat-value mono">{u.total.turns}</span><span className="stat-label">turns</span></div>
        <div className="card stat-card"><span className="stat-value mono">{money(u.total.sessions ? u.total.cost / u.total.sessions : 0)}</span><span className="stat-label">per session</span></div>
      </div>
      {!u.total.sessions ? <Empty title="No usage yet">Start a session to see its cost here.</Empty> : (
        <>
          <div className="grid-2">
            <div className="card">
              <div className="card-title">Cost per day</div>
              <ColumnChart bars={u.byDay.map((d) => ({ label: d.key, value: d.cost, title: `${d.key}: ${money(d.cost)}, ${d.sessions} sessions, ${d.turns} turns` }))} format={money} />
              <ColumnLabels labels={u.byDay.map((d, i) => (i % 2 === u.byDay.length % 2 ? "" : dayLabel(d.key)))} />
            </div>
            <div className="card">
              <div className="card-title">Sessions per day</div>
              <ColumnChart bars={u.byDay.map((d) => ({ label: d.key, value: d.sessions, title: `${d.key}: ${d.sessions} sessions` }))} format={(n) => String(n)} />
              <ColumnLabels labels={u.byDay.map((d, i) => (i % 2 === u.byDay.length % 2 ? "" : dayLabel(d.key)))} />
            </div>
          </div>
          <div className="card">
            <div className="card-title">Cost per agent</div>
            <BarList bars={u.byAgent.map((a) => ({ label: a.key, value: a.cost }))} format={money} />
          </div>
          {byMember.length > 0 && (
            <div className="card">
              <div className="card-title">Cost per member, last {DAYS} days</div>
              <BarList bars={byMember.map((m) => ({ label: m.member, value: m.cost }))} format={money} />
            </div>
          )}
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>Agent</th><th className="num">Sessions</th><th className="num">Turns</th><th className="num">Cost</th><th className="num">Per session</th></tr></thead>
              <tbody>
                {u.byAgent.map((a) => (
                  <tr key={a.key}>
                    <td><Link className="mono" to={`/agents/${encodeURIComponent(a.key)}`}>{a.key}</Link></td>
                    <td className="num">{a.sessions}</td>
                    <td className="num">{a.turns}</td>
                    <td className="num mono">{money(a.cost)}</td>
                    <td className="num mono">{money(a.cost / a.sessions)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}
