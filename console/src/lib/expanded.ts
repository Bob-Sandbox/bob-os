/**
 * Which sessions show their forks on the Sessions page, kept in sessionStorage for each project,
 * so the choice survives opening a session, coming back, and a reload in the same tab. Without
 * storage (a private window, blocked site data) every read gives an empty set and writes do nothing.
 */

/** At most this many session ids are kept: the ones opened last. */
export const MAX_EXPANDED = 200;

export function expandedKey(project: string): string {
  return `bobos.console.sessions.expanded.${project}`;
}

export function loadExpanded(project: string): Set<string> {
  try {
    const raw = sessionStorage.getItem(expandedKey(project));
    const ids: unknown = raw ? JSON.parse(raw) : [];
    return new Set(Array.isArray(ids) ? ids.filter((id): id is string => typeof id === "string").slice(-MAX_EXPANDED) : []);
  } catch {
    return new Set();
  }
}

export function saveExpanded(project: string, ids: ReadonlySet<string>): void {
  try {
    sessionStorage.setItem(expandedKey(project), JSON.stringify([...ids].slice(-MAX_EXPANDED)));
  } catch {
    // No storage: the choice lasts as long as the page.
  }
}

/** The set with `id` toggled. An id that is opened goes to the end, so the cap drops the oldest. */
export function toggled(ids: ReadonlySet<string>, id: string): Set<string> {
  const next = new Set(ids);
  if (!next.delete(id)) next.add(id);
  return next;
}
