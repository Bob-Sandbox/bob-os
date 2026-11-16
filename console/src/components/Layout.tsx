import { createContext, useContext, useId, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Link, NavLink } from "react-router";
import type { Health } from "../lib/api";
import { anyProject, canManageKeys, canManageProjects, canSeePlatform, hasMembers, LEGACY_CALLER, type Caller } from "../lib/access";
import { useAction, useApi, useAsync } from "../lib/hooks";
import logoUrl from "../assets/bob-logo.png";
import { applyTheme, findTheme, savedTheme, themes } from "../theme/themes";
import { Button, ErrorBox, Field, Modal, Select } from "./ui";

export const HealthContext = createContext<{ health?: Health; error?: Error }>({});
export const useHealth = () => useContext(HealthContext);

/** The caller of `GET /v1/me`. The pages render only after it is loaded. */
export const CallerContext = createContext<Caller>(LEGACY_CALLER);
export const useCaller = () => useContext(CallerContext);

const NAV: { to: string; label: string; icon: string; show?: (c: Caller) => boolean }[] = [
  { to: "/", label: "Home", icon: "M4 11l8-7 8 7M6 9.5V20h12V9.5M10 20v-6h4v6" },
  { to: "/sessions", label: "Sessions", icon: "M4 5h16v10H8l-4 4z" },
  { to: "/agents", label: "Agents", icon: "M12 3l8 4.5v9L12 21l-8-4.5v-9z" },
  { to: "/deployments", label: "Deployments", icon: "M12 7v5l3 2M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z" },
  { to: "/environments", label: "Environments", icon: "M3 6h18v12H3zM3 10h18" },
  { to: "/memory", label: "Memory", icon: "M5 6c0-1.7 3.1-3 7-3s7 1.3 7 3-3.1 3-7 3-7-1.3-7-3zM5 6v12c0 1.7 3.1 3 7 3s7-1.3 7-3V6M5 12c0 1.7 3.1 3 7 3s7-1.3 7-3" },
  { to: "/apply", label: "Apply", icon: "M12 3v12M7 10l5 5 5-5M4 21h16" },
  { to: "/secrets", label: "Secrets", icon: "M7 11V8a5 5 0 0 1 10 0v3M5 11h14v10H5z" },
  { to: "/members", label: "Members", icon: "M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM2.5 20a6.5 6.5 0 0 1 13 0M16 4.2a3.5 3.5 0 0 1 0 6.6M18.5 14a6.5 6.5 0 0 1 3 6", show: canManageKeys },
  { to: "/usage", label: "Usage", icon: "M4 20V10M10 20V4M16 20v-7M22 20H2" },
  { to: "/platform", label: "Platform", icon: "M4 4h16v6H4zM4 14h16v6H4zM8 7h.01M8 17h.01", show: canSeePlatform },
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

const NEW_PROJECT = "\u0000new";
const PROJECT_NAME = /^[a-z0-9](?:-?[a-z0-9])*$/;

/** The project list of the installation key and admin keys: switches the project of the console. */
function ProjectSwitcher({ caller, onSwitch, inStatusBar = false }: { caller: Caller; onSwitch: (project: string) => void; inStatusBar?: boolean }) {
  const api = useApi();
  const projects = useAsync(() => api.projects(), [caller.project]);
  const [creating, setCreating] = useState(false);
  const live = (projects.data ?? []).filter((p) => !p.archived);
  const names = live.some((p) => p.name === caller.project) ? live.map((p) => p.name) : [caller.project, ...live.map((p) => p.name)];
  return (
    <div className={inStatusBar ? "statusbar-switch" : "project-switch"}>
      {!inStatusBar && <span className="sidebar-label">Project</span>}
      <Select
        value={caller.project}
        onChange={(v) => (v === NEW_PROJECT ? setCreating(true) : onSwitch(v))}
        aria-label="Project"
        options={[...names.map((n) => ({ value: n, label: n })), { value: NEW_PROJECT, label: "New project…" }]}
      />
      {creating && <NewProjectDialog onClose={() => setCreating(false)} onCreated={(name) => { setCreating(false); onSwitch(name); }} />}
    </div>
  );
}

function NewProjectDialog({ onClose, onCreated }: { onClose: () => void; onCreated: (name: string) => void }) {
  const api = useApi();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const create = useAction();
  const ok = name.length <= 40 && PROJECT_NAME.test(name);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ok) return;
    const p = await create.run(() => api.createProject(name, description.trim() || undefined));
    if (p) onCreated(p.name);
  };
  return (
    <Modal title="New project" onClose={onClose} footer={
      <>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="primary" type="submit" form="new-project" disabled={!ok || create.busy}>{create.busy ? "Creating…" : "Create"}</Button>
      </>
    }>
      <form id="new-project" className="stack" onSubmit={submit}>
        <Field label="Name" hint={name && !ok ? "Lowercase letters, digits and single dashes." : undefined}>
          <input className="mono" value={name} onChange={(e) => setName(e.target.value.toLowerCase())} placeholder="payments" autoComplete="off" spellCheck={false} />
        </Field>
        <Field label="Description" hint="Optional.">
          <input value={description} onChange={(e) => setDescription(e.target.value)} />
        </Field>
      </form>
      <ErrorBox error={create.error} title="The project was not created" />
    </Modal>
  );
}

