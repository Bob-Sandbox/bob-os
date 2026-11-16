import { useEffect, useMemo, useState } from "react";
import { Route, Routes, useLocation, useNavigate } from "react-router";
import { CallerContext, HealthContext, Layout } from "./components/Layout";
import { Empty, ErrorBox, Loading } from "./components/ui";
import { LEGACY_CALLER, loadCaller, type Caller } from "./lib/access";
import { Api, type Health } from "./lib/api";
import { clearToken, readProject, storeProject, storeToken, watchTokenHash } from "./lib/auth";
import { ApiContext } from "./lib/hooks";
import { AgentDetail } from "./pages/AgentDetail";
import { AgentEditor } from "./pages/AgentEditor";
import { ApplyFiles } from "./pages/ApplyFiles";
import { Agents } from "./pages/Agents";
import { Home } from "./pages/Home";
import { DeploymentDetail, Deployments } from "./pages/Deployments";
import { EnvironmentDetail, EnvironmentEditor, Environments } from "./pages/Environments";
import { Login } from "./pages/Login";
import { MemoryStorePage, MemoryStores } from "./pages/Memory";
import { Members } from "./pages/Members";
import { Platform } from "./pages/Platform";
import { Secrets } from "./pages/Secrets";
import { SessionView } from "./pages/SessionView";
import { Sessions } from "./pages/Sessions";
import { Usage } from "./pages/Usage";

export function App({ initialToken }: { initialToken?: string }) {
  const [token, setToken] = useState(initialToken);
  const [expired, setExpired] = useState(false);
  const [project, setProject] = useState(readProject);
  const api = useMemo(() => {
    const a = new Api(token);
    a.project = project;
    a.onUnauthorized = () => {
      clearToken();
      setExpired(true);
      setToken(undefined);
    };
    return a;
  }, [token, project]);

  // Who the token is, once per token and project. The pages wait for it.
  const [caller, setCaller] = useState<Caller>();
  const [callerError, setCallerError] = useState<Error>();
  const [callerTry, setCallerTry] = useState(0);
  useEffect(() => {
    if (!token) return;
    let live = true;
    setCaller(undefined);
    loadCaller(api).then(
      (c) => {
        if (!live) return;
        if (api.project !== project) {
          // The stored project is gone, or the token is a project key: forget the choice and
          // load again with an Api without it.
          storeProject(undefined);
          setProject(undefined);
          return;
        }
        setCallerError(undefined);
        setCaller(c);
      },
      (e: Error) => live && setCallerError(e),
    );
    return () => {
      live = false;
    };
  }, [api, token, project, callerTry]);
  // Try again while the server cannot be reached, as the pages poll.
  useEffect(() => {
    if (!callerError) return;
    const t = setTimeout(() => setCallerTry((n) => n + 1), 5000);
    return () => clearTimeout(t);
  }, [callerError]);

  const navigate = useNavigate();
  const location = useLocation();
  const switchProject = (name: string) => {
    storeProject(name);
    setProject(name);
    // A page of one thing (a session, an agent) does not exist in the other project.
    navigate("/" + location.pathname.split("/")[1]);
  };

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
    storeProject(undefined);
    setProject(undefined);
    setToken(undefined);
  };

  // The pages wait for the caller. A new project gives them new keys, so they load again.
  const pages = caller ? (
    <Routes key={caller.project}>
      <Route path="/" element={<Home />} />
      <Route path="/sessions" element={<Sessions />} />
      <Route path="/sessions/:id" element={<SessionView />} />
      <Route path="/agents" element={<Agents />} />
      <Route path="/agents/new" element={<AgentEditor />} />
      <Route path="/agents/:id" element={<AgentDetail />} />
      <Route path="/agents/:id/edit" element={<AgentEditor />} />
      <Route path="/deployments" element={<Deployments />} />
      <Route path="/deployments/:name" element={<DeploymentDetail />} />
      <Route path="/environments" element={<Environments />} />
      <Route path="/environments/new" element={<EnvironmentEditor />} />
      <Route path="/environments/:name" element={<EnvironmentDetail />} />
      <Route path="/environments/:name/edit" element={<EnvironmentEditor />} />
      <Route path="/memory" element={<MemoryStores />} />
      <Route path="/memory/:name" element={<MemoryStorePage />} />
      <Route path="/apply" element={<ApplyFiles />} />
      <Route path="/secrets" element={<Secrets />} />
      <Route path="/members" element={<Members />} />
      <Route path="/usage" element={<Usage />} />
      <Route path="/platform" element={<Platform />} />
      <Route path="*" element={<div className="page"><Empty title="Page not found">This page does not exist in the console.</Empty></div>} />
    </Routes>
  ) : (
    <div className="page">
      {callerError ? <ErrorBox error={callerError} title="Cannot load the console" onRetry={() => setCallerTry((n) => n + 1)} /> : <Loading />}
    </div>
  );

  return (
    <ApiContext.Provider value={api}>
      <HealthContext.Provider value={{ health, error: healthError }}>
        <CallerContext.Provider value={caller ?? LEGACY_CALLER}>
          <Layout caller={caller} onSignOut={signOut} onSwitchProject={switchProject}>
            {pages}
          </Layout>
        </CallerContext.Provider>
      </HealthContext.Provider>
    </ApiContext.Provider>
  );
}
