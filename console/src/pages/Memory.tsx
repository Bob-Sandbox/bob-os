import { ScrollTable } from "../components/ScrollTable";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { ActionMenu, type MenuItem } from "../components/ActionMenu";
import { useCaller } from "../components/Layout";
import { Badge, Button, Confirm, Empty, ErrorBox, Facts, Field, Json, Loading, Modal, Notice, PageHeader, RawJson, Select, Tabs, Token } from "../components/ui";
import { useUnsavedGuard } from "../components/UnsavedGuard";
import { Markdown } from "../components/views";
import { ApiError, type Memory, type MemoryEntry, type MemoryStore, type MemoryVersion } from "../lib/api";
import { ago, dateTime } from "../lib/format";
import { useAction, useApi, useAsync } from "../lib/hooks";
import {
  adminBlock, archiveBlock, buildTree, bytes, contentError, CREATED_FILTERS, explainMemoryError, filterStores, MAX_DESCRIPTION,
  memoryPathError, parentFolders, storeNameError, utf8Bytes, type CreatedFilter, type StatusFilter, type TreeNode,
} from "../lib/memory";

const STATUSES: { id: StatusFilter; label: string }[] = [
  { id: "active", label: "Status: Active" },
  { id: "archived", label: "Status: Archived" },
  { id: "all", label: "Status: All" },
];

const storeLink = (name: string) => `/memory/${encodeURIComponent(name)}`;

/** Two buttons that switch between two views, such as Rendered and API. */
function Toggle<T extends string>({ value, onChange, options, label }: { value: T; onChange: (v: T) => void; options: { id: T; label: string }[]; label: string }) {
  return (
    <div className="seg" role="group" aria-label={label}>
      {options.map((o) => (
        <button key={o.id} type="button" className={`seg-btn${o.id === value ? " seg-on" : ""}`} aria-pressed={o.id === value} onClick={() => onChange(o.id)}>{o.label}</button>
      ))}
    </div>
  );
}

/** Archive and delete of a store, with their confirmations. */
function useStoreActions(onDone: (what: "archive" | "delete", store: MemoryStore) => void) {
  const api = useApi();
  const caller = useCaller();
  const [confirm, setConfirm] = useState<{ what: "archive" | "delete"; store: MemoryStore }>();
  const items = (s: MemoryStore, open?: () => void): MenuItem[] => [
    ...(open ? [{ label: "Open", onSelect: open }] : []),
    { label: "Archive", onSelect: () => setConfirm({ what: "archive", store: s }), disabled: archiveBlock(caller, s) },
    { label: "Delete", danger: true, onSelect: () => setConfirm({ what: "delete", store: s }), disabled: adminBlock(caller, "delete a memory store") },
  ];
  const dialog = confirm && (confirm.what === "archive" ? (
    <Confirm title={`Archive ${confirm.store.name}`} confirmLabel="Archive" danger onClose={() => setConfirm(undefined)}
      onConfirm={async () => { onDone("archive", await api.archiveMemoryStore(confirm.store.name)); }}>
      An archived store is read only, and new sessions and deployments cannot attach it. Sessions that have it attached get it read only. Its memories and versions stay readable. It cannot be unarchived.
    </Confirm>
  ) : (
    <Confirm title={`Delete ${confirm.store.name}`} confirmLabel="Delete" danger onClose={() => setConfirm(undefined)}
      onConfirm={async () => {
        try {
          await api.deleteMemoryStore(confirm.store.name);
        } catch (e) {
          throw explainMemoryError(e);
        }
        onDone("delete", confirm.store);
      }}>
      Deleting removes the store, its {confirm.store.memories} {confirm.store.memories === 1 ? "memory" : "memories"} and all their versions for good. It cannot be undone. A store that a running or idle session has attached cannot be deleted.
    </Confirm>
  ));
  return { items, dialog };
}

// -- the list --------------------------------------------------------------------------------