/** The small icons of the status bar, one for each kind of item. */
const BAR_ICONS = {
  version: "M3 12V4h8l10 10-8 8zM7.5 7.5h.01",
  project: "M3 6h6l2 2h10v11H3z",
  member: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 20c0-4 4-6 8-6s8 2 8 6",
  key: "M16 12a4 4 0 1 0-3.5-2L4 18.5V21h3v-2h2v-2h2l2-2.2A4 4 0 0 0 16 12z",
  stack: "M12 3l9 5-9 5-9-5zM3 13l9 5 9-5",
  sandbox: "M12 3l8 4.5v9L12 21l-8-4.5v-9zM4 7.5l8 4.5 8-4.5M12 12v9",
  fake: "M9 3h6M10 3v6l-5 10a1 1 0 0 0 1 2h12a1 1 0 0 0 1-2l-5-10V3",
  signOut: "M10 4H5v16h5M15 8l4 4-4 4M19 12H9",
};

function BarIcon({ name }: { name: keyof typeof BAR_ICONS }) {
  return <svg viewBox="0 0 24 24" className="statusbar-icon" aria-hidden><path d={BAR_ICONS[name]} /></svg>;
}

/** One item of the status bar. On hover or focus, a small card above it says what the item is. */
function BarItem({ title, info, className = "", children }: { title: string; info: ReactNode; className?: string; children: ReactNode }) {
  const id = useId();
  const item = useRef<HTMLSpanElement>(null);
  const [at, setAt] = useState<{ left: number; bottom: number }>();
  const show = () => {
    const box = item.current?.getBoundingClientRect();
    if (box) setAt({ left: Math.max(8, Math.min(box.left, window.innerWidth - 288)), bottom: window.innerHeight - box.top + 6 });
  };
  const hide = () => setAt(undefined);
  return (
    <span ref={item} className={`statusbar-item ${className}`} tabIndex={0} aria-describedby={at ? id : undefined}
      onMouseEnter={show} onMouseLeave={hide} onMouseDown={hide} onFocus={show} onBlur={hide}>
      {children}
      {at && createPortal(
        <div id={id} role="tooltip" className="bar-tip" style={{ left: at.left, bottom: at.bottom }}>
          <div className="bar-tip-title">{title}</div>
          <div>{info}</div>
        </div>,
        document.body,
      )}
    </span>
  );
}

