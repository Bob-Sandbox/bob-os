import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";

/** The size of an element, kept up to date. Charts draw in real pixels, so text never scales. */
function useSize<T extends HTMLElement>(): [React.RefObject<T | null>, number, number] {
  const ref = useRef<T>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    setSize({ w: el.clientWidth, h: el.clientHeight });
    const ro = new ResizeObserver(([entry]) => setSize({ w: Math.round(entry.contentRect.width), h: Math.round(entry.contentRect.height) }));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, size.w, size.h];
}

function points(values: number[], w: number, h: number, pad = 2): [number, number][] {
  const max = Math.max(...values, 0);
  const step = values.length > 1 ? (w - pad * 2) / (values.length - 1) : 0;
  return values.map((v, i) => [pad + i * step, h - pad - (max ? (v / max) * (h - pad * 2) : 0)]);
}

const path = (pts: [number, number][]) => pts.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`).join("");

/** A small line with a soft fill, for a stat tile. Decorative: the tile states the number. */
export function Sparkline({ values, height = 34 }: { values: number[]; height?: number }) {
  const [ref, width] = useSize<HTMLDivElement>();
  const id = useId().replace(/:/g, "");
  const w = Math.max(width, 1);
  const pts = points(values, w, height);
  const empty = !values.some((v) => v > 0);
  return (
    <div className="sparkline" ref={ref} aria-hidden>
      {width > 0 && (
        <svg width={w} height={height} viewBox={`0 0 ${w} ${height}`}>
          <defs>
            <linearGradient id={`sl-s-${id}`} x1="0" x2="1" y1="0" y2="0">
              <stop offset="0" stopColor="var(--accent-from)" />
              <stop offset="1" stopColor="var(--accent-to)" />
            </linearGradient>
            <linearGradient id={`sl-f-${id}`} x1="0" x2="0" y1="0" y2="1">
              <stop offset="0" stopColor="var(--accent-from)" stopOpacity="0.28" />
              <stop offset="1" stopColor="var(--accent-from)" stopOpacity="0" />
            </linearGradient>
          </defs>
          {empty ? (
            <line x1="2" x2={w - 2} y1={height - 2} y2={height - 2} className="sparkline-flat" />
          ) : (
            <>
              <path d={`${path(pts)}L${pts[pts.length - 1][0]},${height}L${pts[0][0]},${height}Z`} fill={`url(#sl-f-${id})`} />
              <path d={path(pts)} fill="none" stroke={`url(#sl-s-${id})`} strokeWidth="1.75" strokeLinejoin="round" strokeLinecap="round" />
              <circle cx={pts[pts.length - 1][0]} cy={pts[pts.length - 1][1]} r="2.5" fill="var(--accent-to)" />
            </>
          )}
        </svg>
      )}
    </div>
  );
}

export interface DayPoint {
  key: string; // YYYY-MM-DD
  sessions: number;
  cost: number;
}

const dayLabel = (key: string) => {
  const [y, m, d] = key.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString([], { month: "short", day: "numeric" });
};

/**
 * Sessions per day as bars and cost per day as a line, in one SVG. Hover or the arrow keys
 * pick a day; the readout above the chart names it. A text summary is there for screen readers.
 */