export function MemoryStores() {
  const api = useApi();
  const navigate = useNavigate();
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState<StatusFilter>("active");
  const [created, setCreated] = useState<CreatedFilter>("all");
  const [creating, setCreating] = useState(false);
  const [selected, setSelected] = useState<string>();
  const withArchived = status !== "active";
  const stores = useAsync(() => api.memoryStores(withArchived), [withArchived], { pollMs: 10000 });
  const rows = filterStores(stores.data ?? [], { query, status, created });
  const open = (s: MemoryStore) => navigate(storeLink(s.name));
  const panel = stores.data?.find((s) => s.name === selected);
  const actions = useStoreActions((what) => {
    if (what === "delete") setSelected(undefined);
    stores.reload();
  });
  const filtered = !!query.trim() || status !== "active" || created !== "all";

  return (
    <div className="page page-fill">
      <PageHeader
        title="Memory stores"
        subtitle="Store and search what Bob agents remember"
        actions={<Button variant="primary" onClick={() => setCreating(true)}>Create memory store</Button>}
      />
      <div className="toolbar">
        <input className="memory-search" type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search by name or exact ID" aria-label="Search by name or exact ID" spellCheck={false} />
        <Select<CreatedFilter> value={created} onChange={setCreated} aria-label="Created"
          options={CREATED_FILTERS.map((c) => ({ value: c.id, label: `Created: ${c.label}` }))} />
        <Select<StatusFilter> value={status} onChange={setStatus} aria-label="Status"
          options={STATUSES.map((s) => ({ value: s.id, label: s.label }))} />
      </div>
      <ErrorBox error={stores.error} title="Cannot load the memory stores" onRetry={stores.reload} />
      <div className={`split${panel ? " split-open" : ""}`}>
        <div className="split-main">
          {stores.loading ? <Loading label="Loading memory stores" /> : rows.length ? (
            <ScrollTable
              label="Memory stores"
              id="memory-stores"
              pageKey={`${query}|${created}|${status}`}
              items={rows}
              className="table-compact memory-table"
              head={<tr><th>ID</th><th>Name</th><th className="num">Memories</th><th>Created</th><th aria-label="Actions" /></tr>}
              row={(s) => (
                    <tr key={s.name} className={`row-click${s.name === selected ? " row-editing" : ""}`} onClick={() => setSelected(s.name === selected ? undefined : s.name)}>
                      <td className="mono cell-clip" title={s.id ?? undefined}>{s.id}</td>
                      <td className="cell-clip">
                        <Link className="row-title mono" to={storeLink(s.name)} onClick={(e) => e.stopPropagation()}>{s.name}</Link>
                        {s.archived_at && <Badge>archived</Badge>}
                      </td>
                      <td className="num">{s.memories}</td>
                      <td className="muted" title={dateTime(s.created_at)}>{ago(s.created_at)}</td>
                      <td className="num"><ActionMenu label={`Actions for ${s.name}`} items={actions.items(s, () => open(s))} /></td>
                    </tr>
              )}
            />
          ) : !stores.error && (
            <Empty title={filtered ? "No memory stores match the filters" : "No memory stores yet"}>
              {filtered ? "Change the search or the filters to see more." : <>Create one here, or write a <code>memory/&lt;name&gt;.yaml</code> file and run <code>bobos apply</code>.</>}
            </Empty>
          )}
          {stores.data && <RawJson value={{ memory_stores: stores.data }} label={`bobos memory list${withArchived ? " --all" : ""}`} />}
        </div>
        {panel && <StorePanel key={panel.name} store={panel} menu={actions.items(panel)} onClose={() => setSelected(undefined)} />}
      </div>
      {creating && <CreateStoreDialog onClose={() => setCreating(false)} onCreated={(name) => navigate(storeLink(name))} />}
      {actions.dialog}
    </div>
  );
}

