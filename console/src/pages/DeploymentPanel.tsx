import { useEffect, useMemo, useRef, useState } from "react";
import { useCaller } from "../components/Layout";
import { Button, Confirm, ErrorBox, Field, Notice, Select } from "../components/ui";
import { useUnsavedGuard } from "../components/UnsavedGuard";
import { MemoryAttach } from "../components/MemoryAttach";
import type { Deployment, DeploymentApplyResult } from "../lib/api";
import { contextError, CRON_PRESETS, deploymentBody, emptyForm, formatContext, formOf, isDirty, nameError, previewBody, timeZones, utcOffset, type DeploymentForm } from "../lib/deployment";
import { shortDateTime } from "../lib/format";
import { PUSH_RULES, type PushRule } from "../lib/git";
import { useAction, useApi, useAsync } from "../lib/hooks";

/** How long the form waits after the last edit before it asks the server for a preview. */
export const PREVIEW_DELAY_MS = 400;

type Preview = { result: DeploymentApplyResult; named: boolean } | { error: Error };

/** The parts of a deployment that an apply can change, as the panel names them. */
const CHANGE_LABELS: Record<string, string> = {
  description: "description", agent: "agent", agent_version: "agent version", environment: "environment",
  repository: "repository", message: "message", memory_stores: "memory stores", schedule: "schedule",
};

/**
 * The side panel that creates a deployment, or edits one (`editing`): a form for
 * `POST /v1/deployments/apply`. An edit applies the same name again, which updates the
 * deployment; there is no rename. A dry run of the form, a short time after each edit, shows
 * the next fire times, the server's error, and what the apply changes.
 */
