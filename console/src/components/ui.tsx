import { Fragment, useEffect, useRef, useState, type ButtonHTMLAttributes, type ReactNode } from "react";
import { Logo } from "./Layout";
import { ApiError } from "../lib/api";
import { sessionStatus } from "../lib/format";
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
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    ref.current?.querySelector<HTMLElement>("input, textarea, select, button.btn-primary")?.focus();
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);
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

export function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <label className="field">
      <span className="field-label">{label}</span>
      {children}
      {hint && <span className="field-hint">{hint}</span>}
    </label>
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