/** The side panel of a store in the list. */
function StorePanel({ store, menu, onClose }: { store: MemoryStore; menu: MenuItem[]; onClose: () => void }) {
  const [view, setView] = useState<"rendered" | "api">("rendered");
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !e.defaultPrevented && !document.querySelector(".modal-backdrop")) closeRef.current();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);
  return (
    <aside className="side-panel" role="dialog" aria-label={`Memory store ${store.name}`}>
      <div className="side-panel-head">
        <div className="memory-panel-kicker">Memory store <span className="mono muted">{store.id}</span></div>
        <button type="button" className="icon-btn" aria-label="Close" onClick={onClose}>×</button>
      </div>
      <div className="side-panel-body">
        <div className="memory-panel-title">
          <StoreIcon />
          <h2 className="mono">{store.name}</h2>
          {store.archived_at && <Badge>archived</Badge>}
          <span className="toolbar-spacer" />
          <Link className="btn btn-secondary btn-small" to={storeLink(store.name)}>Open ↗</Link>
          <ActionMenu label={`Actions for ${store.name}`} items={menu} />
        </div>
        {view === "rendered" ? (
          <>
            <Facts rows={[
              ["Created", <span title={dateTime(store.created_at)}>{ago(store.created_at)} by {store.created_by}</span>],
              ["Updated", <span title={dateTime(store.updated_at)}>{ago(store.updated_at)}</span>],
              ["Archived", store.archived_at ? <span title={dateTime(store.archived_at)}>{ago(store.archived_at)}</span> : undefined],
            ]} />
            <section className="memory-panel-section">
              <h3>Description</h3>
              {store.description ? <div className="pre-wrap">{store.description}</div> : <div className="muted">None</div>}
            </section>
            <section className="memory-panel-section">
              <h3>Contents <span className="tab-count">{store.memories}</span></h3>
              {store.memories ? <div>{store.memories} {store.memories === 1 ? "memory" : "memories"}, {bytes(store.bytes)}</div> : <div className="muted">Empty</div>}
            </section>
          </>
        ) : <Json value={store} />}
      </div>
      <div className="side-panel-foot">
        <Toggle value={view} onChange={setView} label="View" options={[{ id: "rendered", label: "Rendered" }, { id: "api", label: "API" }]} />
      </div>
    </aside>
  );
}

function StoreIcon() {
  return <svg className="memory-store-icon" viewBox="0 0 24 24" aria-hidden><ellipse cx="12" cy="6" rx="7" ry="3" /><path d="M5 6v12c0 1.7 3.1 3 7 3s7-1.3 7-3V6M5 12c0 1.7 3.1 3 7 3s7-1.3 7-3" /></svg>;
}

export function CreateStoreDialog({ onClose, onCreated }: { onClose: () => void; onCreated: (name: string) => void }) {
  const api = useApi();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const action = useAction();
  const badName = storeNameError(name);
  const ok = !!name && !badName && description.length <= MAX_DESCRIPTION && !action.busy;
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ok) return;
    const body = { name, ...(description.trim() ? { description: description.trim() } : {}) };
    const r = await action.run(async () => {
      // An apply of a name that exists updates that store: check first, so Create never changes another store.
      const dry = await api.applyMemoryStore(body, true);
      if (dry.action !== "create") throw new Error(`A memory store named ${name} already exists. Open it to change its description.`);
      return api.applyMemoryStore(body);
    });
    if (r) onCreated(r.store.name);
  };
  return (
    <Modal title="Create memory store" onClose={onClose} footer={
      <>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="primary" type="submit" form="new-memory-store" disabled={!ok}>{action.busy ? "Creating…" : "Create memory store"}</Button>
      </>
    }>
      <form id="new-memory-store" className="stack" onSubmit={submit}>
        <Field label="Name" hint={badName ? <span className="error-text">{badName}</span> : "Lowercase letters, digits and dashes."}>
          <input className="mono" value={name} onChange={(e) => setName(e.target.value.toLowerCase())} placeholder="team-notes" autoComplete="off" spellCheck={false} />
        </Field>
        <Field label="Description (optional)" hint="Bob sees the name and the description when the store is attached">
          <textarea rows={4} value={description} onChange={(e) => setDescription(e.target.value)} placeholder="What this store contains and how agents should use it" />
        </Field>
      </form>
      <ErrorBox error={action.error} title="The memory store was not created" />
    </Modal>
  );
}

// -- the store page --------------------------------------------------------------------------

