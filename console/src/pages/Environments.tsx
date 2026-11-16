import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { useCaller, useHealth } from "../components/Layout";
import { useUnsavedGuard } from "../components/UnsavedGuard";
import { Badge, Button, Chips, Confirm, Empty, EnvStatus, ErrorBox, Facts, Loading, Notice, PageHeader, RawJson, Token } from "../components/ui";
import type { EnvApplyResult } from "../lib/api";
import { environmentBlock } from "../lib/access";
import { ago, dateTime } from "../lib/format";
import { NEW_ENVIRONMENT, environmentYaml, parseEnvironmentYaml } from "../lib/environment";
import { useAction, useApi, useAsync } from "../lib/hooks";

export function Environments() {
  const api = useApi();
  const navigate = useNavigate();
  const envs = useAsync(() => api.environments(), [], { pollMs: 3000 });
  const block = environmentBlock(useCaller());
  const [showArchived, setShowArchived] = useState(false);
  const all = envs.data ?? [];
  const rows = all.filter((e) => showArchived || !e.archived);
  const archived = all.filter((e) => e.archived).length;
  return (
    <div className="page">
      <PageHeader
        title="Environments"
        subtitle="Sandboxes for sessions: the base image plus packages, variables, secrets and network rules. One agent can run in many environments."
        actions={<><Button onClick={() => navigate("/apply")}>Apply from files</Button><Button variant="primary" onClick={() => navigate("/environments/new")} disabled={!!block} title={block}>New environment</Button></>}
      />
      {block && <div className="muted small">{block}</div>}
      {archived > 0 && (
        <div className="toolbar">
          <label className="check"><input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} /> Show archived environments ({archived})</label>
        </div>
      )}
      <ErrorBox error={envs.error} title="Cannot load the environments" onRetry={envs.reload} />
      {envs.loading ? <Loading label="Loading environments" /> : rows.length ? (
        <div className="table-wrap">
          <table className="table">
            <thead><tr><th>Environment</th><th>Status</th><th>Image</th><th>Updated</th></tr></thead>
            <tbody>
              {rows.map((e) => (
                <tr key={e.name}>
                  <td>
                    <Link className="row-title mono" to={`/environments/${encodeURIComponent(e.name)}`}>{e.name}</Link> {e.archived && <Badge>archived</Badge>}
                    {e.description && <div className="row-sub">{e.description}</div>}
                  </td>
                  <td><EnvStatus status={e.status} /></td>
                  <td className="mono small cell-token"><Token text={e.image} /></td>
                  <td className="nowrap">{ago(e.updated_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : !envs.error && <Empty title="No environments">The default environment appears when the server starts.</Empty>}
      {envs.data && <RawJson value={{ environments: all }} label="bobos environments list" />}
    </div>
  );
}

export function EnvironmentDetail() {
  const { name = "" } = useParams();
  const api = useApi();
  const navigate = useNavigate();
  const block = environmentBlock(useCaller());
  const [archiving, setArchiving] = useState(false);
  const [building, setBuilding] = useState(false);
  const env = useAsync(() => api.environment(name), [name], { pollMs: 3000, poll: building });
  useEffect(() => setBuilding(env.data?.status === "building"), [env.data?.status]);

  if (env.error && !env.data) return <div className="page"><ErrorBox error={env.error} title={`Cannot load the environment ${name}`} onRetry={env.reload} /><Link to="/environments">Back to environments</Link></div>;
  if (!env.data) return <div className="page"><Loading label="Loading the environment" /></div>;
  const e = env.data;
  const pk = e.packages ?? {};
  return (
    <div className="page">
      <div className="crumbs"><Link to="/environments">Environments</Link> <span>/</span></div>
      <PageHeader
        title={<span className="mono">{e.name}</span>}
        subtitle={e.description || <span className="muted">No description</span>}
        actions={
          <>
            <Button variant="primary" onClick={() => navigate(`/environments/${encodeURIComponent(e.name)}/edit`)} disabled={e.name === "default" || !!block} title={e.name === "default" ? "The default environment cannot be changed" : block}>Edit</Button>
            <Button variant="danger" onClick={() => setArchiving(true)} disabled={e.archived || e.name === "default" || !!block} title={block}>Archive</Button>
          </>
        }
      />
      <div className="meta-row"><EnvStatus status={e.status} />{e.archived && <Badge>archived</Badge>}<span className="muted">Updated {dateTime(e.updated_at)}</span>{block && e.name !== "default" && <span className="muted small">{block}</span>}</div>
      {e.status === "building" && <Notice tone="info">The image is building. This page refreshes every 3 seconds. Sessions can use the environment when it is ready.</Notice>}
      {e.warnings?.map((w) => <Notice key={w} tone="warning">{w}</Notice>)}
      <div className="grid-2">
        <div className="card">
          <div className="card-title">Image</div>
          <Facts rows={[
            ["Sessions run", <Token className="mono" text={e.image} />],
            ["Base image", <Token className="mono" text={e.base_image ?? ""} />],
          ]} />
        </div>
        <div className="card">
          <div className="card-title">Packages</div>
          <Facts rows={[["apt", <Chips items={pk.apt} mono />], ["pip", <Chips items={pk.pip} mono />], ["npm", <Chips items={pk.npm} mono />]]} />
        </div>
        <div className="card">
          <div className="card-title">Variables and secrets</div>
          <Facts rows={[
            ["Variables", e.env && Object.keys(e.env).length ? <span className="mono">{Object.entries(e.env).map(([k, v]) => <div key={k}><Token text={`${k}=${v}`} /></div>)}</span> : <span className="muted">none</span>],
            ["Secrets", <Chips items={e.secrets} mono />],
          ]} />
        </div>
        <div className="card">
          <div className="card-title">Network</div>
          <Facts rows={[["Mode", e.network?.mode ?? "open"], ["Allowed hosts", e.network?.mode === "restricted" ? <Chips items={e.network?.allow} mono /> : undefined]]} />
        </div>
      </div>
      {e.status === "failed" && (
        <div className="card">
          <div className="card-title">Build log</div>
          <pre className="code-block code-error file-text">{e.build_log || "(empty)"}</pre>
        </div>
      )}
      <RawJson value={e} label={`bobos environments get ${e.name}`} />
      {archiving && (
        <Confirm title={`Archive ${e.name}`} confirmLabel="Archive" danger onClose={() => setArchiving(false)} onConfirm={async () => { await api.archiveEnvironment(e.name); env.reload(); }}>
          New sessions cannot use an archived environment. Applying it again restores it.
        </Confirm>
      )}
    </div>
  );
}

export function EnvironmentEditor() {
  const { name } = useParams();
  const api = useApi();
  const navigate = useNavigate();
  const { health, error: healthError } = useHealth();
  const [text, setText] = useState<string>();
  const [loaded, setLoaded] = useState<string>();
  const [loadError, setLoadError] = useState<Error>();
  const [plan, setPlan] = useState<EnvApplyResult>();
  const preview = useAction();
  const apply = useAction();
  const guard = useUnsavedGuard(text !== undefined && text !== loaded, "the edits to the environment");
  const sandboxImage = health?.sandbox_image;

  // Load once per environment. The health check refreshes every few seconds; that must not
  // reload the text over the user's edits.
  useEffect(() => {
    if (!name) {
      setText(NEW_ENVIRONMENT);
      setLoaded(NEW_ENVIRONMENT);
      return;
    }
    if (!sandboxImage) return; // the default image decides whether `image` is written
    let live = true;
    api.environment(name).then((e) => {
      if (!live) return;
      const yaml = environmentYaml(e, sandboxImage);
      setText(yaml);
      setLoaded(yaml);
    }, (e: Error) => live && setLoadError(e));
    return () => {
      live = false;
    };
  }, [api, name, sandboxImage]);

  const parsed = useMemo(() => {
    if (text === undefined) return {};
    try {
      return { body: parseEnvironmentYaml(text) };
    } catch (e) {
      return { error: e as Error };
    }
  }, [text]);

  if (loadError) return <div className="page"><ErrorBox error={loadError} title="Cannot load the environment" /></div>;
  if (text === undefined && healthError) return <div className="page"><ErrorBox error={healthError} title="Cannot load the environment" /></div>;
  if (text === undefined) return <div className="page"><Loading label="Loading the environment" /></div>;

  const runPreview = async () => {
    if (!parsed.body) return;
    setPlan(undefined);
    const r = await preview.run(() => api.applyEnvironment(parsed.body!, true));
    if (r) {
      setPlan(r);
      apply.setError(undefined);
    }
  };
  const runApply = async () => {
    if (!parsed.body) return;
    const r = await apply.run(() => api.applyEnvironment(parsed.body!, false));
    if (r) guard.allowNext();
    if (r) navigate(`/environments/${encodeURIComponent(r.name)}`);
  };

  return (
    <div className="page page-editor">
      <div className="crumbs"><Link to="/environments">Environments</Link> <span>/</span></div>
      <PageHeader
        title={name ? <>Edit <span className="mono">{name}</span></> : "New environment"}
        subtitle="The environment as YAML, the same file that bobos apply reads. Packages make the server build an image on top of the base image."
        actions={
          <>
            <Button onClick={() => navigate(name ? `/environments/${encodeURIComponent(name)}` : "/environments")}>Cancel</Button>
            <Button onClick={runPreview} disabled={!parsed.body || preview.busy}>{preview.busy ? "Checking…" : "Preview changes"}</Button>
            <Button variant="primary" onClick={runApply} disabled={!parsed.body || apply.busy}>{apply.busy ? "Applying…" : "Apply"}</Button>
          </>
        }
      />
      {parsed.error && <Notice tone="error"><div className="notice-text mono">{parsed.error.message}</div></Notice>}
      <ErrorBox error={preview.error} title="The preview failed" />
      <ErrorBox error={apply.error} title="Apply failed" />
      {plan && (
        <Notice tone={plan.action === "unchanged" ? "info" : "success"}>
          <div>
            <strong>
              {plan.action === "create" && <>Apply creates the environment <span className="mono">{plan.name}</span>.</>}
              {plan.action === "update" && <>Apply updates <span className="mono">{plan.name}</span>.</>}
              {plan.action === "unchanged" && <>Nothing changes for <span className="mono">{plan.name}</span>.</>}
            </strong>
            {plan.changes.length > 0 && <div className="plan-changes">Changed parts: {plan.changes.map((c) => <Badge key={c}>{c}</Badge>)}</div>}
            <div className="small">Image: <span className="mono">{plan.image}</span> ({plan.status})</div>
            {plan.warnings?.map((w) => <div key={w} className="plan-warning">Warning: {w}</div>)}
          </div>
        </Notice>
      )}
      <div className="editor">
        <textarea className="editor-text mono" value={text} spellCheck={false} aria-label="Environment YAML" onChange={(e) => { setText(e.target.value); setPlan(undefined); preview.setError(undefined); apply.setError(undefined); }} />
      </div>
      <p className="muted small">Keys: name, description, image, packages (apt, pip, npm), env, secrets, network (mode: open or restricted, allow).</p>
      {guard.dialog}
    </div>
  );
}
