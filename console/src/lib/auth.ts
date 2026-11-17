/**
 * The API token. `bobos console` opens the console with `#token=<token>` in the URL fragment,
 * which the browser never sends to a server. The console moves it to sessionStorage and
 * removes it from the address bar.
 */

const KEY = "bobos.console.token";

/** The token in a URL fragment such as `#token=abc`, or undefined. */
export function tokenFromHash(hash: string): string | undefined {
  const raw = hash.replace(/^#/, "");
  if (!raw) return undefined;
  const value = new URLSearchParams(raw).get("token");
  return value && value.trim() ? value.trim() : undefined;
}

export function readToken(): string | undefined {
  try {
    return sessionStorage.getItem(KEY) || undefined;
  } catch {
    return undefined;
  }
}

export function storeToken(token: string): void {
  try {
    sessionStorage.setItem(KEY, token);
  } catch {
    // without storage the token lives only in memory for this page
  }
}

export function clearToken(): void {
  try {
    sessionStorage.removeItem(KEY);
  } catch {
    // nothing stored
  }
}

/** The token in the address bar, if any: stored, and removed from the address bar. */
function takeTokenFromHash(): string | undefined {
  const fromHash = tokenFromHash(window.location.hash);
  if (fromHash) {
    storeToken(fromHash);
    const { pathname, search } = window.location;
    window.history.replaceState(window.history.state, "", pathname + search);
  }
  return fromHash;
}

/** Take the token from the address bar (if any), store it, and remove it from the address bar. */
export function captureToken(): string | undefined {
  return takeTokenFromHash() ?? readToken();
}

/**
 * Sign in when a URL with `#token=...` is loaded into an open console tab: the browser changes
 * only the fragment and does not reload the page. Returns the function that stops listening.
 */
export function watchTokenHash(onToken: (token: string) => void): () => void {
  const listener = () => {
    const token = takeTokenFromHash();
    if (token) onToken(token);
  };
  window.addEventListener("hashchange", listener);
  return () => window.removeEventListener("hashchange", listener);
}

const PROJECT_KEY = "bobos.console.project";

/** The project chosen in this tab with the installation key or an admin key, kept like the token. */
export function readProject(): string | undefined {
  try {
    return sessionStorage.getItem(PROJECT_KEY) || undefined;
  } catch {
    return undefined;
  }
}

export function storeProject(project: string | undefined): void {
  try {
    if (project) sessionStorage.setItem(PROJECT_KEY, project);
    else sessionStorage.removeItem(PROJECT_KEY);
  } catch {
    // without storage the choice lives only in memory for this page
  }
}

/** A project name in a query such as `?project=bots`, or undefined. Names are lowercase letters,
 * digits and single dashes, 1 to 40 characters. */
export function projectFromSearch(search: string): string | undefined {
  const value = new URLSearchParams(search).get("project");
  return value && value.length <= 40 && /^[a-z0-9]+(-[a-z0-9]+)*$/.test(value) ? value : undefined;
}

/**
 * A link can name the project of the page it opens: `/console/sessions/<id>?project=bots`. At
 * load, the project becomes this tab's choice and `project` is removed from the address bar.
 * With a project key, the key's own project wins, as for any stored choice.
 */
export function captureProject(): void {
  const params = new URLSearchParams(window.location.search);
  if (!params.has("project")) return;
  const project = projectFromSearch(window.location.search);
  if (project) storeProject(project);
  params.delete("project");
  const { pathname, hash } = window.location;
  const rest = params.toString();
  window.history.replaceState(window.history.state, "", pathname + (rest ? `?${rest}` : "") + hash);
}