export function MemoryStorePage() {
  const { name = "" } = useParams();
  const api = useApi();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const selected = params.get("path") ?? undefined;
  const historyOpen = params.get("view") === "history";
  const store = useAsync(() => api.memoryStore(name), [name], { pollMs: 10000 });
  const list = useAsync(() => api.memories(name), [name], { pollMs: 10000 });
  const [adding, setAdding] = useState(false);
  const actions = useStoreActions((what) => (what === "delete" ? navigate("/memory") : store.reload()));

  const select = (path?: string, view?: "history") => {
    const next = new URLSearchParams(params);
    if (path) next.set("path", path);
    else next.delete("path");
    if (view) next.set("view", view);
    else next.delete("view");
    setParams(next);
  };
  const reloadAll = () => {
    store.reload();
    list.reload();
  };

  if (store.error && !store.data) {
    return <div className="page"><ErrorBox error={store.error} title={`Cannot load the memory store ${name}`} onRetry={store.reload} /><Link to="/memory">Back to memory stores</Link></div>;
  }
  if (!store.data) return <div className="page"><Loading label="Loading the memory store" /></div>;
  const s = store.data;
  const archived = !!s.archived_at;
  const memories = (list.data ?? []).filter((m) => m.type !== "prefix");

  return (
    <div className="page page-memory">
      <div className="crumbs"><Link to="/memory">Memory stores</Link> <span>/</span> <span className="mono">{s.name}</span></div>
      <PageHeader
        title={<span className="memory-page-title"><StoreIcon /><span className="mono">{s.name}</span>{archived && <Badge>archived</Badge>}</span>}
        subtitle={<DescriptionEditor store={s} onSaved={store.reload} />}
        actions={
          <>
            <Button variant="primary" onClick={() => setAdding(true)} disabled={archived} title={archived ? "The store is archived: it is read only." : undefined}>Add memory</Button>
            <ActionMenu label={`Actions for ${s.name}`} items={actions.items(s)} />
          </>
        }
      />
      <div className="meta-row muted small">
        <span className="mono">{s.id}</span>
        <span title={dateTime(s.created_at)}>Created {ago(s.created_at)} by {s.created_by}</span>
        <span>{s.memories} {s.memories === 1 ? "memory" : "memories"}, {bytes(s.bytes)}</span>
      </div>
      {archived && <Notice tone="warning">This store is archived: it is read only, and new sessions cannot attach it.</Notice>}
      <ErrorBox error={list.error} title="Cannot load the memories" onRetry={list.reload} />
      <div className="memory-browser">
        <div className="memory-tree-pane">
          <div className="memory-tree-head">
            <span>Contents <span className="tab-count">{memories.length}</span></span>
            <button type="button" className={`link-btn${historyOpen && !selected ? " link-on" : ""}`} onClick={() => select(undefined, "history")}>Store history</button>
          </div>
          {list.loading ? <Loading label="Loading" /> : memories.length
            ? <MemoryTree entries={memories} selected={selected} onSelect={(p) => select(p)} />
            : <div className="memory-tree-empty muted">Empty</div>}
        </div>
        <div className="memory-content-pane">
          {selected ? (
            <MemoryViewer key={selected} store={s.name} path={selected} archived={archived}
              historyOpen={historyOpen} onHistory={(open) => select(selected, open ? "history" : undefined)}
              onChanged={reloadAll} onDeleted={() => { select(undefined); reloadAll(); }} />
          ) : historyOpen ? (
            <div className="memory-content">
              <div className="memory-content-head"><span className="row-title">All changes in {s.name}</span></div>
              <MemoryHistory store={s.name} heads={new Set(memories.map((m) => m.version ?? ""))} archived={archived} onRestored={reloadAll} onOpen={(p) => select(p)} />
            </div>
          ) : (
            <div className="memory-select">
              <svg viewBox="0 0 24 24" className="memory-select-icon" aria-hidden><path d="M6 3h10l3 3v15H6zM9 3v7l2.5-1.5L14 10V3" /></svg>
              <div className="empty-title">Select a memory</div>
              <div className="empty-text">Choose a file from the tree to see its content and its history.</div>
            </div>
          )}
        </div>
      </div>
      <RawJson value={s} label={`bobos memory get ${s.name}`} />
      {adding && <AddMemoryDialog store={s.name} existing={memories.map((m) => m.path)} onClose={() => setAdding(false)}
        onAdded={(path) => { setAdding(false); reloadAll(); select(path); }} />}
      {actions.dialog}
    </div>
  );
}

