import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router";
import { ActivityChart, Sparkline } from "../components/charts";
import { Logo, useCaller, useHealth } from "../components/Layout";
import { Button, ErrorBox, StatePill } from "../components/ui";
import type { Session } from "../lib/api";
import { steerBlock } from "../lib/access";
import { ago, money } from "../lib/format";
import { agentsAtAGlance, approvalPreview, greeting, isFirstRun, keyNumbers, latestSessions, needsYou, type AgentGlance, type Attention, type KeyNumbers } from "../lib/home";
import { useAction, useApi, useAsync } from "../lib/hooks";
import { NewSessionDialog } from "./Sessions";

const sessionLink = (s: Session) => `/sessions/${encodeURIComponent(s.id)}`;

/** The landing page: what needs you, the key numbers, quick actions and what Bob is doing. */
export function Home() {
  const api = useApi();
  const navigate = useNavigate();
  const sessions = useAsync(() => api.sessions({ limit: 500 }), [], { pollMs: 5000 });
  const agents = useAsync(() => api.agents(), [], { pollMs: 15000 });
  const envs = useAsync(() => api.environments(), [], { pollMs: 15000 });
  const secrets = useAsync(() => api.usableSecrets(), [], { pollMs: 15000 });
  const [starting, setStarting] = useState<{ agent?: string } | null>(null);

  const ready = sessions.data && agents.data && envs.data;
  const firstRun = ready ? isFirstRun(agents.data!, sessions.data!) : false;
  const latest = sessions.data ? latestSessions(sessions.data, 1)[0] : undefined;
  const numbers = ready ? keyNumbers(sessions.data!, agents.data!, envs.data!) : undefined;

  // Keyboard shortcuts of the quick actions: never while typing or with a dialog open.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || e.defaultPrevented) return;
      const t = e.target as HTMLElement | null;
      if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
      if (document.querySelector(".modal")) return;
      const go: Record<string, () => void> = {
        n: () => setStarting({}),
        a: () => navigate("/agents/new"),
        f: () => navigate("/apply"),
        s: () => navigate("/secrets"),
        l: () => latest && navigate(sessionLink(latest)),
      };
      const action = go[e.key];
      if (action) {
        e.preventDefault();
        action();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [navigate, latest]);

  const error = sessions.error ?? agents.error ?? envs.error;
  return (
    <div className="page home">
      <Hero />
      {error && !ready && <ErrorBox error={error} title="Cannot load the dashboard" onRetry={() => { sessions.reload(); agents.reload(); envs.reload(); }} />}
      {!ready ? (
        !error && <HomeSkeleton />
      ) : firstRun ? (
        <FirstRun hasKey={secrets.data?.some((s) => s.name === "BOB_API_KEY")} onStart={() => setStarting({})} />
      ) : (
        <>
          <NeedsYou items={needsYou(sessions.data!, envs.data!, secrets.data)} onDecided={sessions.reload} />
          <KeyNumbersRow k={numbers!} />
          <QuickActions latest={latest} onNew={() => setStarting({})} />
          <div className="home-split">
            <LiveActivity sessions={latestSessions(sessions.data!, 8)} />
            <section className="card home-card" aria-labelledby="home-chart">
              <SectionHead id="home-chart" title="Last 14 days" link={{ to: "/usage", label: "Usage" }} />
              <ActivityChart days={numbers!.byDay} money={money} />
              <PeriodTotals days={numbers!.byDay} />
            </section>
          </div>
          <AgentsGlance list={agentsAtAGlance(agents.data!, sessions.data!)} onStart={(agent) => setStarting({ agent })} />
        </>
      )}
      {starting && <NewSessionDialog defaultAgent={starting.agent} onClose={() => setStarting(null)} />}
    </div>
  );
}

