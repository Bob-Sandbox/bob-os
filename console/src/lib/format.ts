import type { Session } from "./api";

export function money(n: unknown, digits = 2): string {
  if (typeof n !== "number" || !Number.isFinite(n)) return "$0.00";
  if (n > 0 && n < 0.01 && digits === 2) return `$${n.toFixed(4)}`;
  return `$${n.toFixed(digits)}`;
}

export function ago(iso?: string | null, now: number = Date.now()): string {
  if (!iso) return "";
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return iso;
  const s = Math.round((now - t) / 1000);
  if (s < 10) return "just now";
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}

export function dateTime(iso?: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

/** A date and time without the year and the seconds, such as "Nov 16, 09:00". */
export function shortDateTime(iso?: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

export function time(iso?: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function duration(ms?: number | null): string {
  if (typeof ms !== "number" || !Number.isFinite(ms)) return "";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const s = ms / 1000;
  if (s < 60) return `${s.toFixed(1)} s`;
  const m = Math.floor(s / 60);
  return `${m} min ${Math.round(s - m * 60)} s`;
}

export type Tone = "running" | "idle" | "waiting" | "ended" | "error";

/** The state a user sees: running, idle, awaiting approval, or ended. */
export function sessionStatus(s: Pick<Session, "state" | "reason">): { label: string; tone: Tone } {
  if (s.state === "running") return { label: "Running", tone: "running" };
  if (s.state === "ended") return { label: "Ended", tone: "ended" };
  if (s.reason === "awaiting_approval") return { label: "Awaiting approval", tone: "waiting" };
  if (s.reason === "error") return { label: "Idle (failed)", tone: "error" };
  return { label: "Idle", tone: "idle" };
}

export function shortId(id: string): string {
  return id.length > 18 ? `${id.slice(0, 18)}…` : id;
}
