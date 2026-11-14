import { useHealth } from "../components/Layout";
import { ErrorBox, Facts, Loading, PageHeader, RawJson } from "../components/ui";
import { useApi, useAsync } from "../lib/hooks";

/** `bobos status` and the read-only AgentOS routes (info, config). */
export function Platform() {
  const api = useApi();
  const { health, error } = useHealth();
  const info = useAsync(() => api.get<unknown>("/info"), []);
  const config = useAsync(() => api.get<unknown>("/config"), []);
  const ok = (v?: string) => <span className={v === "ok" ? "success-text" : "error-text"}>{v ?? "unknown"}</span>;
  return (
    <div className="page">
      <PageHeader title="Platform" subtitle="The Bob OS stack this console talks to, as bobos status shows it." />
      <p className="muted">The stack is started and stopped on its host with <code>bobos up</code> and <code>bobos down</code>.</p>
      <ErrorBox error={error} title="Bob OS is not reachable" />
      {!health ? !error && <Loading /> : (
        <div className="card">
          <div className="card-title">Status</div>
          <Facts rows={[
            ["API", <span className="mono">{window.location.origin}</span>],
            ["Health", health.status],
            ["Database", ok(health.database)],
            ["Engine", ok(health.engine)],
            ["Version", <span className="mono">{health.version}</span>],
            ["Sandbox image", <span className="mono break">{health.sandbox_image}</span>],
            ["Project", health.project ? <span className="mono">{health.project}</span> : undefined],
            ["Sandbox backend", health.backend],
            ["Runner", health.runner],
          ]} />
          <RawJson value={health} label="GET /v1/health" />
        </div>
      )}
      <div className="card">
        <div className="card-title">AgentOS info</div>
        <ErrorBox error={info.error} />
        {info.data !== undefined ? <RawJson value={info.data} label="GET /info" /> : !info.error && <Loading />}
      </div>
      <div className="card">
        <div className="card-title">AgentOS config</div>
        <ErrorBox error={config.error} />
        {config.data !== undefined ? <RawJson value={config.data} label="GET /config" /> : !config.error && <Loading />}
      </div>
    </div>
  );
}