function KeyNumbersRow({ k }: { k: KeyNumbers }) {
  const sessionsSeries = k.byDay.map((d) => d.sessions);
  const costSeries = k.byDay.map((d) => d.cost);
  return (
    <section aria-labelledby="home-numbers">
      <h2 id="home-numbers" className="sr-only">Key numbers</h2>
      <div className="home-tiles">
        <Tile label="Running now" value={String(k.running)} hint={k.running ? "Bob is working" : "Nothing running"} live={k.running > 0} to="/sessions?state=running" />
        <Tile label="Sessions today" value={String(k.sessionsToday)} hint="started since midnight" series={sessionsSeries} />
        <Tile label="Cost today" value={money(k.costToday)} hint="sessions started today" series={costSeries} />
        <Tile label="Cost, 7 days" value={money(k.cost7d)} hint="this week so far" series={costSeries.slice(-7)} />
        <Tile label="Agents" value={String(k.agents)} hint="ready to run" to="/agents" />
        <Tile label="Environments" value={String(k.environments)} hint={`${k.environmentsReady} ready`} to="/environments" />
      </div>
    </section>
  );
}

function AgentsGlance({ list, onStart }: { list: AgentGlance[]; onStart: (agent: string) => void }) {
  if (!list.length) return null;
  return (
    <section aria-labelledby="home-agents">
      <SectionHead id="home-agents" title="Agents" link={list.length > 6 ? { to: "/agents", label: `All ${list.length} agents` } : { to: "/agents", label: "All agents" }} />
      <div className="agent-cards">
        {list.slice(0, 6).map((g) => (
          <article key={g.agent.id} className="agent-card">
            <div className="agent-card-head">
              <Link className="agent-card-name mono" to={`/agents/${encodeURIComponent(g.agent.id)}`}>{g.agent.id}</Link>
              <span className="agent-card-version mono">v{g.agent.version}</span>
            </div>
            <p className="agent-card-desc" title={g.agent.description || undefined}>{g.agent.description || <span className="muted">No description</span>}</p>
            <div className="agent-card-foot">
              <dl className="agent-card-meta">
                <div><dt>Last run</dt><dd>{g.lastRun ? ago(g.lastRun) : "never"}</dd></div>
                <div><dt>Sessions</dt><dd className="mono">{g.sessions}</dd></div>
                <div><dt>Cost</dt><dd className="mono">{money(g.cost)}</dd></div>
              </dl>
              <Button small onClick={() => onStart(g.agent.id)} aria-label={`Start a session with ${g.agent.id}`}>Start</Button>
            </div>
          </article>
        ))}
      </div>
    </section>
  );
}

/** The totals of the chart's days, under the chart. */
function PeriodTotals({ days }: { days: KeyNumbers["byDay"] }) {
  const sessions = days.reduce((n, d) => n + d.sessions, 0);
  const turns = days.reduce((n, d) => n + d.turns, 0);
  const cost = days.reduce((n, d) => n + d.cost, 0);
  const busiest = days.reduce((a, d) => (d.sessions > a.sessions ? d : a), days[0]);
  const [y, m, d] = (busiest?.key ?? "").split("-").map(Number);
  const busiestLabel = busiest && busiest.sessions ? new Date(y, m - 1, d).toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" }) : "none";
  return (
    <dl className="period-totals">
      <div><dt>Sessions</dt><dd className="mono">{sessions}</dd></div>
      <div><dt>Turns</dt><dd className="mono">{turns}</dd></div>
      <div><dt>Cost</dt><dd className="mono">{money(cost)}</dd></div>
      <div><dt>Busiest day</dt><dd>{busiestLabel}</dd></div>
    </dl>
  );
}

function SectionHead({ id, title, link, count }: { id: string; title: string; link?: { to: string; label: string }; count?: number }) {
  return (
    <div className="home-section-head">
      <h2 id={id} className="home-h2">{title}{count ? <span className="home-count">{count}</span> : null}</h2>
      {link && <Link className="home-more" to={link.to}>{link.label} <span aria-hidden>→</span></Link>}
    </div>
  );
}

function Hero() {
  const { health, error } = useHealth();
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), 60_000);
    return () => clearInterval(t);
  }, []);
  const ok = health && health.database === "ok" && health.engine === "ok";
  return (
    <header className="home-hero">
      <Link to="/" className="home-hero-mark" aria-label="Home"><Logo size={40} /></Link>
      <div className="home-hero-text">
        <h1 className="home-greeting">{greeting(now)}</h1>
        <ul className="home-facts" aria-label="Stack">
          <li><span className={`status-dot ${error ? "bad" : ok ? "good" : health ? "warn" : ""}`} aria-hidden />{error ? "Not reachable" : health ? (ok ? "Healthy" : "Degraded") : "Checking"}</li>
          {health && <li className="mono">Bob OS {health.version}</li>}
          {health?.project && <li className="mono">{health.project}</li>}
          {health?.backend && <li>{health.backend} sandboxes</li>}
        </ul>
      </div>
    </header>
  );
}

