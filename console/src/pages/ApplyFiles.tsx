import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { Badge, Button, ErrorBox, Json, Notice, PageHeader } from "../components/ui";
import type { Api, Environment } from "../lib/api";
import { countChanges, loadPicked, looseFiles, pickedRoot, planLine, type FileTree, type LoadedDefinition, type PlanItem } from "../lib/folder";
import { useApi } from "../lib/hooks";

type Result = { action: string; changes?: string[]; version?: number; warnings?: string[]; status?: string; id?: string; name?: string };
type Item = PlanItem & { result: Result };

const sourceOf = (d: LoadedDefinition) => (d.kind === "agent" ? d.manifestPath : d.path);

async function applyOne(api: Api, def: LoadedDefinition, dryRun: boolean): Promise<Item> {
  let result: Result;
  try {
    result = def.kind === "agent" ? await api.applyAgent(def.payload, dryRun) : await api.applyEnvironment(def.payload, dryRun);
  } catch (err) {
    (err as Error).message = `${def.kind} ${def.name} (${sourceOf(def)}): ${(err as Error).message}`;
    throw err;
  }
  return { kind: def.kind, name: def.name, action: result.action, changes: result.changes, version: result.version, warnings: result.warnings, status: result.status, result };
}

// -- reading what the user picks or drops -------------------------------------------

export async function fromInput(list: FileList): Promise<FileTree> {
  const out: FileTree = new Map();
  for (const f of Array.from(list)) {
    const path = (f as File & { webkitRelativePath?: string }).webkitRelativePath || f.name;
    out.set(path, new Uint8Array(await f.arrayBuffer()));
  }
  return out;
}

type Entry = { isFile: boolean; isDirectory: boolean; name: string; fullPath: string };
type FileEntry = Entry & { file: (ok: (f: File) => void, fail: (e: unknown) => void) => void };
type DirEntry = Entry & { createReader: () => { readEntries: (ok: (e: Entry[]) => void, fail: (e: unknown) => void) => void } };

