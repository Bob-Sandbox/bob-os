import { createContext, Fragment, useCallback, useContext, useEffect, useId, useLayoutEffect, useRef, useState, type ButtonHTMLAttributes, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Logo } from "./Layout";
import { ApiError } from "../lib/api";
import { sessionStatus } from "../lib/format";
import { edgeEnabled, MARGIN, MAX_WIDTH, nextEnabled, placeMenu, typeahead, type Placement } from "../lib/select";
import type { Session } from "../lib/api";

type Variant = "primary" | "secondary" | "danger" | "ghost";

export function Button({ variant = "secondary", small, className, ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; small?: boolean }) {
  return <button type="button" className={`btn btn-${variant}${small ? " btn-small" : ""}${className ? ` ${className}` : ""}`} {...rest} />;
}

export function Badge({ tone = "neutral", children, title }: { tone?: string; children: ReactNode; title?: string }) {
  return <span className={`badge badge-${tone}`} title={title}>{children}</span>;
}

export function StatePill({ session }: { session: Pick<Session, "state" | "reason"> }) {
  const s = sessionStatus(session);
  return (
    <span className={`pill pill-${s.tone}`}>
      <span className="dot" aria-hidden />
      {s.label}
    </span>
  );
}

export function EnvStatus({ status }: { status: string }) {
  const tone = status === "ready" ? "idle" : status === "building" ? "running" : "error";
  return (
    <span className={`pill pill-${tone}`}>
      <span className="dot" aria-hidden />
      {status}
    </span>
  );
}

/** An API error or any other error, as a readable message. */
export function ErrorBox({ error, title, onRetry }: { error: unknown; title?: string; onRetry?: () => void }) {
  if (!error) return null;
  const message = error instanceof Error ? error.message : String(error);
  const code = error instanceof ApiError ? error.code : undefined;
  return (
    <div className="notice notice-error" role="alert">
      <div>
        <strong>{title ?? "Something went wrong"}</strong>
        <div className="notice-text">{message}</div>
        {code && code !== "unreachable" && <div className="notice-code mono">{code}</div>}
      </div>
      {onRetry && <Button small onClick={onRetry}>Try again</Button>}
    </div>
  );
}

export function Notice({ tone = "info", children }: { tone?: "info" | "warning" | "error" | "success"; children: ReactNode }) {
  return <div className={`notice notice-${tone}`}>{children}</div>;
}

export function Loading({ label = "Loading" }: { label?: string }) {
  return (
    <div className="loading" role="status">
      <span className="spinner" aria-hidden />
      {label}…
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <Logo size={36} className="bob-mark-muted" />
      <div className="empty-title">{title}</div>
      {children && <div className="empty-text">{children}</div>}
    </div>
  );
}

export function PageHeader({ title, subtitle, actions }: { title: ReactNode; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="page-header">
      <div className="page-title-wrap">
        <h1 className="page-title">{title}</h1>
        {subtitle && <div className="page-subtitle">{subtitle}</div>}
      </div>
      {actions && <div className="page-actions">{actions}</div>}
    </div>
  );
}

export function Tabs<T extends string>({ tabs, value, onChange }: { tabs: { id: T; label: ReactNode }[]; value: T; onChange: (id: T) => void }) {
  return (
    <div className="tabs" role="tablist">
      {tabs.map((t) => (
        <button key={t.id} type="button" role="tab" aria-selected={t.id === value} className={`tab${t.id === value ? " tab-active" : ""}`} onClick={() => onChange(t.id)}>
          {t.label}
        </button>
      ))}
    </div>
  );
}

export function Modal({ title, onClose, children, footer, wide }: { title: string; onClose: () => void; children: ReactNode; footer?: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  // onClose is often a new function on each render of the parent (a page that polls renders
  // every few seconds): keep the latest in a ref, so the first field is focused only once and
  // a re-render does not take the focus away (and close an open menu).
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") close.current();
    };
    document.addEventListener("keydown", onKey);
    ref.current?.querySelector<HTMLElement>("input, textarea, .select-trigger, button.btn-primary")?.focus();
    return () => document.removeEventListener("keydown", onKey);
  }, []);
  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`modal${wide ? " modal-wide" : ""}`} role="dialog" aria-modal="true" aria-label={title} ref={ref}>
        <div className="modal-header">
          <h2>{title}</h2>
          <button type="button" className="icon-btn" aria-label="Close" onClick={onClose}>×</button>
        </div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-footer">{footer}</div>}
      </div>
    </div>
  );
}

