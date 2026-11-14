import chalk from "chalk";
// Ported unchanged from the Ixora CLI (ixora-cli src/lib/plain-table.ts, the v1-dev line).
import cliTruncate from "cli-truncate";
import stringWidth from "string-width";
import stripAnsi from "strip-ansi";
import wrapAnsi from "wrap-ansi";
import type { Overflow } from "./output.js";

export interface PlainColumn {
  key: string;
  name: string;
  /** Cell width including one space of padding on each side. */
  width: number;
  overflow: Overflow;
}

/**
 * A headers-only table with an underline rule, as strings, without Ink/React.
 *
 * Output matches what @oclif/table's `makeTable` printed for
 * `borderStyle: "headers-only-with-underline"`, left alignment, padding 1 and
 * `maxWidth: "none"` byte for byte, with and without color (the `outputList`
 * cases in tests/lib/agentos-output-table.test.ts pin the layout).
 */
export function plainTable(rows: Record<string, string>[], columns: PlainColumn[]): string {
  const color = chalk.level > 0;
  const gray = (text: string): string => (color ? chalk.gray(text) : text);
  const lines: string[] = [];
  const emit = (cells: string[], style: (text: string) => string = (t) => t): void => {
    const blocks = cells.map((cell) => cell.split("\n"));
    const widths = blocks.map((block) => Math.max(...block.map(visibleWidth)));
    const height = Math.max(...blocks.map((block) => block.length));
    for (let j = 0; j < height; j++) {
      const parts = blocks.map((block, i) => {
        const line = block[j];
        return (line === undefined ? "" : style(line)) + " ".repeat(widths[i]! - visibleWidth(line ?? ""));
      });
      const text = gray(" ") + parts.join(gray(" ")) + gray(" ");
      lines.push(color ? text : text.trimEnd());
    }
  };
  emit(
    columns.map((c) => formatCell(c.name, c.width, c.overflow)),
    (t) => (color ? chalk.bold(t) : t),
  );
  const rule = ` ${columns.map((c) => "─".repeat(c.width)).join("─")}`;
  lines.push(color ? gray(`${rule} `) : rule);
  for (const row of rows) emit(columns.map((c) => formatCell(row[c.key] ?? "", c.width, c.overflow)));
  return lines.join("\n");
}

function visibleWidth(text: string): number {
  return stringWidth(stripAnsi(text));
}

/** One cell padded to `width`: @oclif/table's formatTextWithMargins, left-aligned, padding 1. */
function formatCell(value: string, width: number, overflow: Overflow): string {
  // Zero-width spaces trip some terminals; @oclif/table swaps them for spaces.
  const text = value.replaceAll("\u200B", " ");
  const space = width - 2;
  const margins = (spaces: number): [number, number] =>
    spaces <= 0 || Number.isNaN(spaces) ? [0, 0] : [1, Math.max(0, spaces - 1)];
  const pad = ([left, right]: [number, number], body: string): string =>
    " ".repeat(left) + body + " ".repeat(right);

  if (visibleWidth(text) <= space && !text.includes("\n")) {
    return pad(margins(width - visibleWidth(text)), text);
  }
  if (overflow === "wrap") {
    const wrapped = wrapAnsi(text, space, { hard: true, trim: true, wordWrap: true }).replace(/^\n/, "");
    const [left, right] = margins(width - Math.max(0, ...wrapped.split("\n").map(visibleWidth)));
    const body = wrapped
      .split("\n")
      .map((line, i) => {
        const [, lineRight] = margins(width - visibleWidth(line));
        return (i === 0 ? "" : " ".repeat(left)) + line + " ".repeat(lineRight - right);
      })
      .join("\n");
    return pad([left, right], body);
  }
  const position = overflow === "truncate-middle" ? "middle" : overflow === "truncate-start" ? "start" : "end";
  const truncated = cliTruncate(text.replaceAll("\n", " "), space, { position });
  return pad(margins(width - stripAnsi(truncated).length), truncated);
}
