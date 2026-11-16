import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { Button, Confirm, ErrorBox, Field, Loading, Modal, Notice, PageHeader } from "../components/ui";
import { Segmented, useDryRun } from "../components/form";
import { useUnsavedGuard } from "../components/UnsavedGuard";
import type { AgentPayload, ApplyResult } from "../lib/api";
import { agentBody, agentChecks, agentFieldOf, agentFileMap, blankAgent, hasMode, validName, type AgentField } from "../lib/agentForm";
import { agentExamples } from "../lib/examples";
import { Tree, loadPicked, type FileTree } from "../lib/folder";
import { useAction, useApi, useAsync } from "../lib/hooks";
import { MANIFEST, buildPayload, cleanPath, sourceFromDefinition, templateFor } from "../lib/manifest";
import { AgentForm, AgentSummary, planSentence, type AgentErrors } from "./AgentForm";
import { fromInput } from "./ApplyFiles";

type View = "form" | "file";

/** The payload of the File view, or why its text does not make one. */
function parseFiles(files: Record<string, string>, requireName = true): { payload?: AgentPayload; error?: Error } {
  try {
    const { [MANIFEST]: md, ...rest } = files;
    return { payload: buildPayload(md ?? "", rest, requireName) };
  } catch (e) {
    return { error: e as Error };
  }
}

/**
 * Create or edit an agent. Two views of the same agent: a form, and agent.md with the other
 * files of the agent folder as text tabs. A new agent can also start from an example or from
 * files on this computer. A dry run, a short time after each edit, shows what Create or Save
 * will do, or the server's error next to its field.
 */