function Tile({ label, value, hint, series, live, to }: { label: string; value: string; hint: string; series?: number[]; live?: boolean; to?: string }) {
  const body = (
    <>
      <span className="tile-label">{live && <span className="live-dot" aria-hidden />}{label}</span>
      <span className="tile-value">{value}</span>
      <span className="tile-hint">{hint}</span>
      {series ? <Sparkline values={series} /> : <span className="sparkline-space" aria-hidden />}
    </>
  );
  return to ? <Link to={to} className="tile tile-link">{body}</Link> : <div className="tile">{body}</div>;
}

const ICONS: Record<string, ReactNode> = {
  session: <path d="M4 5h16v10H9l-5 4z" />,
  agent: <path d="M12 3l8 4.5v9L12 21l-8-4.5v-9zM12 8v8M8 12h8" />,
  apply: <path d="M12 3v12M7 10l5 5 5-5M4 21h16" />,
  secret: <path d="M7 11V8a5 5 0 0 1 10 0v3M5 11h14v10H5zM12 15v2" />,
  latest: <path d="M12 7v5l3 2M21 12a9 9 0 1 1-9-9 9 9 0 0 1 9 9z" />,
};

function QuickActions({ latest, onNew }: { latest?: Session; onNew: () => void }) {
  const tiles: { key: string; icon: string; label: string; hint: string; to?: string; onClick?: () => void; disabled?: boolean }[] = [
    { key: "n", icon: "session", label: "New session", hint: "Give an agent a task", onClick: onNew },
    { key: "a", icon: "agent", label: "Create agent", hint: "A form or a template", to: "/agents/new" },
    { key: "f", icon: "apply", label: "Apply files", hint: "Folders or YAML", to: "/apply" },
    { key: "s", icon: "secret", label: "Add secret", hint: "Keys for the vault", to: "/secrets" },
    { key: "l", icon: "latest", label: "Open latest", hint: latest ? latest.title || "Untitled session" : "No session yet", to: latest ? sessionLink(latest) : undefined, disabled: !latest },
  ];
  return (
    <section aria-labelledby="home-actions">
      <h2 id="home-actions" className="sr-only">Quick actions</h2>
      <div className="actions">
        {tiles.map((t) => {
          const inner = (
            <>
              <svg viewBox="0 0 24 24" className="action-icon" aria-hidden>{ICONS[t.icon]}</svg>
              <span className="action-text">
                <span className="action-label">{t.label}</span>
                <span className="action-hint">{t.hint}</span>
              </span>
              <kbd className="action-key" aria-hidden>{t.key}</kbd>
            </>
          );
          const shortcut = `Shortcut ${t.key.toUpperCase()}`;
          if (t.disabled) return <span key={t.key} className="action disabled" aria-disabled="true">{inner}</span>;
          return t.to
            ? <Link key={t.key} to={t.to} className="action" aria-keyshortcuts={t.key} title={shortcut}>{inner}</Link>
            : <button key={t.key} type="button" className="action" onClick={t.onClick} aria-keyshortcuts={t.key} title={shortcut}>{inner}</button>;
        })}
      </div>
    </section>
  );
}

function NeedsYou({ items, onDecided }: { items: Attention[]; onDecided: () => void }) {
  const [showAll, setShowAll] = useState(false);
  if (!items.length) {
    return (
      <div className="all-clear" role="status">
        <svg viewBox="0 0 24 24" aria-hidden><path d="M5 12.5l4.5 4.5L19 7.5" /></svg>
        Nothing needs you. Bob will ask here when it does.
      </div>
    );
  }
  // Approvals, the key and failed builds each get a row; sessions that stopped are one row.
  const single = items.filter((i) => i.kind !== "failed" && i.kind !== "limit");
  const stopped = items.filter((i): i is Extract<Attention, { kind: "failed" | "limit" }> => i.kind === "failed" || i.kind === "limit");
  const shown = showAll ? single : single.slice(0, 4);
  return (
    <section className="needs" aria-labelledby="home-needs">
      <SectionHead id="home-needs" title="Needs you" count={items.length} />
      <ul className="needs-list">
        {shown.map((item, i) => <NeedRow key={rowKey(item, i)} item={item} onDecided={onDecided} />)}
        {stopped.length > 0 && <StoppedRow items={stopped} />}
      </ul>
      {single.length > shown.length && <Button small onClick={() => setShowAll(true)}>Show {single.length - shown.length} more</Button>}
    </section>
  );
}