/** The description under the title: click to change it (an apply with the same name). */
function DescriptionEditor({ store, onSaved }: { store: MemoryStore; onSaved: () => void }) {
  const api = useApi();
  const [draft, setDraft] = useState<string>();
  const action = useAction();
  const archived = !!store.archived_at;
  if (draft === undefined) {
    if (archived) return store.description ? <span className="pre-wrap">{store.description}</span> : <span className="muted">No description</span>;
    return (
      <button type="button" className={`inline-edit${store.description ? "" : " muted"}`} onClick={() => setDraft(store.description)} title="Change the description">
        {store.description || "Add a description"}
      </button>
    );
  }
  const save = async () => {
    const r = await action.run(() => api.applyMemoryStore({ name: store.name, description: draft.trim() }));
    if (r) {
      setDraft(undefined);
      onSaved();
    }
  };
  return (
    <div className="stack description-edit">
      <textarea rows={3} value={draft} onChange={(e) => setDraft(e.target.value)} aria-label="Description" autoFocus
        placeholder="What this store contains and how agents should use it"
        onKeyDown={(e) => {
          if (e.key === "Escape") setDraft(undefined);
          if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) save();
        }} />
      <div className="toolbar">
        <Button small variant="primary" onClick={save} disabled={action.busy || draft.length > MAX_DESCRIPTION}>{action.busy ? "Saving…" : "Save"}</Button>
        <Button small onClick={() => setDraft(undefined)}>Cancel</Button>
      </div>
      <ErrorBox error={action.error} title="The description was not saved" />
    </div>
  );
}

function MemoryTree({ entries, selected, onSelect }: { entries: MemoryEntry[]; selected?: string; onSelect: (path: string) => void }) {
  const tree = useMemo(() => buildTree(entries.map((e) => e.path)), [entries]);
  // Folders are open by default; the user closes them.
  const [closed, setClosed] = useState<ReadonlySet<string>>(new Set());
  useEffect(() => {
    if (!selected) return;
    // Open the folders of a memory that is chosen from a link.
    setClosed((c) => (parentFolders(selected).some((f) => c.has(f)) ? new Set([...c].filter((f) => !parentFolders(selected).includes(f))) : c));
  }, [selected]);
  const toggle = (path: string) => setClosed((c) => {
    const next = new Set(c);
    if (next.has(path)) next.delete(path);
    else next.add(path);
    return next;
  });
  const rows = (nodes: TreeNode[], depth: number): ReactNode[] => nodes.flatMap((n) => {
    const pad = { paddingLeft: 10 + depth * 14 };
    if (n.file) {
      return [
        <li key={n.path}>
          <button type="button" className={`tree-row tree-file${n.path === selected ? " tree-on" : ""}`} style={pad} onClick={() => onSelect(n.path)} aria-current={n.path === selected ? "true" : undefined} title={n.path}>
            <svg viewBox="0 0 24 24" className="tree-icon" aria-hidden><path d="M6 3h8l4 4v14H6zM14 3v4h4" /></svg>
            <span className="tree-name">{n.name}</span>
          </button>
        </li>,
      ];
    }
    const open = !closed.has(n.path);
    return [
      <li key={n.path}>
        <button type="button" className="tree-row tree-folder" style={pad} onClick={() => toggle(n.path)} aria-expanded={open} title={n.path}>
          <span className="caret" aria-hidden>{open ? "▾" : "▸"}</span>
          <span className="tree-name">{n.name}</span>
        </button>
      </li>,
      ...(open ? rows(n.children, depth + 1) : []),
    ];
  });
  return <ul className="memory-tree" aria-label="Memories">{rows(tree, 0)}</ul>;
}

