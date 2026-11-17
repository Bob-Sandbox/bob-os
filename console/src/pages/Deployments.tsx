import { ScrollTable } from "../components/ScrollTable";
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { useCaller } from "../components/Layout";
import { Badge, Button, Confirm, Empty, ErrorBox, Facts, Loading, Notice, PageHeader, RawJson, Token } from "../components/ui";
import { deploymentBlock, type Caller } from "../lib/access";
import type { Deployment } from "../lib/api";
import { utcOffset } from "../lib/deployment";
import { ACCESS_LABELS } from "../lib/memory";
import { ago, dateTime, shortDateTime } from "../lib/format";
import { useAction, useApi, useAsync } from "../lib/hooks";
import { DeploymentPanel } from "./DeploymentPanel";

/** Active, paused (by a person or after an error) or archived. */
export function DeploymentState({ d }: { d: Pick<Deployment, "state" | "paused_reason"> }) {
  const failed = d.state === "paused" && d.paused_reason?.type === "error";
  const tone = d.state === "active" ? "idle" : d.state === "archived" ? "ended" : failed ? "error" : "waiting";
  return (
    <span className={`pill pill-${tone}`} title={failed ? d.paused_reason?.error?.message : undefined}>
      <span className="dot" aria-hidden />
      {failed ? "Paused (error)" : d.state[0].toUpperCase() + d.state.slice(1)}
    </span>
  );
}

const schedule = (d: Deployment) => (d.schedule.cron
  ? <span className="mono">{d.schedule.cron} <span className="muted">({d.schedule.timezone})</span></span>
  : <span className="muted">No schedule</span>);

/** Why the caller cannot edit the deployment, or undefined when they can. */
export function editBlock(c: Caller, d: Deployment): string | undefined {
  return d.state === "archived" ? "An archived deployment cannot change." : deploymentBlock(c, d);
}

/** On: active. Off: paused. A click pauses or unpauses. */
function EnabledSwitch({ d, block, busy, onToggle }: { d: Deployment; block?: string; busy: boolean; onToggle: () => void }) {
  const on = d.state === "active";
  const failed = d.state === "paused" && d.paused_reason?.type === "error";
  const title = d.state === "archived" ? "Archived: it cannot run again."
    : block ?? (failed ? `Paused after a failed run: ${d.paused_reason?.error?.message ?? "see the deployment"}. Turn on to unpause.`
      : on ? "Active. Turn off to pause." : "Paused. Turn on to unpause.");
  return (
    <button type="button" role="switch" aria-checked={on} aria-label={`Enabled: ${d.name}`} title={title}
      className={`switch${on ? " switch-on" : ""}${failed ? " switch-error" : ""}`}
      disabled={d.state === "archived" || !!block || busy}
      onClick={(e) => { e.stopPropagation(); onToggle(); }}>
      <span className="switch-knob" aria-hidden />
    </button>
  );
}

const COLUMNS = ["Enabled", "Name", "Cron", "Agent", "Next run", "Updated at", ""];