/** Ask before an action. The action's error is shown in the dialog. */
export function Confirm({ title, children, confirmLabel, danger, onConfirm, onClose }: {
  title: string; children: ReactNode; confirmLabel: string; danger?: boolean; onConfirm: () => Promise<unknown>; onClose: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>();
  const go = async () => {
    setBusy(true);
    setError(undefined);
    try {
      await onConfirm();
      onClose();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title={title} onClose={onClose} footer={
      <>
        <Button onClick={onClose} disabled={busy}>Cancel</Button>
        <Button variant={danger ? "danger" : "primary"} onClick={go} disabled={busy}>{busy ? "Working…" : confirmLabel}</Button>
      </>
    }>
      <div className="confirm-text">{children}</div>
      <ErrorBox error={error} />
    </Modal>
  );
}

/** The id of the enclosing Field's label, so a Select inside it is named by the label. */
const FieldLabel = createContext<string | undefined>(undefined);

export function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  const id = useId();
  return (
    <label className="field">
      <span className="field-label" id={id}>{label}</span>
      <FieldLabel.Provider value={id}>{children}</FieldLabel.Provider>
      {hint && <span className="field-hint">{hint}</span>}
    </label>
  );
}

export interface SelectOption<T extends string = string> {
  value: T;
  label: string;
  /** A muted second line in the menu row. */
  hint?: string;
  disabled?: boolean;
}

/** Closes the Select menu that is open, so that only one is open at a time. */
let closeOpenMenu: (() => void) | undefined;

const Chevron = () => (
  <svg className="select-chevron" viewBox="0 0 16 16" aria-hidden><path d="M4 6l4 4 4-4" /></svg>
);

/**
 * A dropdown in the style of Notion's menus. The menu opens below the trigger (above only when
 * there is no room below), in a portal on document.body with fixed position, so a dialog or a
 * scroll box cannot clip it. Keyboard: arrows, Home, End, Enter, Space, Escape, Tab and
 * typeahead. Focus stays on the trigger; the active row is announced with aria-activedescendant.
 */
export function Select<T extends string>({ value, onChange, options, placeholder = "Choose…", disabled, "aria-label": ariaLabel }: {
  value: T;
  onChange: (value: T) => void;
  options: SelectOption<T>[];
  placeholder?: string;
  disabled?: boolean;
  "aria-label"?: string;
}) {
  const labelId = useContext(FieldLabel);
  const id = useId();
  const listId = `${id}-list`;
  const optionId = (i: number) => `${id}-opt-${i}`;
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  // null: the chosen row (or the first that can be chosen), worked out at render time, so it
  // follows a value that changed after the event handler was made.
  const [activeRow, setActive] = useState<number | null>(null);
  const [place, setPlace] = useState<Placement>();
  // Scroll the active row into view only when the keyboard moved it, not under the mouse.
  const scrollToActive = useRef(false);
  const typed = useRef({ query: "", at: 0 });
  const selected = options.findIndex((o) => o.value === value);
  const active = activeRow ?? (selected >= 0 && !options[selected].disabled ? selected : edgeEnabled(options, 1));

  const close = useCallback((refocus: boolean) => {
    setOpen(false);
    setPlace(undefined);
    typed.current.query = "";
    if (refocus) trigger.current?.focus();
  }, []);

  const show = (at?: number) => {
    closeOpenMenu?.();
    setActive(at ?? null);
    scrollToActive.current = true;
    setOpen(true);
  };

  const choose = (i: number) => {
    const o = options[i];
    if (!o || o.disabled) return;
    if (o.value !== value) onChange(o.value);
    close(true);
  };

  const move = (i: number) => {
    if (i < 0) return;
    scrollToActive.current = true;
    setActive(i);
  };

  useEffect(() => {
    if (!open) return;
    const me = () => close(false);
    closeOpenMenu = me;
    return () => {
      if (closeOpenMenu === me) closeOpenMenu = undefined;
    };
  }, [open, close]);

  useEffect(() => {
    if (open && disabled) close(false);
  }, [open, disabled, close]);

  // Place the menu before the browser paints, and again when the page scrolls or resizes.
  useLayoutEffect(() => {
    if (!open) return;
    const update = (e?: Event) => {
      const t = trigger.current;
      const m = menu.current;
      if (!t || !m || (e && e.target instanceof Node && m.contains(e.target))) return;
      const r = t.getBoundingClientRect();
      const vw = document.documentElement.clientWidth;
      const vh = window.innerHeight;
      // Set the width limits first: the rows wrap inside them, which changes the height.
      m.style.minWidth = `${Math.min(r.width, vw - 2 * MARGIN)}px`;
      m.style.maxWidth = `${Math.max(0, Math.min(vw - 2 * MARGIN, Math.max(r.width, MAX_WIDTH)))}px`;
      m.style.maxHeight = "none";
      const next = placeMenu(r, m.scrollHeight, m.offsetWidth, { width: vw, height: vh });
      m.style.maxHeight = `${next.maxHeight}px`;
      setPlace((p) => (p && p.top === next.top && p.left === next.left && p.minWidth === next.minWidth && p.maxWidth === next.maxWidth && p.maxHeight === next.maxHeight ? p : next));
    };
    update();
    window.addEventListener("scroll", update, true);
    window.addEventListener("resize", update);
    return () => {
      window.removeEventListener("scroll", update, true);
      window.removeEventListener("resize", update);
    };
  }, [open, options.length]);

  // Keep the active row in view inside the menu (without scrolling the page).
  useLayoutEffect(() => {
    if (!open || !place || !scrollToActive.current) return;
    scrollToActive.current = false;
    const m = menu.current;
    const row = active >= 0 ? m?.querySelector<HTMLElement>(`#${CSS.escape(optionId(active))}`) : null;
    if (!m || !row) return;
    const pad = 4;
    if (row.offsetTop - pad < m.scrollTop) m.scrollTop = row.offsetTop - pad;
    else if (row.offsetTop + row.offsetHeight + pad > m.scrollTop + m.clientHeight) m.scrollTop = row.offsetTop + row.offsetHeight + pad - m.clientHeight;
  });

  // A press outside the trigger and the menu closes the menu.
  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      const t = e.target as Node;
      if (!trigger.current?.contains(t) && !menu.current?.contains(t)) close(false);
    };
    document.addEventListener("pointerdown", onDown, true);
    return () => document.removeEventListener("pointerdown", onDown, true);
  }, [open, close]);

  const search = (key: string) => {
    const now = Date.now();
    const t = typed.current;
    t.query = now - t.at > 700 ? key : t.query + key;
    t.at = now;
    const from = open ? active : selected;
    const i = typeahead(options, t.query, from);
    if (i < 0) return;
    if (open) move(i);
    else show(i);
  };

  const onKeyDown = (e: ReactKeyboardEvent<HTMLButtonElement>) => {
    const k = e.key;
    const typing = Date.now() - typed.current.at < 700 && typed.current.query !== "";
    if (k.length === 1 && k !== " " && !e.metaKey && !e.ctrlKey && !e.altKey) {
      e.preventDefault();
      search(k);
      return;
    }
    if (!open) {
      if (k === "ArrowDown" || k === "ArrowUp" || k === "Enter" || k === " ") {
        e.preventDefault();
        show();
      } else if (k === "Home" || k === "End") {
        e.preventDefault();
        show(edgeEnabled(options, k === "Home" ? 1 : -1));
      }
      return;
    }
    switch (k) {
      case "ArrowDown":
      case "ArrowUp":
        e.preventDefault();
        if (e.altKey) choose(active);
        else move(nextEnabled(options, active, k === "ArrowDown" ? 1 : -1));
        break;
      case "Home":
      case "End":
        e.preventDefault();
        move(edgeEnabled(options, k === "Home" ? 1 : -1));
        break;
      case " ":
        e.preventDefault();
        if (typing) search(" ");
        else choose(active);
        break;
      case "Enter":
        e.preventDefault();
        choose(active);
        break;
      case "Escape":
        // Only the menu closes: a dialog around it stays open.
        e.preventDefault();
        e.stopPropagation();
        close(true);
        break;
      case "Tab":
        close(false);
        break;
    }
  };

  return (
    <>
      <button
        ref={trigger}
        type="button"
        className="select-trigger"
        role="combobox"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-activedescendant={open && active >= 0 ? optionId(active) : undefined}
        aria-labelledby={ariaLabel ? undefined : labelId}
        aria-label={ariaLabel}
        disabled={disabled}
        onMouseDown={(e) => {
          if (e.button !== 0) return;
          e.preventDefault(); // focus it here, so the press does not blur and close
          trigger.current?.focus();
          if (open) close(false);
          else show();
        }}
        // A click on the Field's label reaches the trigger as a click: it only focuses it.
        onClick={() => trigger.current?.focus()}
        onKeyDown={onKeyDown}
        onBlur={(e) => {
          if (open && !menu.current?.contains(e.relatedTarget as Node | null)) close(false);
        }}
      >
        {/* Every label sits in one grid cell, so the trigger is as wide as the widest and does not
            change width when the choice changes. Only the chosen one is visible. */}
        <span className="select-value">
          {[placeholder, ...options.map((o) => o.label)].map((l, i) => (
            i === selected + 1
              ? <span key={i} className={selected < 0 ? "select-placeholder" : undefined}>{l}</span>
              : <span key={i} className="select-ghost" aria-hidden>{l}</span>
          ))}
        </span>
        <Chevron />
      </button>
      {open && createPortal(
        <div
          ref={menu}
          id={listId}
          className={`select-menu${place?.above ? " select-menu-above" : ""}`}
          role="listbox"
          aria-labelledby={ariaLabel ? undefined : labelId}
          aria-label={ariaLabel}
          style={place ? { top: place.top, left: place.left, minWidth: place.minWidth, maxWidth: place.maxWidth, maxHeight: place.maxHeight } : { top: 0, left: 0, visibility: "hidden" }}
          onMouseDown={(e) => e.preventDefault()}
        >
          {options.length === 0 && <div className="select-empty">No choices</div>}
          {options.map((o, i) => (
            <div
              key={o.value}
              id={optionId(i)}
              role="option"
              aria-selected={i === selected}
              aria-disabled={o.disabled || undefined}
              aria-labelledby={o.hint ? `${optionId(i)}-label` : undefined}
              aria-describedby={o.hint ? `${optionId(i)}-hint` : undefined}
              className={`select-option${i === active ? " select-option-active" : ""}${o.disabled ? " select-option-disabled" : ""}`}
              onMouseMove={(e) => {
                // The browser also sends a mouse move when the menu appears or scrolls under a
                // still pointer: that must not take the active row from the keyboard.
                if (e.movementX === 0 && e.movementY === 0) return;
                if (!o.disabled && i !== active) setActive(i);
              }}
              onClick={() => choose(i)}
            >
              <span className="select-option-text">
                <span className="select-option-label" id={`${optionId(i)}-label`}>{o.label}</span>
                {o.hint && <span className="select-option-hint" id={`${optionId(i)}-hint`}>{o.hint}</span>}
              </span>
              <span className="select-check" aria-hidden>
                {i === selected && <svg viewBox="0 0 16 16"><path d="M3.5 8.5l3 3 6-7" /></svg>}
              </span>
            </div>
          ))}
        </div>,
        document.body,
      )}
    </>
  );
}