export function AgentEditor() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const version = params.get("version") ? Number(params.get("version")) : undefined;
  const api = useApi();
  const navigate = useNavigate();
  const editing = !!id;
  const [view, setView] = useState<View>(params.get("view") === "file" ? "file" : "form");
  const [initial, setInitial] = useState<AgentPayload>();
  const [payload, setPayload] = useState<AgentPayload>();
  // The File view's text; undefined until there is something to show.
  const [files, setFiles] = useState<Record<string, string>>();
  // The payload the File view's text was last made from or read into.
  const synced = useRef<string>(undefined);
  const [loadError, setLoadError] = useState<Error>();
  const [invalid, setInvalid] = useState<Partial<Record<AgentField, string>>>({});
  const [switchError, setSwitchError] = useState<Error>();
  const [formKey, setFormKey] = useState(0);
  const [resetting, setResetting] = useState(false);
  const apply = useAction();
  const vault = useAsync(() => api.usableSecrets().catch(() => []), []);

  useEffect(() => {
    if (!id) {
      const blank = blankAgent();
      setInitial(blank);
      setPayload(blank);
      synced.current = JSON.stringify(blank);
      return;
    }
    api.agent(id, version).then(
      (a) => {
        const src = sourceFromDefinition(a.definition);
        const fileMap = { [MANIFEST]: src.agentMd, ...src.files };
        const p = buildPayload(src.agentMd, src.files);
        setInitial(p);
        setPayload(p);
        setFiles(fileMap);
        synced.current = JSON.stringify(p);
      },
      (e: Error) => setLoadError(e),
    );
  }, [api, id, version]);

  const parsed = useMemo(() => (files ? parseFiles(files) : {}), [files]);
  // What Create or Save sends: the form's payload, or the File view's text.
  const current = view === "form" ? payload : parsed.payload;
  const checks = current ? agentChecks(current) : {};
  const blocked = Object.keys(checks).length > 0 || (view === "form" && Object.values(invalid).some(Boolean));
  const needsBody = !!current && !current.instructions.trim() && !hasMode(current);
  // The dry run: with a valid name and no local error. Empty instructions get a stand-in, so the
  // server reports on the rest; Create stays off until they are written.
  const previewBody = current && validName(current) && !blocked
    ? agentBody(needsBody ? { ...current, instructions: "Preview." } : current) : undefined;
  const dry = useDryRun(previewBody, (b) => api.applyAgent(b, true));

  const dirty = (() => {
    if (!initial) return false;
    if (view === "file") {
      if (!files) return false;
      const loose = parseFiles(files, false);
      return !loose.payload || JSON.stringify(agentBody(loose.payload)) !== JSON.stringify(agentBody(initial));
    }
    return !!payload && JSON.stringify(agentBody(payload)) !== JSON.stringify(agentBody(initial));
  })();
  const guard = useUnsavedGuard(dirty, editing ? "the edits to the agent" : "the new agent");

  if (loadError) return <div className="page"><ErrorBox error={loadError} title="Cannot load the agent" /><Link to="/agents">Back to agents</Link></div>;
  if (!payload || !initial) return <div className="page"><Loading label="Loading the agent" /></div>;

  // The server's error: from the last Create, else from the dry run. One with a field goes next to it.
  const serverError = apply.error ?? dry.error;
  const errorField = serverError ? agentFieldOf(serverError.message) : undefined;
  const errors: AgentErrors = { ...checks, ...(view === "form" ? invalid : {}), ...(errorField ? { [errorField]: serverError!.message } : {}) };
  const general = serverError && !errorField ? serverError : undefined;
  // Save follows the dry run: an agent opened from an older version, or an archived one, can be
  // stored again with no edit; "unchanged" or an error keeps it off until the next edit.
  const canSave = !!current && validName(current) && !blocked && !needsBody && !apply.busy
    && !dry.checking && !!dry.result && dry.result.action !== "unchanged";

  const edited = () => apply.setError(undefined);
  const changeForm = (p: AgentPayload) => {
    setPayload(p);
    edited();
  };
  const changeFiles = (f: Record<string, string>) => {
    setFiles(f);
    edited();
  };

  const switchTo = (next: View) => {
    setSwitchError(undefined);
    if (next === "file") {
      if (JSON.stringify(payload) !== synced.current) {
        setFiles(agentFileMap(payload));
        synced.current = JSON.stringify(payload);
      }
    } else if (files) {
      const read = parseFiles(files, false);
      if (!read.payload) {
        setSwitchError(read.error);
        return;
      }
      if (JSON.stringify(read.payload) !== JSON.stringify(payload)) {
        setPayload(read.payload);
        setFormKey((k) => k + 1);
        setInvalid({});
      }
      synced.current = JSON.stringify(read.payload);
    }
    setView(next);
  };

  const save = async () => {
    if (!current || !canSave) return;
    const r = await apply.run(() => api.applyAgent(agentBody(current), false));
    if (r) {
      guard.allowNext();
      navigate(`/agents/${encodeURIComponent(r.id)}`);
    }
  };
  const reset = () => {
    setPayload(initial);
    setFiles(editing ? agentFileMap(initial) : undefined);
    synced.current = JSON.stringify(initial);
    setInvalid({});
    setFormKey((k) => k + 1);
    apply.setError(undefined);
  };

  const status = serverError && !dry.checking ? serverError.message : undefined;
  const title = editing ? <>Edit <span className="mono">{id}</span></> : "New agent";
  const saveLabel = apply.busy ? (editing ? "Saving…" : "Creating…") : editing ? "Save" : "Create agent";

  return (
    <div className="page page-form">
      <div className="crumbs"><Link to="/agents">Agents</Link> <span>/</span> {id && <><Link to={`/agents/${encodeURIComponent(id)}`}>{id}</Link> <span>/</span></>}</div>
      <PageHeader
        title={title}
        subtitle={editing
          ? <>Save stores a new version of the agent. The form and <span className="mono">agent.md</span> are two views of the same agent.{version ? ` Started from v${version}.` : ""}</>
          : <>Fill in a form, or start from a template or a file. Both make the same <span className="mono">agent.md</span> that <code>bobos apply</code> reads.</>}
        actions={
          <Segmented label="How to edit the agent" value={view} onChange={switchTo}
            options={editing
              ? [{ value: "form", label: "Form" }, { value: "file", label: "agent.md" }]
              : [{ value: "form", label: "Fill in a form" }, { value: "file", label: "Template or file" }]} />
        }
      />
      {switchError && <Notice tone="error"><div className="notice-text">The form cannot show this text: {switchError.message} Fix it here first.</div></Notice>}

      {view === "form" ? (
        <div className="form-layout">
          <AgentForm key={formKey} value={payload} onChange={changeForm} editing={editing} errors={errors}
            onInvalid={(f, r) => setInvalid((x) => ({ ...x, [f]: r }))} secretNames={(vault.data ?? []).map((s) => s.name)} onOpenFiles={() => switchTo("file")} />
          <AgentSummary value={payload} plan={dry.result} checking={dry.checking} editing={editing}
            problem={status ?? (needsBody && validName(payload) && !dry.checking ? "Write the instructions, or choose a start mode." : undefined)} />
        </div>
      ) : (
        <>
          {!editing && <StartFrom dirty={dirty} onPick={(f) => { changeFiles(f); synced.current = undefined; setSwitchError(undefined); }} />}
          {files && (
            <>
              {parsed.error && <Notice tone="error"><div className="notice-text mono">{parsed.error.message}</div></Notice>}
              {Object.values(checks).map((c) => <Notice key={c} tone="error"><div className="notice-text">{c}</div></Notice>)}
              {editing && parsed.payload && parsed.payload.manifest.name !== id && (
                <Notice tone="warning">The name in agent.md is <span className="mono">{String(parsed.payload.manifest.name)}</span>. Save creates or updates that agent, not <span className="mono">{id}</span>.</Notice>
              )}
              <FilePlan checking={dry.checking} plan={dry.result} error={serverError} editing={editing} />
              <FileEditor files={files} onChange={changeFiles} />
            </>
          )}
        </>
      )}

      {general && view === "form" && <ErrorBox error={general} title={editing ? "The agent was not saved" : "The agent was not created"} />}
      <div className="form-actions">
        <Button onClick={() => (dirty ? setResetting(true) : reset())} disabled={!dirty || apply.busy}>Reset</Button>
        <span className="form-actions-gap" />
        <Button onClick={() => navigate(id ? `/agents/${encodeURIComponent(id)}` : "/agents")}>Cancel</Button>
        <Button variant="primary" onClick={save} disabled={!canSave}
          title={dry.result?.action === "unchanged" ? "Nothing to save: the agent has these settings." : undefined}>{saveLabel}</Button>
      </div>
      {resetting && (
        <Confirm title="Reset the agent?" confirmLabel="Reset" danger onClose={() => setResetting(false)} onConfirm={async () => reset()}>
          {editing ? "The form goes back to the stored version. Your edits are lost." : "The form goes back to empty. What you filled in is lost."}
        </Confirm>
      )}
      {guard.dialog}
    </div>
  );
}

