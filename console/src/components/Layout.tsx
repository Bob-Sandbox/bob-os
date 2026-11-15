import { createContext, useContext, useState, type ReactNode } from "react";
import { Link, NavLink } from "react-router";
import type { Health } from "../lib/api";
import logoUrl from "../assets/bob-logo.png";
import { applyTheme, findTheme, savedTheme, themes } from "../theme/themes";
import { Select } from "./ui";

export const HealthContext = createContext<{ health?: Health; error?: Error }>({});
export const useHealth = () => useContext(HealthContext);

const NAV = [
  { to: "/", label: "Home", icon: "M4 11l8-7 8 7M6 9.5V20h12V9.5M10 20v-6h4v6" },
  { to: "/sessions", label: "Sessions", icon: "M4 5h16v10H8l-4 4z" },
  { to: "/agents", label: "Agents", icon: "M12 3l8 4.5v9L12 21l-8-4.5v-9z" },
  { to: "/environments", label: "Environments", icon: "M3 6h18v12H3zM3 10h18" },
  { to: "/apply", label: "Apply", icon: "M12 3v12M7 10l5 5 5-5M4 21h16" },
  { to: "/secrets", label: "Secrets", icon: "M7 11V8a5 5 0 0 1 10 0v3M5 11h14v10H5z" },
  { to: "/usage", label: "Usage", icon: "M4 20V10M10 20V4M16 20v-7M22 20H2" },
  { to: "/platform", label: "Platform", icon: "M4 4h16v6H4zM4 14h16v6H4zM8 7h.01M8 17h.01" },
];

/** The Bob logo, drawn through a mask in the theme's logo color (the file is white only). */
export function Logo({ size = 30, className = "" }: { size?: number; className?: string }) {
  return (
    <span
      className={`bob-mark ${className}`}
      role="img"
      aria-label="Bob"
      style={{ width: size, height: size, WebkitMaskImage: `url(${logoUrl})`, maskImage: `url(${logoUrl})` }}
    />
  );
}

function ThemeSwitcher() {
  const [id, setId] = useState(savedTheme().id);
  return (
    <div className="theme-switch">
      <Select
        value={id}
        onChange={(v) => {
          setId(v);
          applyTheme(findTheme(v));
        }}
        aria-label="Theme"
        options={themes.map((t) => ({ value: t.id, label: t.label }))}
      />
    </div>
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
      {health?.project && <span className="statusbar-item statusbar-optional mono">{health.project}</span>}
      {health?.backend && <span className="statusbar-item statusbar-optional">{health.backend} sandboxes</span>}
      {health?.runner === "fake" && <span className="statusbar-item statusbar-accent">fake runner</span>}
      <span className="statusbar-spacer" />
      <button type="button" className="statusbar-item statusbar-button" onClick={onSignOut} title="Forget the API token in this tab">Sign out</button>
    </footer>
  );
}

/** Hides the menu, or shows it again. The icon is a panel with an arrow. */
function NavToggle({ open, onClick }: { open: boolean; onClick: () => void }) {
  const label = open ? "Hide the menu" : "Show the menu";
  return (
    <button type="button" className="nav-toggle" onClick={onClick} aria-expanded={open} aria-label={label} title={label}>
      <svg viewBox="0 0 24 24" className="nav-icon" aria-hidden>
        <path d={`M4 5h16v14H4zM9 5v14${open ? "M16 9.5L13.5 12l2.5 2.5" : "M13.5 9.5L16 12l-2.5 2.5"}`} />
      </svg>
    </button>
  );
}

const NAV_KEY = "bobos.console.nav";

function savedNavOpen(): boolean {
  try {
    return localStorage.getItem(NAV_KEY) !== "closed";
  } catch {
    return true;
  }
}

export function Layout({ children, onSignOut }: { children: ReactNode; onSignOut: () => void }) {
  const [navOpen, setNavOpen] = useState(savedNavOpen);
  const toggleNav = () => {
    setNavOpen((open) => {
      try {
        localStorage.setItem(NAV_KEY, open ? "closed" : "open");
      } catch {
        // The choice is then kept for this page only.
      }
      return !open;
    });
  };
  return (
    <div className={`shell${navOpen ? "" : " nav-closed"}`}>
      <nav className="sidebar" aria-label="Main">
        <div className="sidebar-head">
          <Link to="/" className="brand" aria-label="Bob OS home">
            <Logo />
            <div className="brand-text">
              <span className="brand-name">Bob OS</span>
              <span className="brand-sub">Console</span>
            </div>
          </Link>
          <NavToggle open onClick={toggleNav} />
        </div>
        <ul className="nav">
          {NAV.map((n) => (
            <li key={n.to}>
              <NavLink to={n.to} end={n.to === "/"} className={({ isActive }) => `nav-link${isActive ? " active" : ""}`}>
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
      {!navOpen && (
        <div className="topbar">
          <NavToggle open={false} onClick={toggleNav} />
        </div>
      )}
      <main className="main">{children}</main>
      <StatusBar onSignOut={onSignOut} />
    </div>
  );
}
