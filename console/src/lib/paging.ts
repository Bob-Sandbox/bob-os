/** Rows on one page of a table. */
export const PAGE_SIZE = 25;

export interface Page<T> {
  /** The items of the page. */
  items: T[];
  /** The page shown, from 0; clamped to the last page when the list got shorter. */
  page: number;
  /** The number of pages; at least 1, also for an empty list. */
  pages: number;
}

/** The items of page `page` (from 0). One item is one unit of paging, for example a fork group. */
export function pageOf<T>(items: readonly T[], page: number, size: number = PAGE_SIZE): Page<T> {
  const per = Math.max(1, Math.floor(size));
  const pages = Math.max(1, Math.ceil(items.length / per));
  const at = Math.min(Math.max(0, Math.floor(page) || 0), pages - 1);
  return { items: items.slice(at * per, at * per + per), page: at, pages };
}
