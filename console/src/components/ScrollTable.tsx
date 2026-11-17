import { useEffect, useRef, useState, type ReactNode } from "react";
import { PAGE_SIZE, pageOf } from "../lib/paging";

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
 */
export function ScrollTable<T>({
  items, head, row, label, pageSize = PAGE_SIZE, pageKey, className, bar, before, empty, fill = true,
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
}) {
  const [wanted, setWanted] = useState(0);
  const scroll = useRef<HTMLDivElement>(null);
  const first = useRef(true);
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    setWanted(0);
  }, [pageKey]);
  const { items: shown, page, pages } = pageOf(items, wanted, pageSize);
  const go = (to: number) => {
    setWanted(to);
    if (scroll.current) scroll.current.scrollTop = 0;
  };
  const nothing = items.length === 0 && !before;
  return (
    <div className={`table-card${fill ? " table-card-fill" : ""}`}>
      {bar && <div className="table-bar">{bar}</div>}
      {nothing && empty !== undefined ? (
        <div className="table-bar-body">{empty}</div>
      ) : (
        <div className="table-scroll" ref={scroll} tabIndex={0} role="region" aria-label={label}>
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