/** Sessions that stopped on an error or a limit: one row, the newest few linked. */
function StoppedRow({ items }: { items: Extract<Attention, { kind: "failed" | "limit" }>[] }) {
  const errors = items.filter((i) => i.kind === "failed").length;
  const limits = items.length - errors;
  const what = errors && limits ? `: ${errors} on an error, ${limits} at a limit` : errors ? " on an error" : " at a limit of the agent";
  return (
    <li className={`need ${errors ? "need-error" : "need-limit"}`}>
      <div className="need-main">
        <div className="need-title">{items.length} session{items.length === 1 ? "" : "s"} stopped{what}</div>
        <div className="need-sub need-links">
          {items.slice(0, 3).map((i) => (
            <Link key={i.session.id} to={sessionLink(i.session)} title={i.session.title || i.session.id}>
              {i.session.title || "Untitled session"}<span className="muted"> · {ago(i.session.updated_at)}</span>
            </Link>
          ))}
        </div>
      </div>
      <div className="need-actions"><Link className="need-open" to="/sessions?state=idle">Review</Link></div>
    </li>
  );
}

function rowKey(item: Attention, i: number): string {
  if (item.kind === "approval") return `a-${item.session.id}-${item.approval.id}`;
  if (item.kind === "failed" || item.kind === "limit") return `${item.kind}-${item.session.id}`;
  if (item.kind === "build-failed") return `b-${item.environment.name}`;
  return `${item.kind}-${i}`;
}

function NeedRow({ item, onDecided }: { item: Attention; onDecided: () => void }) {
  const api = useApi();
  const caller = useCaller();
  const action = useAction();
  const [done, setDone] = useState<string>();
  if (item.kind === "approval") {
    const s = item.session;
    const block = steerBlock(caller, s);
    const preview = approvalPreview(item.approval.input);
    const decide = (d: "allow" | "deny") =>
      action.run(async () => {
        await api.decide(s.id, item.approval.id, d);
        setDone(d === "allow" ? "Allowed" : "Denied");
        onDecided();
      });
    return (
      <li className="need need-approval">
        <div className="need-main">
          <div className="need-title"><span className="mono">{s.agent}</span> asks to use <span className="mono strong">{item.approval.tool || "a tool"}</span></div>
          {preview && <code className="need-preview" title={preview}>{preview}</code>}
          <div className="need-sub"><Link to={sessionLink(s)}>{s.title || "Untitled session"}</Link> · waiting {ago(s.updated_at).replace(" ago", "")}</div>
          {action.error && <div className="error-text small">{action.error.message}</div>}
        </div>
        <div className="need-actions">
          {done ? <span className="muted">{done}</span> : (
            <>
              <Button small variant="primary" onClick={() => decide("allow")} disabled={action.busy || !item.approval.id || !!block} title={block}>Allow</Button>
              <Button small variant="danger" onClick={() => decide("deny")} disabled={action.busy || !item.approval.id || !!block} title={block}>Deny</Button>
            </>
          )}
          <Link className="need-open" to={sessionLink(s)}>Open</Link>
        </div>
      </li>
    );
  }
  if (item.kind === "no-key") {
    return (
      <li className="need need-key">
        <div className="need-main">
          <div className="need-title"><span className="mono">BOB_API_KEY</span> is missing</div>
          <div className="need-sub">Sessions cannot start without your Bob API key.</div>
        </div>
        <div className="need-actions"><Link className="btn btn-primary btn-small" to="/secrets">Set it</Link></div>
      </li>
    );
  }
  if (item.kind === "build-failed") {
    const e = item.environment;
    return (
      <li className="need need-error">
        <div className="need-main">
          <div className="need-title">Environment <span className="mono">{e.name}</span> failed to build</div>
          <div className="need-sub">Sessions cannot use it until its image builds. {ago(e.updated_at)}</div>
        </div>
        <div className="need-actions"><Link className="need-open" to={`/environments/${encodeURIComponent(e.name)}`}>See the build log</Link></div>
      </li>
    );
  }
  const s = item.session;
  return (
    <li className={`need ${item.kind === "failed" ? "need-error" : "need-limit"}`}>
      <div className="need-main">
        <div className="need-title"><Link to={sessionLink(s)}>{s.title || "Untitled session"}</Link> {item.kind === "failed" ? "stopped on an error" : "reached a limit of its agent"}</div>
        <div className="need-sub"><span className="mono">{s.agent}</span> · {ago(s.updated_at)}</div>
      </div>
      <div className="need-actions"><Link className="need-open" to={sessionLink(s)}>Open</Link></div>
    </li>
  );
}