export function ActivityChart({ days, money }: { days: DayPoint[]; money: (n: number) => string }) {
  const [ref, width, boxHeight] = useSize<HTMLDivElement>();
  const [picked, setPicked] = useState<number>(days.length - 1);
  const id = useId().replace(/:/g, "");
  // The chart fills its box (at least 200 px), so it can share a row with a taller card.
  const h = Math.max(200, boxHeight);
  const left = 30;
  const right = 46;
  const top = 12;
  const bottom = 26;
  const w = Math.max(width, 200);
  const plotW = w - left - right;
  const plotH = h - top - bottom;
  const maxS = Math.max(1, ...days.map((d) => d.sessions));
  const maxC = Math.max(...days.map((d) => d.cost), 0);
  const slot = plotW / Math.max(days.length, 1);
  const barW = Math.min(22, slot * 0.56);
  const xAt = (i: number) => left + slot * i + slot / 2;
  const yS = (v: number) => top + plotH - (v / maxS) * plotH;
  const yC = (v: number) => top + plotH - (maxC ? (v / maxC) * plotH : 0);
  const line = days.map((d, i) => `${i ? "L" : "M"}${xAt(i).toFixed(1)},${yC(d.cost).toFixed(1)}`).join("");
  const sel = days[Math.min(Math.max(picked, 0), days.length - 1)];
  const totalS = days.reduce((s, d) => s + d.sessions, 0);
  const totalC = days.reduce((s, d) => s + d.cost, 0);
  const busiest = days.reduce((a, d) => (d.sessions > a.sessions ? d : a), days[0]);

  const onKey = (e: KeyboardEvent) => {
    if (e.key === "ArrowLeft") setPicked((p) => Math.max(0, p - 1));
    else if (e.key === "ArrowRight") setPicked((p) => Math.min(days.length - 1, p + 1));
    else if (e.key === "Home") setPicked(0);
    else if (e.key === "End") setPicked(days.length - 1);
    else return;
    e.preventDefault();
  };

  return (
    <div className="activity-chart">
      <div className="chart-readout" aria-live="polite">
        <span className="chart-readout-day">{sel ? dayLabel(sel.key) : ""}</span>
        <span><span className="legend-swatch legend-bars" aria-hidden /> <span className="mono">{sel?.sessions ?? 0}</span> session{sel?.sessions === 1 ? "" : "s"}</span>
        <span><span className="legend-swatch legend-line" aria-hidden /> <span className="mono">{money(sel?.cost ?? 0)}</span></span>
      </div>
      <div
        className="chart-box"
        ref={ref}
        tabIndex={0}
        role="group"
        aria-label="Sessions and cost per day. Use the left and right arrow keys to read each day."
        onKeyDown={onKey}
        onMouseLeave={() => setPicked(days.length - 1)}
      >
        {width > 0 && (
          <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} aria-hidden>
            <defs>
              <linearGradient id={`ac-l-${id}`} x1="0" x2="1" y1="0" y2="0">
                <stop offset="0" stopColor="var(--accent-from)" />
                <stop offset="1" stopColor="var(--accent-to)" />
              </linearGradient>
              <linearGradient id={`ac-f-${id}`} x1="0" x2="0" y1="0" y2="1">
                <stop offset="0" stopColor="var(--accent-to)" stopOpacity="0.22" />
                <stop offset="1" stopColor="var(--accent-to)" stopOpacity="0" />
              </linearGradient>
            </defs>
            {[0, 0.5, 1].map((f) => (
              <line key={f} x1={left} x2={w - right} y1={top + plotH * (1 - f)} y2={top + plotH * (1 - f)} className={f === 0 ? "chart-axis" : "chart-grid"} />
            ))}
            {sel && <line x1={xAt(picked)} x2={xAt(picked)} y1={top} y2={top + plotH} className="chart-cursor" />}
            <text x={left - 6} y={top + 4} className="chart-label" textAnchor="end">{maxS}</text>
            <text x={left - 6} y={top + plotH + 4} className="chart-label" textAnchor="end">0</text>
            <text x={w - right + 6} y={top + 4} className="chart-label" textAnchor="start">{money(maxC)}</text>
            {days.map((d, i) => (
              <rect key={d.key} x={xAt(i) - barW / 2} width={barW} y={yS(d.sessions)} height={Math.max(top + plotH - yS(d.sessions), d.sessions ? 2 : 0)} rx="3"
                className={`chart-bar${i === picked ? " picked" : ""}`} />
            ))}
            {maxC > 0 && (
              <>
                <path d={`${line}L${xAt(days.length - 1)},${top + plotH}L${xAt(0)},${top + plotH}Z`} fill={`url(#ac-f-${id})`} />
                <path d={line} fill="none" stroke={`url(#ac-l-${id})`} strokeWidth="2.25" strokeLinejoin="round" strokeLinecap="round" />
              </>
            )}
            {sel && maxC > 0 && <circle cx={xAt(picked)} cy={yC(sel.cost)} r="4" className="chart-dot" />}
            {days.map((d, i) => ((days.length - 1 - i) % (slot < 34 ? 3 : 2) === 0 ? (
              <text key={d.key} x={xAt(i)} y={h - 8} className={`chart-label${i === picked ? " picked" : ""}`} textAnchor="middle">{dayLabel(d.key)}</text>
            ) : null))}
            {days.map((d, i) => (
              <rect key={`hit-${d.key}`} x={left + slot * i} y={top} width={slot} height={plotH + bottom} fill="transparent" onMouseEnter={() => setPicked(i)} />
            ))}
          </svg>
        )}
      </div>
      <p className="sr-only">
        In the last {days.length} days: {totalS} sessions and {money(totalC)} in all.
        {busiest && busiest.sessions > 0 ? ` The busiest day was ${dayLabel(busiest.key)} with ${busiest.sessions} sessions.` : ""}
      </p>
    </div>
  );
}
