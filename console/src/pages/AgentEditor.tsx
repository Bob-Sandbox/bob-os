import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { Badge, Button, ErrorBox, Field, Loading, Modal, Notice, PageHeader } from "../components/ui";
import type { ApplyResult } from "../lib/api";
import { useAction, useApi } from "../lib/hooks";
import { useUnsavedGuard } from "../components/UnsavedGuard";
import { MANIFEST, NEW_AGENT, buildPayload, cleanPath, sourceFromDefinition, templateFor } from "../lib/manifest";

/** The manifest editor: agent.md plus the agent's files as text tabs, with a dry run and apply. */
export function AgentEditor() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const version = params.get("version") ? Number(params.get("version")) : undefined;
  const api = useApi();
  const navigate = useNavigate();
  const [files, setFiles] = useState<Record<string, string>>();
  const [loaded, setLoaded] = useState<Record<string, string>>();
  const [loadError, setLoadError] = useState<Error>();
  const [current, setCurrent] = useState(MANIFEST);
  const [plan, setPlan] = useState<ApplyResult>();
  const [adding, setAdding] = useState(false);
  const preview = useAction();
  const apply = useAction();

  useEffect(() => {
    if (!id) {
      setFiles({ [MANIFEST]: NEW_AGENT });
      setLoaded({ [MANIFEST]: NEW_AGENT });
      return;
    }
    api.agent(id, version).then(
      (a) => {
        const src = sourceFromDefinition(a.definition);
        setFiles({ [MANIFEST]: src.agentMd, ...src.files });
        setLoaded({ [MANIFEST]: src.agentMd, ...src.files });
      },
      (e: Error) => setLoadError(e),
    );
  }, [api, id, version]);

  const parsed = useMemo(() => {
    if (!files) return {};
    try {
      const { [MANIFEST]: md, ...rest } = files;
      return { payload: buildPayload(md ?? "", rest) };
    } catch (e) {
      return { error: e as Error };
    }
  }, [files]);

  // Unsaved edits: leaving the page asks first; a reload gets the browser's warning.
  const dirty = files !== loaded && JSON.stringify(files) !== JSON.stringify(loaded);
  const guard = useUnsavedGuard(dirty, "the edits to the agent");
  const [renaming, setRenaming] = useState<string>();

  if (loadError) return <div className="page"><ErrorBox error={loadError} title="Cannot load the agent" /><Link to="/agents">Back to agents</Link></div>;
  if (!files) return <div className="page"><Loading label="Loading the agent" /></div>;

  const paths = [MANIFEST, ...Object.keys(files).filter((p) => p !== MANIFEST).sort()];
  // A change of the text makes the last plan and the errors of earlier requests out of date.
  const changed = () => {
    setPlan(undefined);
    preview.setError(undefined);
    apply.setError(undefined);
  };
  const edit = (text: string) => {
    setFiles({ ...files, [current]: text });
    changed();
  };
  const name = parsed.payload?.manifest.name as string | undefined;
  const renamed = Boolean(id && name && name !== id);

  const runPreview = async () => {
    if (!parsed.payload) return;
    setPlan(undefined);
    const r = await preview.run(() => api.applyAgent(parsed.payload!, true));
    if (r) {
      setPlan(r);
      apply.setError(undefined);
    }
  };
  const runApply = async () => {
    if (!parsed.payload) return;
    const r = await apply.run(() => api.applyAgent(parsed.payload!, false));
    if (r) guard.allowNext();
    if (r) navigate(`/agents/${encodeURIComponent(r.id)}`);
  };

  return (
    <div className="page page-editor">
      <div className="crumbs"><Link to="/agents">Agents</Link> <span>/</span> {id && <><Link to={`/agents/${encodeURIComponent(id)}`}>{id}</Link> <span>/</span></>}</div>
      <PageHeader
        title={id ? <>Edit <span className="mono">{id}</span></> : "New agent"}
        subtitle={<>Edit <span className="mono">agent.md</span> (a YAML header and the instructions) and the agent's files. <strong>Preview changes</strong> shows what apply will do; <strong>Apply</strong> stores a new version.{version ? ` Started from v${version}.` : ""}</>}
        actions={
          <>
            <Button onClick={() => navigate(id ? `/agents/${encodeURIComponent(id)}` : "/agents")}>Cancel</Button>
            <Button onClick={runPreview} disabled={!parsed.payload || preview.busy}>{preview.busy ? "Checking…" : "Preview changes"}</Button>
            <Button variant="primary" onClick={runApply} disabled={!parsed.payload || apply.busy}>{apply.busy ? "Applying…" : "Apply"}</Button>
          </>
        }
      />
      {renamed && <Notice tone="warning">The name in agent.md is <span className="mono">{name}</span>. Apply creates or updates the agent <span className="mono">{name}</span>, not <span className="mono">{id}</span>.</Notice>}
      {parsed.error && <Notice tone="error"><div className="notice-text mono">{parsed.error.message}</div></Notice>}
      <ErrorBox error={preview.error} title="The preview failed" />
      <ErrorBox error={apply.error} title="Apply failed" />
      {plan && <PlanBox plan={plan} />}
      <div className="editor">
        <div className="editor-tabs" role="tablist">
          {paths.map((p) => (
            <div key={p} className={`editor-tab${p === current ? " active" : ""}`}>
              <button type="button" role="tab" aria-selected={p === current} className="mono" onClick={() => setCurrent(p)}>{p}</button>
              {p !== MANIFEST && (
                <button type="button" className="icon-btn" aria-label={`Rename ${p}`} title="Rename this file" onClick={() => setRenaming(p)}>
                  <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden><path d="M11 2.5l2.5 2.5L6 12.5H3.5V10z" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" /></svg>
                </button>
              )}
              {p !== MANIFEST && (
                <button type="button" className="icon-btn" aria-label={`Remove ${p}`} title="Remove this file" onClick={() => {
                  const { [p]: _gone, ...rest } = files;
                  void _gone;
                  setFiles(rest);
                  changed();
                  if (current === p) setCurrent(MANIFEST);
                }}>×</button>
              )}
            </div>
          ))}
          <button type="button" className="editor-add" onClick={() => setAdding(true)}>+ Add file</button>
        </div>
        <textarea
          className="editor-text mono"
          value={files[current] ?? ""}
          onChange={(e) => edit(e.target.value)}
          spellCheck={false}
          aria-label={`Text of ${current}`}
          onKeyDown={(e) => {
            if (e.key === "Tab" && !e.shiftKey) {
              e.preventDefault();
              const t = e.currentTarget;
              const { selectionStart: s, selectionEnd: end, value } = t;
              edit(value.slice(0, s) + "  " + value.slice(end));
              requestAnimationFrame(() => t.setSelectionRange(s + 2, s + 2));
            }
          }}
        />
      </div>
      <p className="muted small">
        Paths are relative to the agent folder: <span className="mono">skills/&lt;name&gt;/SKILL.md</span>, <span className="mono">agents/&lt;name&gt;.md</span>, <span className="mono">rules/*.md</span>, <span className="mono">hooks/*</span>, <span className="mono">modes.yaml</span>. A skill or subagent is used only when the header names it.
      </p>
      {renaming && (
        <AddFile
          title={`Rename ${renaming}`}
          action="Rename"
          initial={renaming}
          existing={paths.filter((p) => p !== renaming)}
          onClose={() => setRenaming(undefined)}
          onAdd={(p) => {
            if (p !== renaming) {
              const next: Record<string, string> = {};
              for (const [k, v] of Object.entries(files)) next[k === renaming ? p : k] = v;
              setFiles(next);
              if (current === renaming) setCurrent(p);
              changed();
            }
            setRenaming(undefined);
          }}
        />
      )}
      {guard.dialog}
      {adding && (
        <AddFile
          existing={paths}
          onClose={() => setAdding(false)}
          onAdd={(p) => {
            setFiles({ ...files, [p]: templateFor(p) });
            setCurrent(p);
            changed();
            setAdding(false);
          }}
        />
      )}
    </div>
  );
}

function PlanBox({ plan }: { plan: ApplyResult }) {
  const tone = plan.action === "unchanged" ? "info" : "success";
  return (
    <Notice tone={tone}>
      <div>
        <strong>
          {plan.action === "create" && <>Apply creates the agent <span className="mono">{plan.id}</span> as v{plan.version}.</>}
          {plan.action === "update" && <>Apply updates <span className="mono">{plan.id}</span> to v{plan.version}.</>}
          {plan.action === "unchanged" && <>Nothing changes: <span className="mono">{plan.id}</span> v{plan.version} has this definition.</>}
        </strong>
        {plan.changes.length > 0 && <div className="plan-changes">Changed parts: {plan.changes.map((c) => <Badge key={c}>{c}</Badge>)}</div>}
        {plan.warnings.map((w) => <div key={w} className="plan-warning">Warning: {w}</div>)}
      </div>
    </Notice>
  );
}

function AddFile({ existing, onAdd, onClose, title = "Add a file", action = "Add", initial = "skills/my-skill/SKILL.md" }: {
  existing: string[]; onAdd: (path: string) => void; onClose: () => void; title?: string; action?: string; initial?: string;
}) {
  const [path, setPath] = useState(initial);
  let error = "";
  let clean = "";
  try {
    clean = cleanPath(path);
    if (existing.includes(clean)) error = "A file with this path exists.";
    if (clean === MANIFEST) error = "agent.md is the manifest tab.";
  } catch (e) {
    error = (e as Error).message;
  }
  return (
    <Modal title={title} onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={!!error} onClick={() => onAdd(clean)}>{action}</Button></>}>
      <Field label="Path in the agent folder" hint={error || "For example rules/style.md, agents/test-runner.md or hooks/check.sh."}>
        <input className="mono" value={path} onChange={(e) => setPath(e.target.value)} spellCheck={false}
          onKeyDown={(e) => { if (e.key === "Enter" && !error) onAdd(clean); }} />
      </Field>
    </Modal>
  );
}