/** The dry run's answer above the File view. */
function FilePlan({ checking, plan, error, editing }: { checking: boolean; plan?: ApplyResult; error?: Error; editing: boolean }) {
  if (error && !checking) return <ErrorBox error={error} title={editing ? "The agent cannot be saved" : "The agent cannot be created"} />;
  if (checking) return <div className="muted small" aria-live="polite">Checking with the server…</div>;
  if (!plan) return null;
  return (
    <Notice tone={plan.action === "unchanged" ? "info" : "success"}>
      <div>
        <strong>{planSentence(plan, editing)}</strong>
        {plan.action === "update" && plan.changes.length > 0 && <div className="plan-changes small">Changes: {plan.changes.join(", ")}</div>}
        {plan.warnings.map((w) => <div key={w} className="plan-warning">Warning: {w}</div>)}
      </div>
    </Notice>
  );
}

/** The starting points of a new agent: the examples, or files from this computer. */
function StartFrom({ dirty, onPick }: { dirty: boolean; onPick: (files: Record<string, string>) => void }) {
  const examples = useMemo(() => agentExamples(), []);
  const [asking, setAsking] = useState<{ label: string; files: Record<string, string> }>();
  const [error, setError] = useState<unknown>();
  const folder = useRef<HTMLInputElement>(null);
  useEffect(() => folder.current?.setAttribute("webkitdirectory", ""), []);
  const pick = (label: string, f: Record<string, string>) => (dirty ? setAsking({ label, files: f }) : onPick(f));
  const open = async (list: FileList | null) => {
    if (!list?.length) return;
    setError(undefined);
    try {
      const tree: FileTree = await fromInput(list);
      const agent = loadPicked(tree).find((d) => d.kind === "agent");
      if (!agent || agent.kind !== "agent") throw new Error("No agent.md in these files. To apply environments or several agents, use Apply from files.");
      const text = new Tree(tree).readText(agent.manifestPath, agent.manifestPath);
      pick(agent.manifestPath, { [MANIFEST]: text, ...agent.payload.files });
    } catch (e) {
      setError(e);
    }
  };
  return (
    <div className="start-from">
      <div className="start-from-title">Start from a template</div>
      <div className="template-grid">
        {examples.map((x) => (
          <button key={x.id} type="button" className="template-card" onClick={() => pick(x.id, x.files)}>
            <span className="template-name mono">{x.id}</span>
            <span className="template-desc">{x.description}</span>
            <span className="template-meta muted small">{Object.keys(x.files).length === 1 ? "agent.md" : `agent.md and ${Object.keys(x.files).length - 1} files`}</span>
          </button>
        ))}
      </div>
      <div className="start-from-files">
        <span className="muted">Or open your own:</span>
        <label className="btn btn-secondary btn-small">
          An agent.md file
          <input type="file" multiple accept=".md" hidden onChange={async (e) => { await open(e.target.files); e.target.value = ""; }} />
        </label>
        <Button small onClick={() => folder.current?.click()}>An agent folder</Button>
        <input ref={folder} type="file" multiple hidden onChange={async (e) => { await open(e.target.files); e.target.value = ""; }} />
      </div>
      <ErrorBox error={error} title="These files cannot be opened" />
      {asking && (
        <Confirm title={`Start from ${asking.label}?`} confirmLabel="Replace" danger onClose={() => setAsking(undefined)}
          onConfirm={async () => onPick(asking.files)}>
          The agent you started is replaced, and your edits are lost.
        </Confirm>
      )}
    </div>
  );
}

