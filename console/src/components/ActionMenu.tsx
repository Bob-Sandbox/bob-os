import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { placeMenu } from "../lib/select";

export interface MenuItem {
  label: string;
  onSelect: () => void;
  /** Why the item cannot be chosen; the item is then disabled and shows this as its title. */
  disabled?: string | boolean;
  danger?: boolean;
}

/**
 * A "…" button that opens a small menu of actions. The menu is in a portal with fixed position,
 * so a table's scroll box cannot clip it. A click on the button does not reach the row under it.
 */
export function ActionMenu({ label, items }: { label: string; items: MenuItem[] }) {
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState<{ top: number; left: number }>();
  const button = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    if (!open) return;
    const b = button.current?.getBoundingClientRect();
    const m = menu.current;
    if (!b || !m) return;
    const width = Math.max(m.offsetWidth, 160);
    // Right-aligned with the button: the button sits at the end of a row.
    const rect = { top: b.top, bottom: b.bottom, left: b.right - width, width };
    const p = placeMenu(rect, m.scrollHeight, width, { width: document.documentElement.clientWidth, height: window.innerHeight });
    setAt({ top: p.top, left: p.left });
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const close = (e: Event) => {
      const t = e.target as Node;
      if (!menu.current?.contains(t) && !button.current?.contains(t)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        setOpen(false);
        button.current?.focus();
      }
    };
    const onScroll = () => setOpen(false);
    document.addEventListener("pointerdown", close, true);
    document.addEventListener("keydown", onKey, true);
    window.addEventListener("scroll", onScroll, true);
    return () => {
      document.removeEventListener("pointerdown", close, true);
      document.removeEventListener("keydown", onKey, true);
      window.removeEventListener("scroll", onScroll, true);
    };
  }, [open]);

  // Focus the first item once the menu is placed and visible.
  useEffect(() => {
    if (open && at) menu.current?.querySelector<HTMLElement>("button:not(:disabled)")?.focus();
  }, [open, at]);

  return (
    <>
      <button ref={button} type="button" className="icon-btn menu-trigger" aria-label={label} aria-haspopup="menu" aria-expanded={open}
        onClick={(e) => { e.stopPropagation(); setOpen((o) => !o); }}>
        <svg viewBox="0 0 24 24" aria-hidden><circle cx="5" cy="12" r="1.6" /><circle cx="12" cy="12" r="1.6" /><circle cx="19" cy="12" r="1.6" /></svg>
      </button>
      {open && createPortal(
        <div ref={menu} role="menu" aria-label={label} className="action-menu"
          style={at ? { top: at.top, left: at.left } : { top: 0, left: 0, visibility: "hidden" }}
          onClick={(e) => e.stopPropagation()}>
          {items.map((item) => (
            <button key={item.label} type="button" role="menuitem" className={`action-menu-item${item.danger ? " action-menu-danger" : ""}`}
              disabled={!!item.disabled} title={typeof item.disabled === "string" ? item.disabled : undefined}
              onClick={() => { setOpen(false); item.onSelect(); }}>
              {item.label}
            </button>
          ))}
        </div>,
        document.body,
      )}
    </>
  );
}
