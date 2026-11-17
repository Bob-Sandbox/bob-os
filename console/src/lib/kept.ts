/**
 * View state the console keeps for the browser tab (sessionStorage): where a table was, which
 * filters a page had. Without storage (a private window, blocked site data) a read gives
 * undefined and a write does nothing, so every page still works.
 */

export function readKept(key: string): unknown {
  try {
    const raw = sessionStorage.getItem(key);
    return raw ? JSON.parse(raw) : undefined;
  } catch {
    return undefined;
  }
}

export function writeKept(key: string, value: unknown): void {
  try {
    sessionStorage.setItem(key, JSON.stringify(value));
  } catch {
    // No storage: the state lasts as long as the page.
  }
}

/** The key of a table's position: its page and scroll, for each project. */
export function tableKey(project: string, table: string): string {
  return `bobos.console.table.${project}.${table}`;
}

/** Where a table was: the page (from 0), the rows' scroll offset, and the filters it was for. */
export interface TablePlace {
  page: number;
  top: number;
  filters: string;
}

export function readPlace(key: string): TablePlace | undefined {
  const v = readKept(key) as Partial<TablePlace> | undefined;
  if (!v || typeof v !== "object" || typeof v.filters !== "string") return undefined;
  const num = (x: unknown) => (typeof x === "number" && Number.isFinite(x) && x >= 0 ? Math.floor(x) : 0);
  return { page: num(v.page), top: num(v.top), filters: v.filters };
}
