import { createContext, useContext, useState, type ReactNode } from "react";
import { NavLink } from "react-router";
import type { Health } from "../lib/api";
import { applyTheme, findTheme, savedTheme, themes } from "../theme/themes";

export const HealthContext = createContext<{ health?: Health; error?: Error }>({});
export const useHealth = () => useContext(HealthContext);

const NAV = [
  { to: "/sessions", label: "Sessions", icon: "M4 5h16v10H8l-4 4z" },
  { to: "/agents", label: "Agents", icon: "M12 3l8 4.5v9L12 21l-8-4.5v-9z" },
  { to: "/environments", label: "Environments", icon: "M3 6h18v12H3zM3 10h18" },
  { to: "/apply", label: "Apply", icon: "M12 3v12M7 10l5 5 5-5M4 21h16" },
  { to: "/secrets", label: "Secrets", icon: "M7 11V8a5 5 0 0 1 10 0v3M5 11h14v10H5z" },
  { to: "/usage", label: "Usage", icon: "M4 20V10M10 20V4M16 20v-7M22 20H2" },
  { to: "/platform", label: "Platform", icon: "M4 4h16v6H4zM4 14h16v6H4zM8 7h.01M8 17h.01" },
];

export function Logo() {
  return (
    <svg className="logo-mark" viewBox="0 0 32 32" aria-hidden>
      <defs>
        <linearGradient id="bob-grad" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="var(--accent-from)" />
          <stop offset="1" stopColor="var(--accent-to)" />
        </linearGradient>
      </defs>
      <path d="M9 6h8.5a5 5 0 0 1 3.2 8.8A5.3 5.3 0 0 1 18 25H9z" fill="url(#bob-grad)" />
      <path d="M13 10v4h4a2 2 0 0 0 0-4zm0 7.5V21h4.6a1.9 1.9 0 0 0 0-3.8z" fill="var(--bg-panel)" />
    </svg>
  );
}

function ThemeSwitcher() {
  const [id, setId] = useState(savedTheme().id);
  return (
    <label className="theme-switch">
      <span className="sr-only">Theme</span>
      <select
        value={id}
        onChange={(e) => {
          setId(e.target.value);
          applyTheme(findTheme(e.target.value));
        }}
        aria-label="Theme"
      >
        {themes.map((t) => <option key={t.id} value={t.id}>{t.label}{t.derived ? " (derived)" : ""}</option>)}
      </select>
    </label>
  );
}

function StatusBar({ onSignOut }: { onSignOut: () => void }) {
  const { health, error } = useHealth();
  const ok = health && health.database === "ok" && health.engine === "ok";
  return (
    <footer className="statusbar">
      <span className="statusbar-item" title={error ? error.message : health ? `database ${health.database}, engine ${health.engine}` : ""}>
        <span className={`status-dot ${error ? "bad" : ok ? "good" : health ? "warn" : ""}`} aria-hidden />
        {error ? "Bob OS is not reachable" : health ? (ok ? "Healthy" : `Database ${health.database}, engine ${health.engine}`) : "Checking…"}
      </span>
      {health && <span className="statusbar-item mono">Bob OS {health.version}</span>}
      {health?.project && <span className="statusbar-item mono">{health.project}</span>}
      {health?.backend && <span className="statusbar-item">{health.backend} sandboxes</span>}
      {health?.runner === "fake" && <span className="statusbar-item statusbar-accent">fake runner</span>}
      <span className="statusbar-spacer" />
      <button type="button" className="statusbar-item statusbar-button" onClick={onSignOut} title="Forget the API token in this tab">Sign out</button>
    </footer>
  );
}

export function Layout({ children, onSignOut }: { children: ReactNode; onSignOut: () => void }) {
  return (
    <div className="shell">
      <nav className="sidebar" aria-label="Main">
        <div className="brand">
          <Logo />
          <div className="brand-text">
            <span className="brand-name">Bob OS</span>
            <span className="brand-sub">Console</span>
          </div>
        </div>
        <ul className="nav">
          {NAV.map((n) => (
            <li key={n.to}>
              <NavLink to={n.to} className={({ isActive }) => `nav-link${isActive ? " active" : ""}`}>
                <svg viewBox="0 0 24 24" className="nav-icon" aria-hidden><path d={n.icon} /></svg>
                <span>{n.label}</span>
              </NavLink>
            </li>
          ))}
        </ul>
        <div className="sidebar-foot">
          <ThemeSwitcher />
        </div>
      </nav>
      <main className="main">{children}</main>
      <StatusBar onSignOut={onSignOut} />
    </div>
  );
}
