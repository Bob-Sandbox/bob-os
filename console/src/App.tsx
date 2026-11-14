import { useEffect, useMemo, useState } from "react";
import { Route, Routes } from "react-router";
import { HealthContext, Layout } from "./components/Layout";
import { Empty } from "./components/ui";
import { Api, type Health } from "./lib/api";
import { clearToken, storeToken, watchTokenHash } from "./lib/auth";
import { ApiContext } from "./lib/hooks";
import { AgentDetail } from "./pages/AgentDetail";
import { AgentEditor } from "./pages/AgentEditor";
import { ApplyFiles } from "./pages/ApplyFiles";
import { Agents } from "./pages/Agents";
import { Home } from "./pages/Home";
import { EnvironmentDetail, EnvironmentEditor, Environments } from "./pages/Environments";
import { Login } from "./pages/Login";
import { Platform } from "./pages/Platform";
import { Secrets } from "./pages/Secrets";
import { SessionView } from "./pages/SessionView";
import { Sessions } from "./pages/Sessions";
import { Usage } from "./pages/Usage";

export function App({ initialToken }: { initialToken?: string }) {
  const [token, setToken] = useState(initialToken);
  const [expired, setExpired] = useState(false);
  const api = useMemo(() => {
    const a = new Api(token);
    a.onUnauthorized = () => {
      clearToken();
      setExpired(true);
      setToken(undefined);
    };
    return a;
  }, [token]);

  // `bobos console` in a tab that is already open changes only the URL fragment.
  useEffect(
    () =>
      watchTokenHash((t) => {
        setExpired(false);
        setToken(t);
      }),
    [],
  );

  const [health, setHealth] = useState<Health>();
  const [healthError, setHealthError] = useState<Error>();
  useEffect(() => {
    if (!token) return;
    let live = true;
    const check = () =>
      api.health().then(
        (h) => live && (setHealth(h), setHealthError(undefined)),
        (e: Error) => live && setHealthError(e),
      );
    check();
    const id = setInterval(check, 10000);
    return () => {
      live = false;
      clearInterval(id);
    };
  }, [api, token]);

  if (!token) {
    return (
      <Login
        expired={expired}
        onToken={(t) => {
          storeToken(t);
          setExpired(false);
          setToken(t);
        }}
      />
    );
  }

  const signOut = () => {
    clearToken();
    setToken(undefined);
  };

  return (
    <ApiContext.Provider value={api}>
      <HealthContext.Provider value={{ health, error: healthError }}>
        <Layout onSignOut={signOut}>
          <Routes>
            <Route path="/" element={<Home />} />
            <Route path="/sessions" element={<Sessions />} />
            <Route path="/sessions/:id" element={<SessionView />} />
            <Route path="/agents" element={<Agents />} />
            <Route path="/agents/new" element={<AgentEditor />} />
            <Route path="/agents/:id" element={<AgentDetail />} />
            <Route path="/agents/:id/edit" element={<AgentEditor />} />
            <Route path="/environments" element={<Environments />} />
            <Route path="/environments/new" element={<EnvironmentEditor />} />
            <Route path="/environments/:name" element={<EnvironmentDetail />} />
            <Route path="/environments/:name/edit" element={<EnvironmentEditor />} />
            <Route path="/apply" element={<ApplyFiles />} />
            <Route path="/secrets" element={<Secrets />} />
            <Route path="/usage" element={<Usage />} />
            <Route path="/platform" element={<Platform />} />
            <Route path="*" element={<div className="page"><Empty title="Page not found">This page does not exist in the console.</Empty></div>} />
          </Routes>
        </Layout>
      </HealthContext.Provider>
    </ApiContext.Provider>
  );
}
