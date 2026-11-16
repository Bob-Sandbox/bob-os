import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { useCaller, useHealth } from "../components/Layout";
import { useUnsavedGuard } from "../components/UnsavedGuard";
import { Segmented, useDryRun } from "../components/form";
import { Badge, Button, Chips, Confirm, Empty, EnvStatus, ErrorBox, Facts, Loading, Notice, PageHeader, RawJson, Token } from "../components/ui";
import { environmentBlock } from "../lib/access";
import { ago, dateTime } from "../lib/format";
import {
  blankEnvironment, envFieldOf, environmentChecks, environmentYaml, parseEnvironmentYaml, specFromEnvironment, specYaml, validEnvName,
} from "../lib/environment";
import { environmentExamples } from "../lib/examples";
import { EnvironmentForm, envPlanSentence, type EnvErrors } from "./EnvironmentForm";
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
        actions={<><Button onClick={() => navigate("/apply")}>Apply from files</Button><Button variant="primary" onClick={() => navigate("/environments/new")} disabled={!!block} title={block}>Create environment</Button></>}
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

/**
 * Create or edit an environment. Two views of the same environment: a form, and the YAML file
 * that `bobos apply` reads. A new environment can also start from an example or a file. A dry
 * run, a short time after each edit, shows what Create or Save will do, or the server's error
 * next to its field.
 */
