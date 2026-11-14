import { useMemo, useState } from "react";
import { parsePatch, type DiffFile } from "../lib/diff";
import { renderMarkdown } from "../lib/markdown";

/** Bob's Markdown, rendered safely (see lib/markdown). */
export function Markdown({ text, live }: { text: string; live?: boolean }) {
  const html = useMemo(() => renderMarkdown(text), [text]);
  return <div className={`markdown${live ? " markdown-live" : ""}`} dangerouslySetInnerHTML={{ __html: html }} />;
}

const STATUS_LABEL: Record<DiffFile["status"], string> = {
  added: "added", deleted: "deleted", renamed: "renamed", modified: "modified", binary: "binary",
};

function FileDiff({ file, open: initial }: { file: DiffFile; open: boolean }) {
  const [open, setOpen] = useState(initial);
  return (
    <div className="diff-file">
      <button type="button" className="diff-file-header" onClick={() => setOpen(!open)} aria-expanded={open}>
        <span className="caret">{open ? "▾" : "▸"}</span>
        <span className="mono diff-path">{file.status === "renamed" ? `${file.oldPath} → ${file.path}` : file.path}</span>
        <span className={`diff-status diff-status-${file.status}`}>{STATUS_LABEL[file.status]}</span>
        <span className="diff-counts mono">
          <span className="diff-plus">+{file.additions}</span> <span className="diff-minus">−{file.deletions}</span>
        </span>
      </button>
      {open && (
        <table className="diff-table mono">
          <tbody>
            {file.lines.map((l, i) => (
              <tr key={i} className={`diff-line diff-${l.kind}`}>
                <td className="diff-no">{l.oldNo ?? ""}</td>
                <td className="diff-no">{l.newNo ?? ""}</td>
                <td className="diff-mark">{l.kind === "add" ? "+" : l.kind === "del" ? "−" : ""}</td>
                <td className="diff-text">{l.text || " "}</td>
              </tr>
            ))}
            {!file.lines.length && (
              <tr className="diff-line diff-meta"><td colSpan={4} className="diff-text">No text changes to show.</td></tr>
            )}
          </tbody>
        </table>
      )}
    </div>
  );
}

/** A git patch as a coloured diff, one collapsible block per file. */
export function DiffView({ patch, truncated }: { patch: string; truncated?: boolean }) {
  const files = useMemo(() => parsePatch(patch), [patch]);
  if (!files.length) return <div className="muted">The patch is empty.</div>;
  return (
    <div className="diff">
      {truncated && <div className="notice notice-warning">The patch is cut at 256 KB. Download it with <code>bobos sessions result --patch</code> for the full text.</div>}
      {files.map((f, i) => <FileDiff key={`${f.path}-${i}`} file={f} open={files.length <= 6} />)}
    </div>
  );
}

export interface Bar {
  label: string;
  value: number;
  title?: string;
}

/** A horizontal bar chart in plain HTML and CSS. */
export function BarList({ bars, format }: { bars: Bar[]; format: (n: number) => string }) {
  const max = Math.max(...bars.map((b) => b.value), 0);
  return (
    <div className="barlist">
      {bars.map((b) => (
        <div className="barlist-row" key={b.label} title={b.title}>
          <span className="barlist-label">{b.label}</span>
          <span className="barlist-track"><span className="barlist-fill" style={{ width: max ? `${(b.value / max) * 100}%` : "0%" }} /></span>
          <span className="barlist-value mono">{format(b.value)}</span>
        </div>
      ))}
    </div>
  );
}

/** A column chart in SVG, one column per day. */
export function ColumnChart({ bars, format, height = 160 }: { bars: Bar[]; format: (n: number) => string; height?: number }) {
  const max = Math.max(...bars.map((b) => b.value), 0);
  const w = 100 / Math.max(bars.length, 1);
  const top = 16;
  const bottom = 20;
  const plot = height - top - bottom;
  return (
    <svg className="columns" viewBox={`0 0 100 ${height}`} preserveAspectRatio="none" role="img" aria-label="Chart" style={{ height }}>
      <line x1="0" x2="100" y1={top + plot} y2={top + plot} className="columns-axis" vectorEffect="non-scaling-stroke" />
      {bars.map((b, i) => {
        const h = max ? (b.value / max) * plot : 0;
        return (
          <g key={b.label}>
            <title>{b.title ?? `${b.label}: ${format(b.value)}`}</title>
            <rect x={i * w + w * 0.18} width={w * 0.64} y={top + plot - h} height={Math.max(h, b.value > 0 ? 1 : 0)} className="columns-bar" rx="0.6" />
          </g>
        );
      })}
    </svg>
  );
}

export function ColumnLabels({ labels }: { labels: string[] }) {
  return (
    <div className="columns-labels" style={{ gridTemplateColumns: `repeat(${labels.length}, 1fr)` }}>
      {labels.map((l, i) => <span key={`${l}-${i}`}>{l}</span>)}
    </div>
  );
}