export function DeploymentPanel({ editing, onClose, onSaved }: { editing?: Deployment; onClose: () => void; onSaved: (name: string) => void }) {
  const api = useApi();
  const caller = useCaller();
  const agents = useAsync(() => api.agents(), []);
  const envs = useAsync(() => api.environments(), []);
  const [initial] = useState<DeploymentForm>(() => (editing ? formOf(editing) : emptyForm()));
  const [f, setF] = useState<DeploymentForm>(initial);
  const set = <K extends keyof DeploymentForm>(k: K, v: DeploymentForm[K]) => setF((p) => ({ ...p, [k]: v }));
  const [advanced, setAdvanced] = useState(false);
  const [asking, setAsking] = useState(false);
  const action = useAction();

  // The agents to choose from; an edit also keeps its own agent in the list.
  const live = (agents.data ?? []).filter((a) => !a.archived || a.id === initial.agent);
  const chosen = f.agent || live[0]?.id || "";
  const form = { ...f, agent: chosen };
  const latest = live.find((a) => a.id === chosen)?.version;
  const versions = useAsync(() => (chosen ? api.agentVersions(chosen) : Promise.resolve([])), [chosen]);
  const zones = useMemo(() => timeZones(f.timezone).map((z) => ({ value: z, label: `${z}  ${utcOffset(z)}` })), []); // the list of the zones at first render

  // The preview: a dry run of the form. A late answer to an older form is dropped.
  const [preview, setPreview] = useState<Preview>();
  const seq = useRef(0);
  const previewKey = chosen ? JSON.stringify(previewBody(form)) : "";
  useEffect(() => {
    const id = ++seq.current;
    setPreview(undefined);
    if (!previewKey) return;
    const { body, named } = JSON.parse(previewKey) as ReturnType<typeof previewBody>;
    const timer = setTimeout(() => {
      api.applyDeployment(body, true).then(
        (result) => id === seq.current && setPreview({ result, named }),
        (e: unknown) => id === seq.current && setPreview({ error: e instanceof Error ? e : new Error(String(e)) }),
      );
    }, PREVIEW_DELAY_MS);
    return () => clearTimeout(timer);
  }, [previewKey, api]);

  const dirty = editing ? JSON.stringify(f) !== JSON.stringify(initial) : isDirty(f);
  const guard = useUnsavedGuard(dirty, editing ? "the edits to the deployment" : "the new deployment");
  // Close, or ask first when the form has edits. Escape does the same, unless a menu or a
  // dialog is open: they close themselves first.
  const close = () => (dirty ? setAsking(true) : onClose());
  const closeRef = useRef(close);
  closeRef.current = close;
  const body = useRef<HTMLDivElement>(null);
  useEffect(() => {
    body.current?.querySelector<HTMLElement>("input:not([readonly])")?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !e.defaultPrevented && !document.querySelector(".modal-backdrop")) closeRef.current();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  const badName = nameError(f.name.trim());
  const badContext = contextError(f.context);
  const canCreate = !action.busy && !!f.name.trim() && !badName && !!chosen && !!f.message.trim() && !badContext && (!editing || dirty);
  const creating = useRef(false);
  const create = async () => {
    if (creating.current || !canCreate) return;
    creating.current = true;
    const r = await action.run(() => api.applyDeployment(deploymentBody(form), false));
    creating.current = false;
    if (r) onSaved(r.name);
  };

  // The name is the user's and the dry run did not create: the apply updates that deployment.
  const taken = preview && "result" in preview && preview.named && preview.result.action !== "create" ? preview.result : undefined;
  // A blank message went to the preview as a stand-in, so a change of the message is not known yet.
  // The owner is told apart, below.
  const changes = (taken?.changes ?? []).filter((c) => (c !== "message" || f.message.trim()) && c !== "owner").map((c) => CHANGE_LABELS[c] ?? c);
  const title = editing ? "Edit deployment" : "New deployment";

  return (
    <aside className="side-panel" role="dialog" aria-label={title}>
      <div className="side-panel-head">
        <h2>{title}</h2>
        <button type="button" className="icon-btn" aria-label="Close" onClick={close}>×</button>
      </div>
      <div className="side-panel-body" ref={body}>
        <Field label="Name" hint={editing ? "A deployment cannot be renamed." : badName && <span className="error-text">{badName}</span>}>
          <input value={f.name} onChange={(e) => set("name", e.target.value)} placeholder="Enter deployment name" spellCheck={false} readOnly={!!editing} />
        </Field>
        {editing && editing.owner.id !== caller.member.id && (
          <Notice tone="warning">
            <div>You will become the owner of this deployment, in place of {editing.owner.name}: its runs will start as you, use your secrets and count as your cost.</div>
          </Notice>
        )}
        {editing && dirty && taken && (
          <div className="schedule-preview muted" aria-live="polite">
            {taken.action === "unchanged" ? "Save changes nothing." : `Save changes: ${changes.join(", ") || "the owner"}.`}
          </div>
        )}
        {!editing && taken && (
          <Notice tone="warning">
            <div>
              A deployment named <code>{taken.name}</code> already exists.{" "}
              {taken.action === "unchanged" ? "It has these settings, so Create changes nothing."
                : !changes.length ? "Create updates it."
                : <>Create updates it: {changes.join(", ")}{taken.changes.includes("owner") ? ", and you become its owner" : ""}.</>}
            </div>
          </Notice>
        )}

        <div className="field-group">
          <Field label="Cron expression" hint="Format: minute hour day month weekday">
            <input className="mono" value={f.cron} onChange={(e) => set("cron", e.target.value)} placeholder="e.g., 0 * * * * (every hour)" spellCheck={false} />
          </Field>
          <div className="preset-row">
            {CRON_PRESETS.map((p) => (
              <button key={p.cron} type="button" className={`preset${f.cron.trim() === p.cron ? " preset-on" : ""}`} onClick={() => set("cron", p.cron)} title={p.cron}>
                {p.label}
              </button>
            ))}
          </div>
          {chosen && <SchedulePreview cron={!!f.cron.trim()} preview={preview} />}
        </div>

        <div className="field-group">
          <span className="field-label">Target</span>
          <div className="field-pair">
            <Field label="Agent">
              <Select value={chosen} onChange={(v) => setF((p) => ({ ...p, agent: v, agentVersion: "" }))} placeholder="No agent"
                options={live.map((a) => ({ value: a.id, label: a.id }))} />
            </Field>
            <Field label="Environment">
              <Select value={f.environment} onChange={(v) => set("environment", v)}
                options={(envs.data ?? [{ name: "default", status: "ready" as const }]).filter((e) => !("archived" in e && e.archived)).map((e) => (
                  { value: e.name, label: `${e.name}${e.status !== "ready" ? ` (${e.status})` : ""}` }
                ))} />
            </Field>
          </div>
          {agents.data && !live.length && <span className="field-hint">There is no agent yet. Apply one first.</span>}
        </div>

        <Field label="Message" hint="The first message of each session that the deployment starts.">
          <textarea rows={5} value={f.message} onChange={(e) => set("message", e.target.value)} placeholder="What should Bob do on each run?" />
        </Field>

        <div className="field">
          <div className="field-label-row">
            <label className="field-label" htmlFor="deployment-context">Context (optional)</label>
            <button type="button" className="link-btn" onClick={() => set("context", formatContext(f.context))}
              disabled={!f.context.trim() || !!badContext}>Format</button>
          </div>
          <textarea id="deployment-context" className="mono" rows={4} value={f.context} onChange={(e) => set("context", e.target.value)}
            placeholder={'{"key": "value"}'} spellCheck={false} aria-invalid={!!badContext} />
          {badContext
            ? <span className="field-hint error-text" role="alert">{badContext}</span>
            : <span className="field-hint">Added to each run's first message as JSON.</span>}
        </div>

        <MemoryAttach value={f.memoryStores} onChange={(v) => set("memoryStores", v)} label="Memory stores (optional)" />

        <Field label="Description (optional)">
          <textarea rows={2} value={f.description} onChange={(e) => set("description", e.target.value)} placeholder="What the deployment is for" />
        </Field>

        <Field label="Timezone">
          <Select value={f.timezone} onChange={(v) => set("timezone", v)} options={zones} />
        </Field>

        <div className="advanced">
          <button type="button" className="disclosure" aria-expanded={advanced} onClick={() => setAdvanced((a) => !a)}>
            <svg className="disclosure-chevron" viewBox="0 0 16 16" aria-hidden><path d="M6 4l4 4-4 4" /></svg>
            Advanced configuration
          </button>
          {advanced && (
            <div className="advanced-body">
              <Field label="Agent version" hint="Latest moves to the newest version each time the deployment is applied.">
                <Select value={f.agentVersion} onChange={(v) => set("agentVersion", v)}
                  options={[{ value: "", label: latest ? `Latest (v${latest})` : "Latest" },
                    ...[...(versions.data ?? [])].reverse().map((v) => ({ value: String(v.version), label: `v${v.version}` }))]} />
              </Field>
              <Field label="Repository URL" hint="Optional. Each session clones it.">
                <input value={f.repo} onChange={(e) => set("repo", e.target.value)} placeholder="https://github.com/acme/shop-api" spellCheck={false} />
              </Field>
              <Field label="Branch or ref" hint="Optional.">
                <input value={f.ref} onChange={(e) => set("ref", e.target.value)} placeholder="main" spellCheck={false} disabled={!f.repo.trim()} />
              </Field>
              <Field label="Push" hint={PUSH_RULES.find((r) => r.id === f.push)?.sentence}>
                <Select<PushRule> value={f.push} onChange={(v) => set("push", v)} disabled={!f.repo.trim()}
                  options={PUSH_RULES.map((r) => ({ value: r.id, label: r.label }))} />
              </Field>
            </div>
          )}
        </div>
        <ErrorBox error={action.error} title={editing ? "The deployment was not saved" : "The deployment was not created"} />
      </div>
      <div className="side-panel-foot">
        <Button onClick={close}>Cancel</Button>
        <Button variant="primary" onClick={create} disabled={!canCreate}>{editing ? (action.busy ? "Saving…" : "Save") : action.busy ? "Creating…" : "Create"}</Button>
      </div>
      {asking && (
        <Confirm title={editing ? "Discard the edits?" : "Discard the new deployment?"} confirmLabel="Discard" danger onClose={() => setAsking(false)}
          onConfirm={async () => onClose()}>
          The form has edits. If you close it, they are lost.
        </Confirm>
      )}
      {guard.dialog}
    </aside>
  );
}

/**
 * The next three fire times, "No schedule" for an empty cron, or the server's reason why the
 * form cannot apply.
 */
function SchedulePreview({ cron, preview }: { cron: boolean; preview?: Preview }) {
  if (preview && "error" in preview) return <div className="schedule-preview error-text" role="alert">{preview.error.message}</div>;
  if (cron && !preview) return <div className="schedule-preview muted" aria-live="polite">Checking the schedule…</div>;
  const times = cron ? (preview?.result.upcoming_runs_at ?? []).slice(0, 3) : [];
  return (
    <div className="schedule-preview" aria-live="polite">
      {!cron && <div className="muted">No schedule: the deployment runs only when it is started, for example with Run now.</div>}
      {times.length > 0 && <div className="muted">Next runs: {times.map(shortDateTime).join(" · ")}</div>}
      {preview?.result.warnings.map((w) => <div key={w} className="warning-text">{w}</div>)}
    </div>
  );
}
