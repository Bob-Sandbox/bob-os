import { useHealth } from "./Layout";
import { Select } from "./ui";
import { ApiError, type MemoryAccess, type MemoryAttachment } from "../lib/api";
import { useApi, useAsync } from "../lib/hooks";
import { ACCESS_LABELS, MAX_STORES } from "../lib/memory";

const ADD = "";

/**
 * The memory stores to attach to a new session or to each run of a deployment: at most 8 active
 * stores, each read and write (the default) or read only. Stores already in `value` stay listed
 * even when they are archived, so an edit shows what the deployment has. Instructions that came
 * from a deployment file are shown and kept; the console does not edit them, as the CLI's
 * `--memory` does not.
 */
export function MemoryAttach({ value, onChange, label = "Memory stores" }: { value: MemoryAttachment[]; onChange: (v: MemoryAttachment[]) => void; label?: string }) {
  const api = useApi();
  const { health } = useHealth();
  const stores = useAsync(() => api.memoryStores(false), []);
  // An older server has no memory stores, and the agno backend cannot attach them.
  const unsupported = (stores.error instanceof ApiError && stores.error.status === 404) || health?.backend === "agno";
  if (unsupported && !value.length) return null;

  const attached = new Set(value.map((v) => v.store));
  const choices = (stores.data ?? []).filter((s) => !attached.has(s.name));
  const full = value.length >= MAX_STORES;
  const set = (i: number, patch: Partial<MemoryAttachment>) => onChange(value.map((v, j) => (j === i ? { ...v, ...patch } : v)));

  return (
    <div className="field">
      <span className="field-label">{label}</span>
      {value.length > 0 && (
        <ul className="memory-attach">
          {value.map((m, i) => (
            <li key={m.store} className="memory-attach-row">
              <span className="mono memory-attach-name" title={m.store}>{m.store}</span>
              <Select<MemoryAccess> value={m.access} onChange={(access) => set(i, { access })} aria-label={`Access to ${m.store}`}
                options={(["read_write", "read_only"] as const).map((a) => ({ value: a, label: ACCESS_LABELS[a] }))} />
              <button type="button" className="icon-btn" aria-label={`Remove ${m.store}`} title="Remove" onClick={() => onChange(value.filter((_, j) => j !== i))}>×</button>
              {m.instructions && <div className="memory-attach-note muted small">Instructions from the deployment file: {m.instructions}</div>}
            </li>
          ))}
        </ul>
      )}
      <Select value={ADD} aria-label="Attach a memory store" disabled={full || !choices.length}
        placeholder={full ? `At most ${MAX_STORES} stores` : stores.loading ? "Loading stores…" : choices.length ? "Attach a memory store…" : "No other active stores"}
        onChange={(store) => store && onChange([...value, { store, access: "read_write" }])}
        options={choices.map((s) => ({ value: s.name, label: s.name, hint: s.description || undefined }))} />
      {stores.error && !unsupported
        ? <span className="field-hint error-text">Cannot load the memory stores: {stores.error.message}</span>
        : <span className="field-hint">Optional. At most {MAX_STORES}.</span>}
    </div>
  );
}