/** agent.md and each other file of the agent folder, as text tabs. */
function FileEditor({ files, onChange }: { files: Record<string, string>; onChange: (f: Record<string, string>) => void }) {
  const [current, setCurrent] = useState(MANIFEST);
  const [adding, setAdding] = useState(false);
  const [renaming, setRenaming] = useState<string>();
  const paths = [MANIFEST, ...Object.keys(files).filter((p) => p !== MANIFEST).sort()];
  const shown = files[current] !== undefined ? current : MANIFEST;
  const edit = (text: string) => onChange({ ...files, [shown]: text });
  return (
    <>
      <div className="editor">
        <div className="editor-tabs" role="tablist">
          {paths.map((p) => (
            <div key={p} className={`editor-tab${p === shown ? " active" : ""}`}>
              <button type="button" role="tab" aria-selected={p === shown} className="mono" onClick={() => setCurrent(p)}>{p}</button>
              {p !== MANIFEST && (
                <button type="button" className="icon-btn" aria-label={`Rename ${p}`} title="Rename this file" onClick={() => setRenaming(p)}>
                  <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden><path d="M11 2.5l2.5 2.5L6 12.5H3.5V10z" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" /></svg>
                </button>
              )}
              {p !== MANIFEST && (
                <button type="button" className="icon-btn" aria-label={`Remove ${p}`} title="Remove this file" onClick={() => {
                  const { [p]: _gone, ...rest } = files;
                  void _gone;
                  onChange(rest);
                  if (shown === p) setCurrent(MANIFEST);
                }}>×</button>
              )}
            </div>
          ))}
          <button type="button" className="editor-add" onClick={() => setAdding(true)}>+ Add file</button>
        </div>
        <textarea
          className="editor-text mono"
          value={files[shown] ?? ""}
          onChange={(e) => edit(e.target.value)}
          spellCheck={false}
          aria-label={`Text of ${shown}`}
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
              onChange(next);
              if (shown === renaming) setCurrent(p);
            }
            setRenaming(undefined);
          }}
        />
      )}
      {adding && (
        <AddFile
          existing={paths}
          onClose={() => setAdding(false)}
          onAdd={(p) => {
            onChange({ ...files, [p]: templateFor(p) });
            setCurrent(p);
            setAdding(false);
          }}
        />
      )}
    </>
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