/** The content of one memory: view (rendered or raw), edit in place, delete, and its history. */
function MemoryViewer({ store, path, archived, historyOpen, onHistory, onChanged, onDeleted }: {
  store: string; path: string; archived: boolean;
  historyOpen: boolean; onHistory: (open: boolean) => void; onChanged: () => void; onDeleted: () => void;
}) {
  const api = useApi();
  // A draft that is not undefined: the memory is being edited. Polls do not touch it.
  const [draft, setDraft] = useState<string>();
  const editing = draft !== undefined;
  const memory = useAsync(() => api.memory(store, path), [store, path], { pollMs: 10000, poll: !editing });
  const isMarkdown = /\.(md|markdown)$/i.test(path);
  const [raw, setRaw] = useState(!isMarkdown);
  const [deleting, setDeleting] = useState(false);
  const save = useAction();
  // The version the draft started from (its sha256 is the precondition), and the newer version
  // that the user loaded after a conflict.
  const [base, setBase] = useState<Memory>();
  const [fresh, setFresh] = useState<Memory>();
  const m = memory.data;
  const dirty = editing && draft !== base?.content;
  const guard = useUnsavedGuard(dirty, "the edits to the memory");
  const problem = editing ? contentError(draft) : undefined;
  const conflict = save.error instanceof ApiError && save.error.code === "precondition_failed";

  const startEdit = () => {
    if (!m) return;
    setBase(m);
    setFresh(undefined);
    setDraft(m.content);
    save.setError(undefined);
  };
  const stopEdit = () => {
    setDraft(undefined);
    setBase(undefined);
    setFresh(undefined);
    save.setError(undefined);
  };
  const submit = async () => {
    if (!editing || !base || problem) return;
    const saved = await save.run(async () => {
      try {
        return await api.putMemory(store, path, draft, base.sha256);
      } catch (e) {
        throw explainMemoryError(e);
      }
    });
    if (saved) {
      stopEdit();
      memory.reload();
      onChanged();
    }
  };
  // Load the memory as it is now; the draft stays, and the next save replaces this version.
  const loadCurrent = async () => {
    const now = await save.run(() => api.memory(store, path));
    if (now) {
      setBase(now);
      setFresh(now);
    }
  };

  if (memory.error && !m) {
    return (
      <div className="memory-content">
        <ErrorBox error={memory.error} title={`Cannot load ${path}`} onRetry={memory.reload} />
        {memory.error instanceof ApiError && memory.error.status === 404 && (
          <div className="muted small">The memory may have been deleted. Its versions are in the <button type="button" className="link-btn" onClick={() => onHistory(true)}>history</button>.</div>
        )}
        {historyOpen && <MemoryHistory store={store} path={path} archived={archived} onRestored={() => { memory.reload(); onChanged(); }} />}
      </div>
    );
  }
  if (!m) return <div className="memory-content"><Loading label="Loading the memory" /></div>;

  return (
    <div className="memory-content">
      <div className="memory-content-head">
        <span className="mono row-title break">{path}</span>
        <span className="muted small" title={`sha256 ${m.sha256}\nversion ${m.version}`}>{bytes(m.size)} · updated {ago(m.updated_at)}</span>
        <span className="toolbar-spacer" />
        {!editing && (
          <>
            {!historyOpen && <Toggle value={raw ? "raw" : "rendered"} onChange={(v) => setRaw(v === "raw")} label="View" options={[{ id: "rendered", label: "Rendered" }, { id: "raw", label: "Raw" }]} />}
            <Button small onClick={startEdit} disabled={archived} title={archived ? "The store is archived: it is read only." : undefined}>Edit</Button>
            <Button small variant="danger" onClick={() => setDeleting(true)} disabled={archived} title={archived ? "The store is archived: it is read only." : undefined}>Delete</Button>
          </>
        )}
      </div>
      {!editing && (
        <Tabs<"content" | "history"> value={historyOpen ? "history" : "content"} onChange={(t) => onHistory(t === "history")}
          tabs={[{ id: "content", label: "Content" }, { id: "history", label: "History" }]} />
      )}
      {historyOpen && !editing ? (
        <MemoryHistory store={store} path={path} heads={new Set([m.version])} archived={archived} onRestored={() => { memory.reload(); onChanged(); }} />
      ) : editing ? (
        <div className="stack">
          {conflict && (
            <Notice tone="warning">
              <div>
                <strong>This memory changed since you opened it.</strong>
                <div>Your text is kept below. Load the current version to see what changed; the next save then replaces it.</div>
              </div>
              <Button small onClick={loadCurrent}>Load the current version</Button>
            </Notice>
          )}
          {fresh && !conflict && (
            <>
              <Notice tone="info">You loaded the current version of the memory. Your text is unchanged; Save replaces the current version with it.</Notice>
              <details className="raw"><summary>The current version</summary><pre className="code-block file-text">{fresh.content || " "}</pre></details>
            </>
          )}
          <textarea className="mono memory-editor" rows={18} value={draft} onChange={(e) => setDraft(e.target.value)} aria-label={`Content of ${path}`}
            onKeyDown={(e) => { if (e.key === "s" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); submit(); } }} />
          <div className="toolbar">
            <Button variant="primary" small onClick={submit} disabled={save.busy || !!problem || !dirty}>{save.busy ? "Saving…" : "Save"}</Button>
            <Button small onClick={stopEdit}>Cancel</Button>
            <span className={`small ${problem ? "error-text" : "muted"}`}>{problem ?? `${utf8Bytes(draft).toLocaleString()} of 102,400 bytes`}</span>
          </div>
          {!conflict && <ErrorBox error={save.error} title="The memory was not saved" />}
        </div>
      ) : raw ? (
        <pre className="code-block file-text memory-raw">{m.content || " "}</pre>
      ) : (
        <div className="memory-rendered">{m.content.trim() ? <Markdown text={m.content} /> : <span className="muted">The memory is empty.</span>}</div>
      )}
      {deleting && (
        <Confirm title={`Delete ${path}`} confirmLabel="Delete" danger onClose={() => setDeleting(false)}
          onConfirm={async () => { await api.deleteMemory(store, path); onDeleted(); }}>
          The memory is removed from the store. Its versions stay in the store history for 30 days, and an older version can be restored from there.
        </Confirm>
      )}
      {guard.dialog}
    </div>
  );
}

