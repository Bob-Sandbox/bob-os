import { useEffect, useMemo, useRef, useState } from "react";
import { Button, Confirm, ErrorBox, Field, Notice, Select } from "../components/ui";
import { useUnsavedGuard } from "../components/UnsavedGuard";
import type { DeploymentApplyResult } from "../lib/api";
import { CRON_PRESETS, deploymentBody, emptyForm, isDirty, nameError, previewBody, timeZones, utcOffset, type DeploymentForm } from "../lib/deployment";
import { shortDateTime } from "../lib/format";
import { PUSH_RULES, type PushRule } from "../lib/git";
import { useAction, useApi, useAsync } from "../lib/hooks";

/** How long the form waits after the last edit before it asks the server for a preview. */
export const PREVIEW_DELAY_MS = 400;

type Preview = { result: DeploymentApplyResult; named: boolean } | { error: Error };

/**
 * The side panel that creates a deployment: a form for `POST /v1/deployments/apply`. A dry run
 * of the form, a short time after each edit, shows the next fire times, the server's error,
 * and whether the name is taken (then Create updates that deployment).
 */
export function NewDeploymentPanel({ onClose, onCreated }: { onClose: () => void; onCreated: (name: string) => void }) {
  const api = useApi();
  const agents = useAsync(() => api.agents(), []);
  const envs = useAsync(() => api.environments(), []);
  const [f, setF] = useState<DeploymentForm>(() => emptyForm());
  const set = <K extends keyof DeploymentForm>(k: K, v: DeploymentForm[K]) => setF((p) => ({ ...p, [k]: v }));
  const [advanced, setAdvanced] = useState(false);
  const [asking, setAsking] = useState(false);
  const action = useAction();

  const live = (agents.data ?? []).filter((a) => !a.archived);
  const chosen = f.agent || live[0]?.id || "";
  const form = { ...f, agent: chosen };
  const latest = live.find((a) => a.id === chosen)?.version;
  const versions = useAsync(() => (chosen ? api.agentVersions(chosen) : Promise.resolve([])), [chosen]);
  const zones = useMemo(() => timeZones(f.timezone).map((z) => ({ value: z, label: `${z}  ${utcOffset(z)}` })), []); // the list of the zones at first render

  // The preview: a dry run of the form. A late answer to an older form is dropped.
  const [preview, setPreview] = useState<Preview>();
  const seq = useRef(0);
  const previewKey = form.cron.trim() && chosen ? JSON.stringify(previewBody(form)) : "";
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

  const dirty = isDirty(f);
  const guard = useUnsavedGuard(dirty, "the new deployment");
  // Close, or ask first when the form has edits. Escape does the same, unless a menu or a
  // dialog is open: they close themselves first.
  const close = () => (dirty ? setAsking(true) : onClose());
  const closeRef = useRef(close);
  closeRef.current = close;
  const body = useRef<HTMLDivElement>(null);
  useEffect(() => {
    body.current?.querySelector<HTMLElement>("input")?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !e.defaultPrevented && !document.querySelector(".modal-backdrop")) closeRef.current();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  const badName = nameError(f.name.trim());
  const canCreate = !action.busy && !!f.name.trim() && !badName && !!f.cron.trim() && !!chosen && !!f.message.trim();
  const creating = useRef(false);
  const create = async () => {
    if (creating.current || !canCreate) return;
    creating.current = true;
    const r = await action.run(() => api.applyDeployment(deploymentBody(form), false));
    creating.current = false;
    if (r) onCreated(r.name);
  };

  // The name is the user's and the dry run did not create: Create updates that deployment.
  const taken = preview && "result" in preview && preview.named && preview.result.action !== "create" ? preview.result : undefined;
  // A blank message went to the preview as a stand-in, so a change of the message is not known yet.
  const changes = (taken?.changes ?? []).filter((c) => c !== "message" || f.message.trim());

  return (
    <aside className="side-panel" role="dialog" aria-label="New deployment">
      <div className="side-panel-head">
        <h2>New deployment</h2>
        <button type="button" className="icon-btn" aria-label="Close" onClick={close}>×</button>
      </div>
      <div className="side-panel-body" ref={body}>
        <Field label="Name" hint={badName && <span className="error-text">{badName}</span>}>
          <input value={f.name} onChange={(e) => set("name", e.target.value)} placeholder="Enter deployment name" spellCheck={false} />
        </Field>
        {taken && (
          <Notice tone="warning">
            <div>
              A deployment named <code>{taken.name}</code> already exists.{" "}
              {taken.action === "unchanged" ? "It has these settings, so Create changes nothing."
                : !changes.length ? "Create updates it."
                : <>Create updates it: {changes.join(", ")}{changes.includes("owner") ? ", and you become its owner" : ""}.</>}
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
          <SchedulePreview cron={!!f.cron.trim() && !!chosen} preview={preview} />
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
        <ErrorBox error={action.error} title="The deployment was not created" />
      </div>
      <div className="side-panel-foot">
        <Button onClick={close}>Cancel</Button>
        <Button variant="primary" onClick={create} disabled={!canCreate}>{action.busy ? "Creating…" : "Create"}</Button>
      </div>
      {asking && (
        <Confirm title="Discard the new deployment?" confirmLabel="Discard" danger onClose={() => setAsking(false)}
          onConfirm={async () => onClose()}>
          The form has edits. If you close it, they are lost.
        </Confirm>
      )}
      {guard.dialog}
    </aside>
  );
}

/** The next three fire times, or the server's reason why the form cannot apply. */
function SchedulePreview({ cron, preview }: { cron: boolean; preview?: Preview }) {
  if (!cron) return null;
  if (!preview) return <div className="schedule-preview muted" aria-live="polite">Checking the schedule…</div>;
  if ("error" in preview) return <div className="schedule-preview error-text" role="alert">{preview.error.message}</div>;
  const times = (preview.result.upcoming_runs_at ?? []).slice(0, 3);
  return (
    <div className="schedule-preview" aria-live="polite">
      {times.length > 0 && <div className="muted">Next runs: {times.map(shortDateTime).join(" · ")}</div>}
      {preview.result.warnings.map((w) => <div key={w} className="warning-text">{w}</div>)}
    </div>
  );
}