export function EnvironmentEditor() {
  const { name } = useParams();
  const [params] = useSearchParams();
  const api = useApi();
  const navigate = useNavigate();
  const block = environmentBlock(useCaller());
  const { health, error: healthError } = useHealth();
  const editing = !!name;
  const [view, setView] = useState<"form" | "file">(params.get("view") === "file" ? "file" : "form");
  const [initial, setInitial] = useState<Record<string, unknown>>();
  const [spec, setSpec] = useState<Record<string, unknown>>();
  // The File view's text; undefined until there is something to show.
  const [text, setText] = useState<string>();
  // The spec the text was last made from or read into.
  const synced = useRef<string>(undefined);
  const [loadError, setLoadError] = useState<Error>();
  const [switchError, setSwitchError] = useState<Error>();
  const [formKey, setFormKey] = useState(0);
  const [resetting, setResetting] = useState(false);
  const apply = useAction();
  const vault = useAsync(() => api.usableSecrets().catch(() => []), []);
  const sandboxImage = health?.sandbox_image;

  // Load once per environment. The health check refreshes every few seconds; that must not
  // reload the form over the user's edits.
  useEffect(() => {
    if (!name) {
      const blank = blankEnvironment();
      setInitial(blank);
      setSpec(blank);
      synced.current = JSON.stringify(blank);
      return;
    }
    if (!sandboxImage) return; // the default image decides whether `image` is written
    let live = true;
    api.environment(name).then((e) => {
      if (!live) return;
      const s = specFromEnvironment(e, sandboxImage);
      setInitial(s);
      setSpec(s);
      setText(environmentYaml(e, sandboxImage));
      synced.current = JSON.stringify(s);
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
  const current = view === "form" ? spec : parsed.body;
  const checks = current ? environmentChecks(current) : {};
  const fixed = editing && name === "default" ? "The default environment cannot be changed." : undefined;
  const previewBody = current && validEnvName(current) && !Object.keys(checks).length && !block && !fixed ? current : undefined;
  const dry = useDryRun(previewBody, (b) => api.applyEnvironment(b, true));

  const dirty = (() => {
    if (!initial) return false;
    if (view === "file") {
      if (text === undefined) return false;
      try {
        return JSON.stringify(parseEnvironmentYaml(text, false)) !== JSON.stringify(initial);
      } catch {
        return true;
      }
    }
    return !!spec && JSON.stringify(spec) !== JSON.stringify(initial);
  })();
  const guard = useUnsavedGuard(dirty, editing ? "the edits to the environment" : "the new environment");

  if (loadError) return <div className="page"><ErrorBox error={loadError} title="Cannot load the environment" /><Link to="/environments">Back to environments</Link></div>;
  if (!spec && healthError) return <div className="page"><ErrorBox error={healthError} title="Cannot load the environment" /></div>;
  if (!spec || !initial) return <div className="page"><Loading label="Loading the environment" /></div>;

  const serverError = apply.error ?? dry.error;
  const errorField = serverError ? envFieldOf(serverError.message) : undefined;
  const errors: EnvErrors = { ...checks, ...(errorField ? { [errorField]: serverError!.message } : {}) };
  const general = serverError && !errorField ? serverError : undefined;
  const stop = block ?? fixed;
  // Save follows the dry run: an archived environment, or one whose build failed, can be applied
  // again with no edit; "unchanged" or an error keeps it off until the next edit.
  const canSave = !!current && validEnvName(current) && !Object.keys(checks).length && !stop && !apply.busy
    && !dry.checking && !!dry.result && dry.result.action !== "unchanged";

  const changeSpec = (s: Record<string, unknown>) => {
    setSpec(s);
    apply.setError(undefined);
  };
  const changeText = (t: string) => {
    setText(t);
    apply.setError(undefined);
  };
  const switchTo = (next: "form" | "file") => {
    setSwitchError(undefined);
    if (next === "file") {
      if (JSON.stringify(spec) !== synced.current) {
        setText(specYaml(spec));
        synced.current = JSON.stringify(spec);
      }
    } else if (text !== undefined) {
      let read: Record<string, unknown>;
      try {
        read = parseEnvironmentYaml(text, false);
      } catch (e) {
        setSwitchError(e as Error);
        return;
      }
      if (JSON.stringify(read) !== JSON.stringify(spec)) {
        setSpec(read);
        setFormKey((k) => k + 1);
      }
      synced.current = JSON.stringify(read);
    }
    setView(next);
  };
  const save = async () => {
    if (!current || !canSave) return;
    const r = await apply.run(() => api.applyEnvironment(current, false));
    if (r) {
      guard.allowNext();
      navigate(`/environments/${encodeURIComponent(r.name)}`);
    }
  };
  const reset = () => {
    setSpec(initial);
    setText(editing ? specYaml(initial) : undefined);
    synced.current = JSON.stringify(initial);
    setFormKey((k) => k + 1);
    apply.setError(undefined);
  };
  const saveLabel = apply.busy ? (editing ? "Saving…" : "Creating…") : editing ? "Save" : "Create environment";

  return (
    <div className="page page-form">
      <div className="crumbs"><Link to="/environments">Environments</Link> <span>/</span> {name && <><Link to={`/environments/${encodeURIComponent(name)}`}>{name}</Link> <span>/</span></>}</div>
      <PageHeader
        title={name ? <>Edit <span className="mono">{name}</span></> : "New environment"}
        subtitle={editing
          ? "A reusable sandbox for sessions. The form and the YAML file are two views of the same environment."
          : <>A reusable sandbox for sessions. Fill in a form, or start from a template or a file. Both make the same YAML file that <code>bobos apply</code> reads.</>}
        actions={
          <Segmented label="How to edit the environment" value={view} onChange={switchTo}
            options={editing
              ? [{ value: "form", label: "Form" }, { value: "file", label: "YAML" }]
              : [{ value: "form", label: "Fill in a form" }, { value: "file", label: "Template or file" }]} />
        }
      />
      {stop && <Notice tone="warning">{stop}</Notice>}
      {switchError && <Notice tone="error"><div className="notice-text">The form cannot show this text: {switchError.message} Fix it here first.</div></Notice>}
      {view === "form" ? (
        <EnvironmentForm key={formKey} value={spec} onChange={changeSpec} editing={editing} errors={errors}
          sandboxImage={sandboxImage} secretNames={(vault.data ?? []).map((s) => s.name)} />
      ) : (
        <>
          {!editing && <EnvStartFrom dirty={dirty} onPick={(t) => { changeText(t); synced.current = undefined; setSwitchError(undefined); }} />}
          {text !== undefined && (
            <>
              {parsed.error && <Notice tone="error"><div className="notice-text mono">{parsed.error.message}</div></Notice>}
              {Object.values(checks).map((c) => <Notice key={c} tone="error"><div className="notice-text">{c}</div></Notice>)}
              <div className="editor">
                <textarea className="editor-text mono" value={text} spellCheck={false} aria-label="Environment YAML" onChange={(e) => changeText(e.target.value)} />
              </div>
              <p className="muted small">Keys: name, description, image, packages (apt, pip, npm), env, secrets, network (mode: open or restricted, allow).</p>
            </>
          )}
        </>
      )}
      <div className="form-status" aria-live="polite">
        {serverError && !dry.checking ? (
          general || view === "file"
            ? <ErrorBox error={serverError} title={editing ? "The environment cannot be saved" : "The environment cannot be created"} />
            : <span className="error-text">{serverError.message}</span>
        ) : dry.checking ? <span className="muted">Checking with the server…</span>
          : dry.result ? (
            <>
              <div>{envPlanSentence(dry.result, editing)}</div>
              {dry.result.action === "update" && dry.result.changes.length > 0 && <div className="muted small">Changes: {dry.result.changes.join(", ")}</div>}
              {dry.result.warnings?.map((w) => <div key={w} className="warning-text small">{w}</div>)}
            </>
          ) : null}
      </div>
      <div className="form-actions">
        <Button onClick={() => (dirty ? setResetting(true) : reset())} disabled={!dirty || apply.busy}>Reset</Button>
        <span className="form-actions-gap" />
        <Button onClick={() => navigate(name ? `/environments/${encodeURIComponent(name)}` : "/environments")}>Cancel</Button>
        <Button variant="primary" onClick={save} disabled={!canSave} title={stop}>{saveLabel}</Button>
      </div>
      {resetting && (
        <Confirm title="Reset the environment?" confirmLabel="Reset" danger onClose={() => setResetting(false)} onConfirm={async () => reset()}>
          {editing ? "The form goes back to the stored environment. Your edits are lost." : "The form goes back to empty. What you filled in is lost."}
        </Confirm>
      )}
      {guard.dialog}
    </div>
  );
}

/** The starting points of a new environment: the examples, or a YAML file from this computer. */
function EnvStartFrom({ dirty, onPick }: { dirty: boolean; onPick: (text: string) => void }) {
  const examples = useMemo(() => environmentExamples(), []);
  const [asking, setAsking] = useState<{ label: string; text: string }>();
  const [error, setError] = useState<unknown>();
  const pick = (label: string, t: string) => (dirty ? setAsking({ label, text: t }) : onPick(t));
  return (
    <div className="start-from">
      <div className="start-from-title">Start from a template</div>
      <div className="template-grid">
        {examples.map((x) => (
          <button key={x.id} type="button" className="template-card" onClick={() => pick(x.id, x.text)}>
            <span className="template-name mono">{x.id}</span>
            <span className="template-desc">{x.description}</span>
          </button>
        ))}
      </div>
      <div className="start-from-files">
        <span className="muted">Or open your own:</span>
        <label className="btn btn-secondary btn-small">
          A YAML file
          <input type="file" accept=".yaml,.yml" hidden onChange={async (e) => {
            const f = e.target.files?.[0];
            e.target.value = "";
            if (!f) return;
            setError(undefined);
            try {
              const t = await f.text();
              parseEnvironmentYaml(t);
              pick(f.name, t);
            } catch (err) {
              setError(err);
            }
          }} />
        </label>
      </div>
      <ErrorBox error={error} title="This file cannot be opened" />
      {asking && (
        <Confirm title={`Start from ${asking.label}?`} confirmLabel="Replace" danger onClose={() => setAsking(undefined)}
          onConfirm={async () => onPick(asking.text)}>
          The environment you started is replaced, and your edits are lost.
        </Confirm>
      )}
    </div>
  );
}