function StatusBar({ onSignOut, onSwitchProject }: { onSignOut: () => void; onSwitchProject: (project: string) => void }) {
  const { health, error } = useHealth();
  const caller = useContext(CallerContext);
  const ok = health && health.database === "ok" && health.engine === "ok";
  return (
    <footer className="statusbar">
      <BarItem title="Health" info={error ? error.message : health ? `Database: ${health.database}. Container engine: ${health.engine}.` : "The console is asking the server."}>
        <span className={`status-dot ${error ? "bad" : ok ? "good" : health ? "warn" : ""}`} aria-hidden />
        {error ? "Bob OS is not reachable" : health ? (ok ? "Healthy" : `Database ${health.database}, engine ${health.engine}`) : "Checking…"}
      </BarItem>
      {health && <BarItem className="mono" title="Version" info="The version of this Bob OS server."><BarIcon name="version" />{health.version}</BarItem>}
      {hasMembers(caller) && (
        <BarItem className={canManageProjects(caller) ? "statusbar-project" : "mono"} title="Project"
          info={canManageProjects(caller) ? "The project you work in. Click to switch to another project." : "The project of your key. Its agents, sessions and secrets are separate from other projects."}>
          <BarIcon name="project" />
          {canManageProjects(caller) ? <ProjectSwitcher caller={caller} onSwitch={onSwitchProject} inStatusBar /> : caller.project}
        </BarItem>
      )}
      {hasMembers(caller) && (
        <BarItem title={caller.installation ? "Installation key" : anyProject(caller) ? "Admin" : "Member"}
          info={caller.installation
            ? "You are signed in with the master key of this installation. It can do everything an admin can do."
            : anyProject(caller)
              ? `You are signed in as ${caller.member.name}, an admin of this installation. You work in every project.`
              : `You are signed in as ${caller.member.name}, ${caller.role === "admin" ? "an admin" : "a member"} of this project.`}>
          <BarIcon name={caller.installation ? "key" : "member"} />
          {caller.installation ? "installation key" : `${caller.member.name} · ${caller.role}`}
        </BarItem>
      )}
      {health?.project && <BarItem className="statusbar-optional mono" title="Stack" info="The name of the Bob OS installation that this console talks to."><BarIcon name="stack" />{health.project}</BarItem>}
      {health?.backend && <BarItem className="statusbar-optional" title="Sandbox backend" info="How this server runs the sandbox of each session."><BarIcon name="sandbox" />{health.backend}</BarItem>}
      {health?.runner === "fake" && <BarItem className="statusbar-accent" title="Fake runner" info="Sessions do not run real Bob here. This is a test setting."><BarIcon name="fake" />fake runner</BarItem>}
      <span className="statusbar-spacer" />
      <button type="button" className="statusbar-item statusbar-button" onClick={onSignOut} title="Forget the API token in this tab"><BarIcon name="signOut" />Sign out</button>
    </footer>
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

export function Layout({ children, caller, onSignOut, onSwitchProject }: { children: ReactNode; caller?: Caller; onSignOut: () => void; onSwitchProject: (project: string) => void }) {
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
          {navOpen ? (
            <button type="button" className="nav-toggle" onClick={toggleNav} aria-expanded aria-label="Collapse the menu" title="Collapse the menu">
              <svg viewBox="0 0 24 24" className="nav-icon" aria-hidden><path d="M4 5h16v14H4zM9 5v14M16 9.5L13.5 12l2.5 2.5" /></svg>
            </button>
          ) : (
            // The collapsed menu shows only the logo, and the logo expands the menu.
            <button type="button" className="brand-expand" onClick={toggleNav} aria-expanded={false} aria-label="Expand the menu" title="Expand the menu">
              <Logo />
            </button>
          )}
        </div>
        {caller && canManageProjects(caller) && <ProjectSwitcher caller={caller} onSwitch={onSwitchProject} />}
        <ul className="nav">
          {NAV.filter((n) => !n.show || (caller && n.show(caller))).map((n) => (
            <li key={n.to}>
              <NavLink to={n.to} end={n.to === "/"} title={navOpen ? undefined : n.label} className={({ isActive }) => `nav-link${isActive ? " active" : ""}`}>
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
      <StatusBar onSignOut={onSignOut} onSwitchProject={onSwitchProject} />
    </div>
  );
}