export function Deployments() {
  const api = useApi();
  const caller = useCaller();
  const deps = useAsync(() => api.deployments(), [], { pollMs: 10000 });
  const all = () => deps.data ?? [];
  const [showArchived, setShowArchived] = useState(false);
  // The open panel: a new deployment, or the name of the deployment being edited.
  const [panel, setPanel] = useState<{ edit?: string }>();
  const creating = !!panel && !panel.edit;
  const editing = panel?.edit ? all().find((d) => d.name === panel.edit) : undefined;
  // The deployment just created: its row is highlighted for a moment.
  const [fresh, setFresh] = useState<string>();
  const toggle = useAction();
  // The deployments whose switch has a request running, so that each switch waits for its own.
  const [toggling, setToggling] = useState<ReadonlySet<string>>(new Set());
  useEffect(() => {
    if (!fresh) return;
    const t = setTimeout(() => setFresh(undefined), 4000);
    return () => clearTimeout(t);
  }, [fresh]);
  const rows = all().filter((d) => showArchived || d.state !== "archived");
  const archived = all().filter((d) => d.state === "archived").length;
  const flip = (d: Deployment) => {
    setToggling((t) => new Set(t).add(d.name));
    toggle.run(async () => {
      await api.setDeployment(d.name, d.state === "active" ? "pause" : "unpause");
      deps.reload();
    }).finally(() => setToggling((t) => {
      const next = new Set(t);
      next.delete(d.name);
      return next;
    }));
  };
  return (
    <div className="page page-fill">
      <PageHeader
        title="Deployments"
        subtitle="Run Bob agents on a schedule"
      />
      <ErrorBox error={toggle.error} title="The deployment did not change" />
      <ErrorBox error={deps.error} title="Cannot load the deployments" onRetry={deps.reload} />
      <div className={`split${panel ? " split-open" : ""}`}>
        <div className="split-main">
          {deps.loading ? (
            <div className="table-card"><div className="table-bar-body"><Loading label="Loading deployments" /></div></div>
          ) : (
            <ScrollTable
              label="Deployments"
              id="deployments"
              items={deps.error && !rows.length ? [] : rows}
              className="table-compact"
              pageKey={showArchived}
              bar={<>
                {/* Any member of the project can apply a deployment, as the API allows. */}
                <Button variant="primary" small onClick={() => setPanel({})} disabled={!!panel}>Create deployment</Button>
                {archived > 0 && (
                  <label className="check small"><input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} /> Show archived ({archived})</label>
                )}
              </>}
              head={<tr>{COLUMNS.map((c) => <th key={c}>{c}</th>)}</tr>}
              before={creating ? (
                <tr className="row-draft">
                  <td><span className="switch" aria-hidden /></td>
                  <td className="row-title">New deployment</td>
                  {COLUMNS.slice(2, -1).map((c) => <td key={c} className="muted">–</td>)}
                  <td />
                </tr>
              ) : undefined}
              empty={deps.error ? null : (
                <Empty title="No deployments yet">
                  Create one here, or write a <code>deployments/&lt;name&gt;.md</code> file and run <code>bobos apply</code>.
                </Empty>
              )}
              row={(d) => (
                    <tr key={d.name} className={d.name === panel?.edit ? "row-editing" : d.name === fresh ? "row-fresh" : undefined}>
                      <td><EnabledSwitch d={d} block={deploymentBlock(caller, d)} busy={toggling.has(d.name)} onToggle={() => flip(d)} /></td>
                      <td className="cell-clip"><Link className="row-title mono" to={`/deployments/${encodeURIComponent(d.name)}`} title={d.name}>{d.name}</Link></td>
                      {d.schedule.cron ? (
                        <td title={`Time zone: ${d.schedule.timezone}`}>
                          <span className="mono">{d.schedule.cron}</span> <span className="muted small">{d.schedule.timezone === "UTC" ? "UTC" : utcOffset(d.schedule.timezone)}</span>
                        </td>
                      ) : <td className="muted">No schedule</td>}
                      <td><Link className="mono" to={`/agents/${encodeURIComponent(d.agent)}`}>{d.agent}</Link> <span className="muted">v{d.agent_version}</span></td>
                      <td className="cell-clip" title={d.next_run_at ? dateTime(d.next_run_at) : undefined}>{d.next_run_at ? shortDateTime(d.next_run_at) : <span className="muted">–</span>}</td>
                      <td className="muted" title={dateTime(d.updated_at)}>{ago(d.updated_at)}</td>
                      <td className="num">
                        <Button variant="ghost" small aria-label={`Edit ${d.name}`} disabled={!!panel || !!editBlock(caller, d)}
                          title={editBlock(caller, d) ?? "Edit the deployment"} onClick={() => setPanel({ edit: d.name })}>Edit</Button>
                      </td>
                    </tr>
              )}
            />
          )}
          {deps.data && <RawJson value={{ deployments: all() }} label="bobos deployments list" />}
        </div>
        {(creating || editing) && (
          <DeploymentPanel
            key={panel?.edit ?? ""}
            editing={editing}
            onClose={() => setPanel(undefined)}
            onSaved={(name) => {
              setPanel(undefined);
              setFresh(name);
              deps.reload();
            }}
          />
        )}
      </div>
    </div>
  );
}

