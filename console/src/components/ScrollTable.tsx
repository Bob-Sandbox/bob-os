import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { readPlace, tableKey, writeKept, type TablePlace } from "../lib/kept";
import { PAGE_SIZE, pageOf } from "../lib/paging";
import { useCaller } from "./Layout";

/**
 * Every table of the console: a card as tall as its rows, whose body scrolls under a pinned
 * header row (no visible scroll bar) once the rows do not fit, and a page indicator at the bottom
 * ("‹ 1/2 ›") when there is more than one page.
 *
 * - In a page with the class `page-fill`, the card grows at most to the height that the page
 *   leaves, so the page itself does not scroll. Elsewhere the scroll area is at most 70% of the
 *   viewport.
 * - `items` are paged on the client, `pageSize` at a time. One item is one unit of paging, and
 *   `row` may render several `<tr>` for it (a session with its forks), which then stay together.
 * - `pageKey`: when it changes (for example a filter), the table goes back to the first page.
 *   A refresh that keeps the key keeps the page, clamped to the last one.
 * - `bar` sits in the card above the table; `before` are rows above the paged rows (a draft
 *   row); `empty` is shown in the card when there are no items and no `before`.
 * - The scroll area can take the keyboard focus (arrow keys, Page Up and Down), with a focus ring.
 * - `id`: the table keeps its page and its rows' scroll offset for the project in sessionStorage
 *   (`bobos.console.table.<project>.<id>`), so going to a row and back lands at the same place.
 *   A kept place made for another `pageKey` is not used. The scroll offset is set again once the
 *   rows are there; a list that got shorter shows its last page.
 */
export function ScrollTable<T>({
  items, head, row, label, pageSize = PAGE_SIZE, pageKey, className, bar, before, empty, fill = true, id,
}: {
  items: readonly T[];
  head: ReactNode;
  row: (item: T, index: number) => ReactNode;
  label: string;
  pageSize?: number;
  pageKey?: unknown;
  className?: string;
  bar?: ReactNode;
  before?: ReactNode;
  empty?: ReactNode;
  fill?: boolean;
  id?: string;
}) {
  const project = useCaller().project;
  const key = id ? tableKey(project, id) : undefined;
  const filters = JSON.stringify(pageKey ?? null);
  // Where the table was, if it was there for the same filters.
  const [kept] = useState<TablePlace | undefined>(() => {
    const place = key ? readPlace(key) : undefined;
    return place && place.filters === filters ? place : undefined;
  });
  const [wanted, setWanted] = useState(kept?.page ?? 0);
  const scroll = useRef<HTMLDivElement>(null);
  const restore = useRef<number | undefined>(kept?.top || undefined);
  // The filters the table shows; compared by value, so a re-run of the effect (StrictMode) or a
  // refresh with the same filters keeps the page.
  const shownFilters = useRef(filters);
  const { items: shown, page, pages } = pageOf(items, wanted, pageSize);
  const save = (at: number, top: number) => {
    if (key) writeKept(key, { page: at, top, filters } satisfies TablePlace);
  };
  useEffect(() => {
    if (shownFilters.current === filters) return;
    shownFilters.current = filters;
    // Other filters: another list, from its first page and its top.
    setWanted(0);
    restore.current = undefined;
    if (scroll.current) scroll.current.scrollTop = 0;
    save(0, 0);
  }, [filters]); // eslint-disable-line react-hooks/exhaustive-deps
  // The kept scroll offset, once the rows are there.
  useLayoutEffect(() => {
    if (restore.current === undefined || !scroll.current || shown.length === 0) return;
    scroll.current.scrollTop = restore.current;
    restore.current = undefined;
  });
  const go = (to: number) => {
    setWanted(to);
    restore.current = undefined;
    if (scroll.current) scroll.current.scrollTop = 0;
    save(to, 0);
  };
  const scrolled = () => {
    if (restore.current === undefined && scroll.current) save(page, Math.round(scroll.current.scrollTop));
  };
  const nothing = items.length === 0 && !before;
  return (
    <div className={`table-card${fill ? " table-card-fill" : ""}`}>
      {bar && <div className="table-bar">{bar}</div>}
      {nothing && empty !== undefined ? (
        <div className="table-bar-body">{empty}</div>
      ) : (
        <div className="table-scroll" ref={scroll} tabIndex={0} role="region" aria-label={label} onScroll={key ? scrolled : undefined}>
          <table className={`table${className ? ` ${className}` : ""}`}>
            <thead>{head}</thead>
            <tbody>
              {before}
              {shown.map((item, i) => row(item, page * pageSize + i))}
            </tbody>
          </table>
        </div>
      )}
      {pages > 1 && <Pager page={page} pages={pages} onPage={go} label={label} />}
    </div>
  );
}

/** "‹ 1/2 ›": the arrows are off at the first and the last page. */
export function Pager({ page, pages, onPage, label }: { page: number; pages: number; onPage: (page: number) => void; label: string }) {
  return (
    <nav className="pager" aria-label={`Pages of ${label}`}>
      <button type="button" className="pager-btn" aria-label="Previous page" disabled={page <= 0} onClick={() => onPage(page - 1)}>‹</button>
      <span className="pager-box" aria-live="polite" aria-label={`Page ${page + 1} of ${pages}`}>{page + 1}/{pages}</span>
      <button type="button" className="pager-btn" aria-label="Next page" disabled={page >= pages - 1} onClick={() => onPage(page + 1)}>›</button>
    </nav>
  );
}