const OPERATION_TONE: Record<string, string> = { create: "success", update: "accent", delete: "error" };

/**
 * The versions of one memory (`path`), or of the whole store, newest first. Each can be viewed,
 * restored (a new version with its content) or redacted (admin; its content is removed for good).
 * `heads`: the current version ids, which cannot be redacted.
 */
function MemoryHistory({ store, path, heads, archived, onRestored, onOpen }: {
  store: string; path?: string; heads?: Set<string>; archived: boolean; onRestored: () => void; onOpen?: (path: string) => void;
}) {
  const api = useApi();
  const caller = useCaller();
  const versions = useAsync(() => api.memoryVersions(store, path), [store, path ?? ""]);
  const [open, setOpen] = useState<string>();
  const [confirm, setConfirm] = useState<{ what: "restore" | "redact"; v: MemoryVersion }>();
  const noRedact = adminBlock(caller, "redact a version");

  if (versions.error && !versions.data) return <ErrorBox error={versions.error} title="Cannot load the history" onRetry={versions.reload} />;
  if (!versions.data) return <Loading label="Loading the history" />;
  if (!versions.data.length) return <div className="muted">No versions.</div>;
  return (
    <div className="memory-history">
      <ScrollTable
        label="Versions"
        items={versions.data}
        className="table-compact"
        fill={false}
        head={<tr><th>Change</th>{!path && <th>Path</th>}<th>By</th><th>When</th><th className="num">Size</th><th aria-label="Actions" /></tr>}
        row={(v) => {
              const head = heads?.has(v.id) ?? false;
              const restorable = !v.redacted_at && v.operation !== "delete" && !head;
              return (
                <VersionRow key={v.id} v={v} showPath={!path} head={head} open={open === v.id} onToggle={() => setOpen(open === v.id ? undefined : v.id)} store={store} onOpen={onOpen}
                  actions={
                    <>
                      {restorable && <Button small onClick={() => setConfirm({ what: "restore", v })} disabled={archived} title={archived ? "The store is archived: it is read only." : "Write this content as a new version"}>Restore</Button>}
                      {!v.redacted_at && v.operation !== "delete" && (
                        <Button small variant="danger" onClick={() => setConfirm({ what: "redact", v })} disabled={!!noRedact || head}
                          title={noRedact ?? (head ? "The current version cannot be redacted. Change or delete the memory first." : "Remove this version's content for good")}>Redact</Button>
                      )}
                    </>
                  } />
              );
        }}
      />
      {confirm?.what === "restore" && (
        <Confirm title="Restore this version" confirmLabel="Restore" onClose={() => setConfirm(undefined)}
          onConfirm={async () => {
            try {
              await api.restoreMemoryVersion(store, confirm.v.id);
            } catch (e) {
              throw explainMemoryError(e);
            }
            versions.reload();
            onRestored();
          }}>
          The content of this version of <span className="mono">{confirm.v.path}</span>, from {dateTime(confirm.v.created_at)}, becomes the current content, as a new version. The other versions stay.
        </Confirm>
      )}
      {confirm?.what === "redact" && (
        <Confirm title="Redact this version" confirmLabel="Redact" danger onClose={() => setConfirm(undefined)}
          onConfirm={async () => {
            try {
              await api.redactMemoryVersion(store, confirm.v.id);
            } catch (e) {
              throw explainMemoryError(e);
            }
            versions.reload();
          }}>
          The content of this version of <span className="mono">{confirm.v.path}</span> is removed for good, for example to remove a secret. It cannot be undone. The version stays in the history, without content.
        </Confirm>
      )}
    </div>
  );
}