export function DeploymentDetail() {
  const { name = "" } = useParams();
  const api = useApi();
  const navigate = useNavigate();
  const caller = useCaller();
  const dep = useAsync(() => api.deployment(name), [name], { pollMs: 10000 });
  const runs = useAsync(() => api.deploymentRuns(name), [name], { pollMs: 10000 });
  const action = useAction();
  const [archiving, setArchiving] = useState(false);
  const [editing, setEditing] = useState(false);

  if (dep.error && !dep.data) return <div className="page"><ErrorBox error={dep.error} title={`Cannot load the deployment ${name}`} onRetry={dep.reload} /><Link to="/deployments">Back to deployments</Link></div>;
  if (!dep.data) return <div className="page"><Loading label="Loading the deployment" /></div>;
  const d = dep.data;
  const block = deploymentBlock(caller, d);
  const archived = d.state === "archived";
  const reload = () => {
    dep.reload();
    runs.reload();
  };
  const set = (what: "pause" | "unpause") => action.run(async () => {
    await api.setDeployment(d.name, what);
    reload();
  });
  const runNow = () => action.run(async () => {
    const run = await api.runDeployment(d.name);
    reload();
    // The server records a run that could not start its session and answers 200 with the error.
    if (run.error) throw new Error(`The run could not start a session: ${run.error.message} (${run.error.code})`);
    if (run.session_id) navigate(`/sessions/${encodeURIComponent(run.session_id)}`);
  });

  return (
    <div className="page">
      <div className="crumbs"><Link to="/deployments">Deployments</Link> <span>/</span></div>
      <PageHeader
        title={<span className="mono">{d.name}</span>}
        subtitle={d.description || <span className="muted">No description</span>}
        actions={
          <>
            <Button onClick={() => setEditing(true)} disabled={editing || !!editBlock(caller, d)} title={editBlock(caller, d)}>Edit</Button>
            <Button variant="primary" onClick={runNow} disabled={archived || !!block || action.busy} title={block ?? "Start a session now, as the owner. Works while paused."}>Run now</Button>
            {d.state === "active"
              ? <Button onClick={() => set("pause")} disabled={!!block || action.busy} title={block}>Pause</Button>
              : <Button onClick={() => set("unpause")} disabled={archived || !!block || action.busy} title={block}>Unpause</Button>}
            <Button variant="danger" onClick={() => setArchiving(true)} disabled={archived || !!block} title={block}>Archive</Button>
          </>
        }
      />
      <div className={`split${editing ? " split-open" : ""}`}>
        <div className="split-main">
          <div className="meta-row"><DeploymentState d={d} /><span className="muted">Updated {dateTime(d.updated_at)}</span>{block && !archived && <span className="muted small">{block}</span>}</div>
          <ErrorBox error={action.error} title="The action failed" />
          {d.paused_reason?.type === "error" && (
            <Notice tone="error">
              The deployment paused itself after a run failed: {d.paused_reason.error?.message} Fix the cause, then unpause it.
            </Notice>
          )}
          <div className="grid-2">
            <div className="card">
              <div className="card-title">Schedule</div>
              <Facts rows={[
                ["Cron", schedule(d)],
                ["Next runs", d.upcoming_runs_at?.length ? <div>{d.upcoming_runs_at.map((t) => <div key={t} className="nowrap">{dateTime(t)}</div>)}</div> : <span className="muted">{d.schedule.cron ? `none while ${d.state}` : "none"}</span>],
              ]} />
            </div>
            <div className="card">
              <div className="card-title">Each session</div>
              <Facts rows={[
                ["Agent", <span className="mono"><Link to={`/agents/${encodeURIComponent(d.agent)}`}>{d.agent}</Link> version {d.agent_version}</span>],
                ["Environment", <Link className="mono" to={`/environments/${encodeURIComponent(d.environment)}`}>{d.environment}</Link>],
                ["Repository", d.repository ? <span className="mono"><Token text={d.repository.url} />{d.repository.ref ? ` @ ${d.repository.ref}` : ""} <span className="muted">(push {d.repository.push ?? "branches"})</span></span> : undefined],
                ["Memory", d.memory_stores?.length ? (
                  <ul className="memory-attached">
                    {d.memory_stores.map((m) => (
                      <li key={m.store}>
                        <Link className="mono" to={`/memory/${encodeURIComponent(m.store)}`}>{m.store}</Link> <span className="muted small">{ACCESS_LABELS[m.access] ?? m.access}</span>
                        {m.instructions && <div className="muted small">{m.instructions}</div>}
                      </li>
                    ))}
                  </ul>
                ) : undefined],
                ["Runs as", <span>{d.owner.name} <span className="muted">(the owner: their secrets and their cost)</span></span>],
              ]} />
            </div>
          </div>
          <div className="card">
            <div className="card-title">First message</div>
            <pre className="code-block file-text">{d.message}</pre>
          </div>
          {d.context && (
            <div className="card">
              <div className="card-title">Context <span className="muted small">added to each run's first message</span></div>
              <pre className="code-block">{JSON.stringify(d.context, null, 2)}</pre>
            </div>
          )}
          <div className="card">
            <div className="card-title">Runs</div>
            <ErrorBox error={runs.error} title="Cannot load the runs" onRetry={runs.reload} />
            {runs.loading ? <Loading label="Loading runs" /> : runs.data?.length ? (
              <ScrollTable
                label="Runs"
                items={runs.data}
                fill={false}
                head={<tr><th>Started</th><th>Trigger</th><th className="num">Agent</th><th>Session or error</th></tr>}
                row={(r) => (
                      <tr key={r.id}>
                        <td className="nowrap" title={dateTime(r.created_at)}>{ago(r.created_at)}</td>
                        <td>{r.trigger === "manual" ? <Badge>manual</Badge> : <span title={r.scheduled_at ? `Scheduled for ${dateTime(r.scheduled_at)}` : undefined}>schedule</span>}</td>
                        <td className="num mono">v{r.agent_version}</td>
                        <td className="cell-token">
                          {r.session_id
                            ? <Link className="mono" to={`/sessions/${encodeURIComponent(r.session_id)}`}><Token text={r.session_id} /></Link>
                            : r.error
                              ? <span className="error-text"><Badge tone="error">{r.error.code}</Badge> {r.error.message}</span>
                              : <span className="muted">starting…</span>}
                        </td>
                      </tr>
                )}
              />
            ) : !runs.error && <div className="muted">No runs yet.</div>}
          </div>
          <RawJson value={d} label={`bobos deployments get ${d.name}`} />
        </div>
        {editing && (
          <DeploymentPanel editing={d} onClose={() => setEditing(false)} onSaved={() => { setEditing(false); reload(); }} />
        )}
      </div>
      {archiving && (
        <Confirm title={`Archive ${d.name}`} confirmLabel="Archive" danger onClose={() => setArchiving(false)} onConfirm={async () => { await api.setDeployment(d.name, "archive"); reload(); }}>
          The deployment stops for good. It cannot be unpaused, run or applied again. Its runs and their sessions stay readable.
        </Confirm>
      )}
    </div>
  );
}