export function Json({ value }: { value: unknown }) {
  let text: string;
  try {
    text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
  } catch {
    text = String(value);
  }
  return <pre className="code-block">{text}</pre>;
}

export function Facts({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="facts">
      {rows.filter(([, v]) => v !== undefined && v !== null && v !== "").map(([k, v]) => (
        <div className="fact" key={k}>
          <dt>{k}</dt>
          <dd>{v}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Chips({ items, mono }: { items: string[] | null | undefined; mono?: boolean }) {
  if (!items || !items.length) return <span className="muted">none</span>;
  return (
    <span className="chips">
      {items.map((i) => <span key={i} className={`chip${mono ? " mono" : ""}`}><Token text={i} /></span>)}
    </span>
  );
}

/** "View raw JSON": the API result as the CLI's --json prints it, with copy and download. */
export function RawJson({ value, label, filename }: { value: unknown; label?: string; filename?: string }) {
  const [copied, setCopied] = useState(false);
  const text = JSON.stringify(value ?? null, null, 2);
  return (
    <details className="raw">
      <summary>View raw JSON{label ? <span className="muted"> (as <code>{label} --json</code>)</span> : null}</summary>
      <div className="raw-actions">
        <Button small onClick={() => navigator.clipboard?.writeText(text).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); })}>{copied ? "Copied" : "Copy"}</Button>
        <Button small onClick={() => downloadText(text + "\n", filename ?? "bobos.json", "application/json")}>Download</Button>
      </div>
      <pre className="code-block">{text}</pre>
    </details>
  );
}

/** Save text as a file in the browser. */
export function downloadText(text: string, filename: string, type = "text/plain") {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type }));
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

/**
 * A token such as an image name, a path or NAME=value. It may break after / : . - = @ , and
 * not inside a name such as PIP_DISABLE_PIP_VERSION_CHECK, unless one part alone is wider
 * than its box.
 */
export function Token({ text, className }: { text: string; className?: string }) {
  const parts = text.split(/(?<=[/:.=@,-])/);
  return (
    <span className={`token${className ? ` ${className}` : ""}`}>
      {parts.map((p, i) => <Fragment key={i}>{p}{i < parts.length - 1 && <wbr />}</Fragment>)}
    </span>
  );
}