function VersionRow({ v, showPath, head, open, onToggle, store, actions, onOpen }: {
  v: MemoryVersion; showPath: boolean; head: boolean; open: boolean; onToggle: () => void; store: string; actions: ReactNode; onOpen?: (path: string) => void;
}) {
  const api = useApi();
  const full = useAsync(() => (open ? api.memoryVersion(store, v.id) : Promise.resolve(undefined)), [store, v.id, open, v.redacted_at ?? ""]);
  const cols = showPath ? 6 : 5;
  return (
    <>
      <tr>
        <td>
          <button type="button" className="link-btn version-toggle" onClick={onToggle} aria-expanded={open} title={v.id}>
            <span className="caret" aria-hidden>{open ? "▾" : "▸"}</span>
            <Badge tone={OPERATION_TONE[v.operation] ?? "neutral"}>{v.operation}</Badge>
          </button>
          {head && <Badge tone="live">current</Badge>}
          {v.redacted_at && <Badge tone="warning">redacted</Badge>}
        </td>
        {showPath && <td className="cell-clip">{onOpen ? <button type="button" className="link-btn mono" onClick={() => onOpen(v.path)}>{v.path}</button> : <span className="mono">{v.path}</span>}</td>}
        <td className="cell-clip">
          {v.session_id
            ? <Link className="mono" to={`/sessions/${encodeURIComponent(v.session_id)}`} title={`Session ${v.session_id}`}><Token text={v.session_id} /></Link>
            : v.member ?? <span className="muted">unknown</span>}
        </td>
        <td className="muted" title={dateTime(v.created_at)}>{ago(v.created_at)}</td>
        <td className="num mono">{v.operation === "delete" ? "–" : bytes(v.size)}</td>
        <td className="num"><span className="version-actions">{actions}</span></td>
      </tr>
      {open && (
        <tr className="version-detail">
          <td colSpan={cols}>
            {full.error ? <ErrorBox error={full.error} title="Cannot load the version" />
              : !full.data ? <Loading label="Loading the version" />
              : full.data.content == null
                ? <div className="muted">{full.data.redacted_at ? `Redacted ${dateTime(full.data.redacted_at)}: the content is removed.` : "A delete has no content."}</div>
                : <pre className="code-block file-text">{full.data.content || " "}</pre>}
          </td>
        </tr>
      )}
    </>
  );
}

export function AddMemoryDialog({ store, existing, onClose, onAdded }: { store: string; existing: string[]; onClose: () => void; onAdded: (path: string) => void }) {
  const api = useApi();
  const [path, setPath] = useState("/");
  const [content, setContent] = useState("");
  const action = useAction();
  const typed = path !== "/";
  const badPath = typed ? memoryPathError(path) : undefined;
  const taken = existing.includes(path);
  const badContent = contentError(content);
  const ok = typed && !badPath && !taken && !badContent && !action.busy;
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ok) return;
    const m = await action.run(async () => {
      try {
        return await api.putMemory(store, path, content);
      } catch (err) {
        throw explainMemoryError(err);
      }
    });
    if (m) onAdded(m.path);
  };
  return (
    <Modal title="Add memory" wide onClose={onClose} footer={
      <>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="primary" type="submit" form="add-memory" disabled={!ok}>{action.busy ? "Adding…" : "Add memory"}</Button>
      </>
    }>
      <form id="add-memory" className="stack" onSubmit={submit}>
        <Field label="Path" hint={badPath ? <span className="error-text">{badPath}</span>
          : taken ? <span className="error-text">A memory with this path exists. Open it in the tree to change it.</span>
          : "Starts with /. Folders come from the slashes."}>
          <input className="mono" value={path} onChange={(e) => setPath(e.target.value.startsWith("/") ? e.target.value : `/${e.target.value}`)} spellCheck={false} autoComplete="off" />
        </Field>
        <Field label="Content" hint={badContent ? <span className="error-text">{badContent}</span> : `${utf8Bytes(content).toLocaleString()} of 102,400 bytes`}>
          <textarea className="mono" rows={12} value={content} onChange={(e) => setContent(e.target.value)} />
        </Field>
      </form>
      <ErrorBox error={action.error} title="The memory was not added" />
    </Modal>
  );
}
