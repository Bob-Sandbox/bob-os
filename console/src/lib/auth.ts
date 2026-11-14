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

/** Take the token from the address bar (if any), store it, and remove it from the address bar. */
export function captureToken(): string | undefined {
  const fromHash = tokenFromHash(window.location.hash);
  if (fromHash) {
    storeToken(fromHash);
    const { pathname, search } = window.location;
    window.history.replaceState(window.history.state, "", pathname + search);
    return fromHash;
  }
  return readToken();
}
