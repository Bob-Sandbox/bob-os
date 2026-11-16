/** Small parts of the create forms for agents and environments. */

import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import YAML from "yaml";

/** How long a form waits after the last edit before it asks the server for a dry run. */
export const DRY_RUN_DELAY_MS = 400;

/**
 * A dry run of `body`, a short time after it last changed. Undefined `body` asks nothing.
 * The answer belongs to one body: while a newer body waits for its answer, `checking` is true.
 */
export function useDryRun<B, R>(body: B | undefined, call: (body: B) => Promise<R>): { checking: boolean; result?: R; error?: Error } {
  const key = body === undefined ? "" : JSON.stringify(body);
  const [answer, setAnswer] = useState<{ key: string; result?: R; error?: Error }>();
  const callRef = useRef(call);
  callRef.current = call;
  useEffect(() => {
    if (!key) return;
    let live = true;
    const timer = setTimeout(() => {
      callRef.current(JSON.parse(key) as B).then(
        (result) => live && setAnswer({ key, result }),
        (e: unknown) => live && setAnswer({ key, error: e instanceof Error ? e : new Error(String(e)) }),
      );
    }, DRY_RUN_DELAY_MS);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [key]);
  if (!key) return { checking: false };
  return answer?.key === key ? { checking: false, result: answer.result, error: answer.error } : { checking: true };
}

/** A labelled field with an "Optional" tag and an error in place of the hint. */
export function FormField({ label, optional, hint, error, group, children }: {
  label: string; optional?: boolean; hint?: ReactNode; error?: string; group?: boolean; children: ReactNode;
}) {
  const id = useId();
  const head = (
    <span className="field-label-row">
      <span className="field-label" id={id}>{label}</span>
      {optional && <span className="field-optional">Optional</span>}
    </span>
  );
  const foot = error ? <span className="field-hint error-text" role="alert">{error}</span> : hint && <span className="field-hint">{hint}</span>;
  return group
    ? <div className="field" role="group" aria-labelledby={id}>{head}{children}{foot}</div>
    : <label className={`field${error ? " field-invalid" : ""}`}>{head}{children}{foot}</label>;
}

/** A choice of two or three, as one row of buttons. */
export function Segmented<T extends string>({ value, onChange, options, label, disabled }: {
  value: T; onChange: (v: T) => void; options: { value: T; label: ReactNode; title?: string }[]; label: string; disabled?: boolean;
}) {
  return (
    <div className="segmented" role="radiogroup" aria-label={label}>
      {options.map((o) => (
        <button key={o.value} type="button" role="radio" aria-checked={o.value === value} title={o.title} disabled={disabled}
          className={`segmented-item${o.value === value ? " segmented-on" : ""}`} onClick={() => o.value !== value && onChange(o.value)}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

/**
 * A titled part of a form that can fold. `side` puts the title and help in a column on the
 * left, beside the fields; without it the help sits under the title and the fields below.
 */
export function Section({ title, hint, optional, summary, defaultOpen = true, side, error, children }: {
  title: string; hint?: ReactNode; optional?: boolean; summary?: ReactNode; defaultOpen?: boolean; side?: boolean;
  /** A field of the section has an error: the section opens to show it. */
  error?: boolean;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen || !!error);
  useEffect(() => {
    if (error) setOpen(true);
  }, [error]);
  const id = useId();
  const head = (
    <div className="form-section-head">
      <button type="button" className="disclosure" aria-expanded={open} aria-controls={id} onClick={() => setOpen((o) => !o)}>
        <svg className="disclosure-chevron" viewBox="0 0 16 16" aria-hidden><path d="M6 4l4 4-4 4" /></svg>
        <span className="form-section-title">{title}{optional && <span className="muted section-optional"> (optional)</span>}</span>
      </button>
      {hint && <div className="form-section-hint">{hint}</div>}
    </div>
  );
  return (
    <section className={`form-section${side ? " form-section-side" : ""}${open ? " form-section-open" : ""}`}>
      {head}
      {open
        ? <div className="form-section-body" id={id}>{children}</div>
        : summary !== undefined && <div className="form-section-summary muted" id={id}>{summary}</div>}
    </section>
  );
}

const sameList = (a: string[], b: string[]) => a.length === b.length && a.every((x, i) => x === b[i]);

/**
 * A list of names as text: one per line, or (with `words`) separated by spaces too. The text
 * stays as typed; the list changes when the parsed names change.
 */
export function LinesField({ value, onChange, words, rows = 3, placeholder, mono = true, ...rest }: {
  value: string[]; onChange: (v: string[]) => void; words?: boolean; rows?: number; placeholder?: string; mono?: boolean; "aria-label"?: string;
}) {
  const split = (t: string) => t.split(words ? /\s+/ : /\n/).map((s) => s.trim()).filter(Boolean);
  const [text, setText] = useState(() => value.join("\n"));
  const [seen, setSeen] = useState(() => JSON.stringify(value));
  const key = JSON.stringify(value);
  if (key !== seen) {
    // The list changed from outside (a reset, a template): show it, unless the text already says it.
    setSeen(key);
    if (!sameList(split(text), value)) setText(value.join("\n"));
  }
  return (
    <textarea className={mono ? "mono" : undefined} rows={rows} value={text} placeholder={placeholder} spellCheck={false} aria-label={rest["aria-label"]}
      onChange={(e) => {
        setText(e.target.value);
        const next = split(e.target.value);
        if (!sameList(next, value)) onChange(next);
      }} />
  );
}

/**
 * A mapping written as YAML (MCP servers, hooks). The text stays as typed; the value changes
 * when the text parses to a mapping, and `onInvalid` gets the reason when it does not.
 */
export function YamlField({ value, onChange, onInvalid, rows = 5, placeholder, ...rest }: {
  value: unknown; onChange: (v: Record<string, unknown> | undefined) => void; onInvalid: (reason: string | undefined) => void;
  rows?: number; placeholder?: string; "aria-label"?: string;
}) {
  const show = (v: unknown) => (v === undefined || v === null ? "" : YAML.stringify(v, { lineWidth: 0 }));
  const [text, setText] = useState(() => show(value));
  const [seen, setSeen] = useState(() => JSON.stringify(value ?? null));
  const key = JSON.stringify(value ?? null);
  if (key !== seen) {
    setSeen(key);
    setText(show(value));
  }
  return (
    <textarea className="mono" rows={rows} value={text} placeholder={placeholder} spellCheck={false} aria-label={rest["aria-label"]}
      onChange={(e) => {
        const t = e.target.value;
        setText(t);
        if (!t.trim()) {
          onInvalid(undefined);
          setSeen("null");
          onChange(undefined);
          return;
        }
        let parsed: unknown;
        try {
          parsed = YAML.parse(t);
        } catch (err) {
          onInvalid(`Not valid YAML: ${(err as Error).message.split("\n")[0]}`);
          return;
        }
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
          onInvalid("Write a mapping: a name, a colon, then its settings.");
          return;
        }
        onInvalid(undefined);
        setSeen(JSON.stringify(parsed));
        onChange(parsed as Record<string, unknown>);
      }} />
  );
}

/** Variables as rows of a name and a value. Rows with no name are left out of the value. */
export function KeyValueRows({ value, onChange, keyPlaceholder = "NAME", valuePlaceholder = "value", addLabel = "Add variable" }: {
  value: Record<string, string>; onChange: (v: Record<string, string>) => void; keyPlaceholder?: string; valuePlaceholder?: string; addLabel?: string;
}) {
  type Row = { key: string; value: string };
  const toRows = (v: Record<string, string>): Row[] => Object.entries(v).map(([key, val]) => ({ key, value: val }));
  const toValue = (rows: Row[]) => Object.fromEntries(rows.filter((r) => r.key.trim()).map((r) => [r.key.trim(), r.value]));
  const [rows, setRows] = useState<Row[]>(() => toRows(value));
  const [seen, setSeen] = useState(() => JSON.stringify(value));
  const key = JSON.stringify(value);
  if (key !== seen) {
    setSeen(key);
    if (JSON.stringify(toValue(rows)) !== key) setRows(toRows(value));
  }
  const update = (next: Row[]) => {
    setRows(next);
    const v = toValue(next);
    if (JSON.stringify(v) !== key) onChange(v);
  };
  return (
    <div className="kv-rows">
      {rows.map((r, i) => (
        <div key={i} className="kv-row">
          <input className="mono" value={r.key} placeholder={keyPlaceholder} spellCheck={false} aria-label={`Name ${i + 1}`}
            onChange={(e) => update(rows.map((x, j) => (j === i ? { ...x, key: e.target.value } : x)))} />
          <input className="mono" value={r.value} placeholder={valuePlaceholder} spellCheck={false} aria-label={`Value ${i + 1}`}
            onChange={(e) => update(rows.map((x, j) => (j === i ? { ...x, value: e.target.value } : x)))} />
          <button type="button" className="icon-btn" aria-label={`Remove ${r.key || `row ${i + 1}`}`} onClick={() => update(rows.filter((_, j) => j !== i))}>×</button>
        </div>
      ))}
      <button type="button" className="link-btn kv-add" onClick={() => setRows([...rows, { key: "", value: "" }])}>+ {addLabel}</button>
    </div>
  );
}

/** Names from the vault that a click adds to a list, such as secret names. */
export function NamePicks({ names, chosen, onAdd, label }: { names: string[]; chosen: string[]; onAdd: (name: string) => void; label: string }) {
  const left = names.filter((n) => !chosen.includes(n));
  if (!left.length) return null;
  return (
    <div className="preset-row" aria-label={label}>
      <span className="muted small">{label}</span>
      {left.map((n) => <button key={n} type="button" className="preset mono" onClick={() => onAdd(n)} title={`Add ${n}`}>+ {n}</button>)}
    </div>
  );
}

/**
 * A number as text. The value is a number when the text is one, else the text itself, for the
 * server to refuse; blank is undefined. The text stays as typed, so "2." can become "2.5".
 */
export function NumberInput({ value, onChange, placeholder, decimal }: {
  value: unknown; onChange: (v: number | string | undefined) => void; placeholder?: string; decimal?: boolean;
}) {
  const parse = (t: string): number | string | undefined => {
    const s = t.trim();
    if (!s) return undefined;
    const n = Number(s);
    return Number.isFinite(n) ? n : s;
  };
  const show = (v: unknown) => (v === undefined || v === null ? "" : String(v));
  const [text, setText] = useState(() => show(value));
  const [seen, setSeen] = useState(() => show(value));
  if (show(value) !== seen) {
    setSeen(show(value));
    if (show(parse(text)) !== show(value)) setText(show(value));
  }
  return (
    <input inputMode={decimal ? "decimal" : "numeric"} value={text} placeholder={placeholder}
      onChange={(e) => {
        setText(e.target.value);
        const v = parse(e.target.value);
        setSeen(show(v));
        onChange(v);
      }} />
  );
}