async function walk(entry: Entry, out: FileTree): Promise<void> {
  if (entry.isFile) {
    const file = await new Promise<File>((ok, fail) => (entry as FileEntry).file(ok, fail));
    out.set(entry.fullPath.replace(/^\//, ""), new Uint8Array(await file.arrayBuffer()));
    return;
  }
  if (entry.isDirectory) {
    const reader = (entry as DirEntry).createReader();
    for (;;) {
      const batch = await new Promise<Entry[]>((ok, fail) => reader.readEntries(ok, fail));
      if (!batch.length) break;
      for (const e of batch) await walk(e, out);
    }
  }
}

async function fromDrop(dt: DataTransfer): Promise<FileTree> {
  const out: FileTree = new Map();
  const entries: Entry[] = [];
  for (const item of Array.from(dt.items)) {
    const e = item.webkitGetAsEntry?.() as unknown as Entry | null;
    if (e) entries.push(e);
  }
  if (entries.length) {
    for (const e of entries) await walk(e, out);
    return out;
  }
  for (const f of Array.from(dt.files)) out.set(f.name, new Uint8Array(await f.arrayBuffer()));
  return out;
}

// -- the page ---------------------------------------------------------------------

/** `bobos apply <path>`: pick or drop files, see one plan, apply it, and wait for environment builds. */
export function ApplyFiles() {
  const api = useApi();
  const [picked, setPicked] = useState<{ label: string; count: number }>();
  const [defs, setDefs] = useState<LoadedDefinition[]>();
  const [loadError, setLoadError] = useState<unknown>();
  const [plan, setPlan] = useState<Item[]>();
  const [planError, setPlanError] = useState<unknown>();
  const [applied, setApplied] = useState<Item[]>();
  const [applyError, setApplyError] = useState<unknown>();
  const [busy, setBusy] = useState(false);
  const [wait, setWait] = useState(true);
  const [waiting, setWaiting] = useState<string[]>();
  const [drag, setDrag] = useState(false);
  const folderInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    folderInput.current?.setAttribute("webkitdirectory", "");
  }, []);

  const reset = () => {
    setDefs(undefined); setLoadError(undefined); setPlan(undefined); setPlanError(undefined);
    setApplied(undefined); setApplyError(undefined); setWaiting(undefined);
  };

  const load = async (files: FileTree) => {
    reset();
    const root = pickedRoot(files);
    setPicked({ label: root || (looseFiles(files) ? "the selected files" : "the dropped files"), count: files.size });
    let found: LoadedDefinition[];
    try {
      found = loadPicked(files);
    } catch (e) {
      setLoadError(e);
      return;
    }
    setDefs(found);
    setBusy(true);
    try {
      const items: Item[] = [];
      for (const d of found) items.push(await applyOne(api, d, true));
      setPlan(items);
    } catch (e) {
      setPlanError(e);
    } finally {
      setBusy(false);
    }
  };

  const run = async () => {
    if (!defs || !plan) return;
    setBusy(true);
    setApplyError(undefined);
    const done: Item[] = [];
    try {
      for (const [i, def] of defs.entries()) {
        if (plan[i].action === "unchanged") continue;
        done.push(await applyOne(api, def, false));
        setApplied([...done]);
      }
      setApplied(done);
      const envs = defs.filter((d) => d.kind === "environment").map((d) => d.name);
      if (wait && envs.length) setWaiting(envs);
    } catch (e) {
      setApplyError(e);
    } finally {
      setBusy(false);
    }
  };

  const changes = plan ? countChanges(plan) : 0;
  return (
    <div className="page">
      <PageHeader
        title="Apply from files"
        subtitle={<>The same as <code>bobos apply &lt;path&gt;</code>: pick an agent folder, an <span className="mono">agent.md</span>, an environment <span className="mono">.yaml</span>, or a project folder. The console reads the files in your browser, shows the plan, and applies it when you say so.</>}
      />
      <div
        className={`dropzone${drag ? " dropzone-active" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={() => setDrag(false)}
        onDrop={async (e) => { e.preventDefault(); setDrag(false); await load(await fromDrop(e.dataTransfer)); }}
      >
        <div className="dropzone-title">Drop a folder or files here</div>
        <div className="dropzone-actions">
          <Button onClick={() => folderInput.current?.click()}>Choose a folder</Button>
          <label className="btn btn-secondary">
            Choose files
            <input type="file" multiple accept=".md,.yaml,.yml" hidden onChange={async (e) => { if (e.target.files?.length) await load(await fromInput(e.target.files)); e.target.value = ""; }} />
          </label>
          <input ref={folderInput} type="file" multiple hidden onChange={async (e) => { if (e.target.files?.length) await load(await fromInput(e.target.files)); e.target.value = ""; }} />
        </div>
        <div className="muted small">
          A project folder holds <span className="mono">environments/*.yaml</span>, <span className="mono">agents/&lt;name&gt;/agent.md</span> and <span className="mono">&lt;name&gt;/agent.md</span>. Only text files; at most 700 KB per definition.
        </div>
      </div>

      {picked && <div className="muted small">Read {picked.count} file{picked.count === 1 ? "" : "s"} from <span className="mono">{picked.label}</span>.</div>}
      <ErrorBox error={loadError} title="These files cannot be applied" />
      <ErrorBox error={planError} title="The plan failed" />
      {busy && !plan && <div className="muted">Checking the plan…</div>}

      {plan && (
        <div className="card">
          <div className="card-title">Plan</div>
          <ul className="plan-lines mono">
            {plan.map((p) => (
              <li key={`${p.kind}:${p.name}`} className={`plan-line plan-${p.action}`}>
                {planLine(p)}
                {p.warnings?.map((w) => <div key={w} className="plan-warning">warning: {w}</div>)}
              </li>
            ))}
          </ul>
          {changes === 0 ? <div className="muted">Nothing to change.</div> : !applied && (
            <div className="apply-actions">
              {defs?.some((d) => d.kind === "environment") && (
                <label className="check"><input type="checkbox" checked={wait} onChange={(e) => setWait(e.target.checked)} /><span>Wait until every environment image is built (<code>--wait</code>)</span></label>
              )}
              <Button variant="primary" onClick={run} disabled={busy}>{busy ? "Applying…" : `Apply ${changes} change${changes === 1 ? "" : "s"}`}</Button>
              <Button onClick={reset} disabled={busy}>Cancel</Button>
            </div>
          )}
          {changes === 0 && defs?.some((d) => d.kind === "environment") && !waiting && (
            <Button small onClick={() => setWaiting(defs.filter((d) => d.kind === "environment").map((d) => d.name))}>Wait for the environments</Button>
          )}
          <details className="raw">
            <summary>Raw JSON of the requests and the plan</summary>
            <Json value={{ requests: defs?.map((d) => ({ kind: d.kind, source: sourceOf(d), body: d.payload })), plan: plan.map(({ result, ...p }) => (void result, p)) }} />
          </details>
        </div>
      )}
      <ErrorBox error={applyError} title="Apply stopped" />
      {applied && (
        <div className="card">
          <div className="card-title">Applied</div>
          {applied.length === 0 && <div className="muted">Nothing was applied.</div>}
          <ul className="plain-list">
            {applied.map((a) => (
              <li key={`${a.kind}:${a.name}`}>
                {a.action === "create" ? "Created" : a.action === "update" ? "Updated" : "Applied"} {a.kind}{" "}
                <Link className="mono" to={a.kind === "agent" ? `/agents/${encodeURIComponent(a.name)}` : `/environments/${encodeURIComponent(a.name)}`}>{a.name}</Link>
                {a.kind === "agent" && a.version !== undefined && ` version ${a.version}`}
                {a.status && a.status !== "ready" && <> <Badge tone="warning">{a.status}</Badge></>}
              </li>
            ))}
          </ul>
          {!waiting && applied.some((a) => a.kind === "environment" && a.status === "building") && (
            <Notice tone="warning">An environment is building its image. Sessions can use it when it is ready.</Notice>
          )}
        </div>
      )}
      {waiting && <WaitForEnvironments names={waiting} />}
    </div>
  );
}

/** `--wait`: follow each environment until it is ready or failed. */
function WaitForEnvironments({ names }: { names: string[] }) {
  const api = useApi();
  const [state, setState] = useState<Record<string, Environment | Error>>({});
  const [started] = useState(Date.now());
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    let live = true;
    const tick = async () => {
      const next: Record<string, Environment | Error> = {};
      for (const n of names) {
        try {
          next[n] = await api.environment(n);
        } catch (e) {
          next[n] = e as Error;
        }
      }
      if (!live) return;
      setState(next);
      setNow(Date.now());
      if (Object.values(next).some((e) => !(e instanceof Error) && e.status === "building")) setTimeout(tick, 3000);
    };
    tick();
    return () => {
      live = false;
    };
  }, [api, names]);
  return (
    <div className="card">
      <div className="card-title">Environment builds</div>
      {names.map((n) => {
        const e = state[n];
        if (!e) return <div key={n} className="muted">Checking {n}…</div>;
        if (e instanceof Error) return <ErrorBox key={n} error={e} title={`Cannot read ${n}`} />;
        return (
          <div key={n} className="sub-block">
            <div>
              environment <Link className="mono" to={`/environments/${encodeURIComponent(n)}`}>{n}</Link>{" "}
              {e.status === "ready" && <Badge tone="success">ready</Badge>}
              {e.status === "building" && <><Badge tone="warning">building</Badge> <span className="muted">{Math.round((now - started) / 1000)}s</span></>}
              {e.status === "failed" && <Badge tone="error">failed</Badge>}
            </div>
            {e.status === "failed" && (
              <>
                <div className="muted small">End of the build log:</div>
                <pre className="code-block code-error">{(e.build_log ?? "").trimEnd().split("\n").slice(-40).join("\n")}</pre>
              </>
            )}
          </div>
        );
      })}
    </div>
  );
}