function LiveActivity({ sessions }: { sessions: Session[] }) {
  return (
    <section className="card home-card" aria-labelledby="home-live">
      <SectionHead id="home-live" title="Live activity" link={{ to: "/sessions", label: "All sessions" }} />
      {!sessions.length ? <p className="muted">No sessions yet.</p> : (
        <ul className="live-list">
          {sessions.map((s) => (
            <li key={s.id} className={`live-row${s.state === "running" ? " running" : ""}`}>
              <Link to={sessionLink(s)} className="live-link">
                <span className="live-title">{s.title || "Untitled session"}</span>
                <span className="live-meta"><span className="mono">{s.agent}</span> · {s.turns} turn{s.turns === 1 ? "" : "s"} · <span className="mono">{money(s.usage?.total_cost)}</span></span>
              </Link>
              <StatePill session={s} />
              <span className="live-when">{ago(s.updated_at)}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function FirstRun({ hasKey, onStart }: { hasKey?: boolean; onStart: () => void }) {
  const steps = useMemo(() => [
    { n: 1, done: Boolean(hasKey), title: "Store your Bob API key", text: "Sessions run Bob with the key in the vault, as BOB_API_KEY.", action: <Link className="btn btn-primary" to="/secrets">Set BOB_API_KEY</Link> },
    { n: 2, done: false, title: "Create or import an agent", text: "An agent is an agent.md file: instructions, tools and limits.", action: <span className="first-run-actions"><Link className="btn btn-primary" to="/agents/new">Create an agent</Link><Link className="btn btn-secondary" to="/apply">Import files</Link></span> },
    { n: 3, done: false, title: "Start a session", text: "Give the agent a task. Watch it work, answer its questions, take its changes.", action: <Button onClick={onStart}>New session</Button> },
  ], [hasKey, onStart]);
  const next = steps.find((s) => !s.done)?.n;
  return (
    <section className="first-run" aria-labelledby="home-first">
      <h2 id="home-first" className="first-run-title">Run your first Bob agent</h2>
      <p className="muted">Three steps. Bob OS keeps each session running when you close this page.</p>
      <ol className="steps">
        {steps.map((s) => (
          <li key={s.n} className={`step${s.done ? " done" : ""}${s.n === next ? " next" : ""}`}>
            <span className="step-mark" aria-hidden>{s.done ? <svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5" /></svg> : s.n}</span>
            <div className="step-body">
              <h3>{s.title}{s.done && <span className="sr-only"> (done)</span>}</h3>
              <p className="muted">{s.text}</p>
              {!s.done && <div className="step-action">{s.action}</div>}
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}

function HomeSkeleton() {
  return (
    <div className="home-skeleton" aria-busy="true" aria-label="Loading the dashboard">
      <div className="skeleton skel-line" />
      <div className="home-tiles">{Array.from({ length: 6 }, (_, i) => <div key={i} className="skeleton skel-tile" />)}</div>
      <div className="actions">{Array.from({ length: 5 }, (_, i) => <div key={i} className="skeleton skel-action" />)}</div>
      <div className="home-split"><div className="skeleton skel-panel" /><div className="skeleton skel-panel" /></div>
    </div>
  );
}
