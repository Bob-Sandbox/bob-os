import { stripVTControlCharacters } from "node:util";
import chalk from "chalk";
import type { Command } from "commander";

/*
 * Output helpers ported from the Ixora CLI (ixora-cli src/lib/agentos-output.ts and
 * plain-table.ts, the v1-dev line): the output format from -o and --json, field selection,
 * borderless tables fitted to the terminal, key-value details, and mutation reports.
 *
 * Differences from Ixora, on purpose:
 * - Bare JSON output is the raw /v1 API result (the bobos contract). Lists are not wrapped in
 *   Ixora's {data, meta} envelope. `--json <fields>` picks fields from the rows of the list
 *   and prints a flat array, as Ixora does.
 * - `--json <fields>` also projects the result of a mutation.
 * - No `compact` format.
 */

export type OutputFormat = "table" | "json";

/**
 * The output format. `--json` always wins over `--output`; `-o wide` is a table. Without
 * either, JSON when stdout is not a terminal (piped), a table when it is.
 */
export function getOutputFormat(cmd: Command): OutputFormat {
  const globals = cmd.optsWithGlobals();
  if (globals.json !== undefined) return "json";
  if (globals.output === "json") return "json";
  if (globals.output === "table" || globals.output === "wide") return "table";
  return process.stdout.isTTY ? "table" : "json";
}

/** JSON when `--json`, `-o json`, or when stdout is not a terminal. */
export function wantsJson(cmd: Command): boolean {
  return getOutputFormat(cmd) === "json";
}

/** `-o wide`: list tables show every column with nothing truncated. */
export function isWideOutput(cmd: Command): boolean {
  const globals = cmd.optsWithGlobals();
  return globals.json === undefined && globals.output === "wide";
}

/** The field list of `--json <fields>`, if any. */
export function getJsonFields(cmd: Command): string | undefined {
  const globals = cmd.optsWithGlobals();
  if (typeof globals.json === "string" && globals.json !== "") return globals.json;
  return undefined;
}

/**
 * Pick fields from a record or from each record of a list. A requested field that appears on
 * no row of a non-empty result is almost certainly a wrong name: warn on stderr.
 */
export function selectFields(data: Record<string, unknown> | Record<string, unknown>[], fields: string): unknown {
  const fieldList = fields.split(",").map((f) => f.trim()).filter(Boolean);
  const rows = Array.isArray(data) ? data : [data];
  if (rows.length > 0) {
    for (const field of fieldList) {
      if (!rows.some((row) => row && typeof row === "object" && field in row)) {
        writeWarning(`Field "${field}" did not match any rows. Run without a field list (-o json) to see available field names.`);
      }
    }
  }
  if (Array.isArray(data)) return data.map((item) => pickFields(item, fieldList));
  return pickFields(data, fieldList);
}

function pickFields(obj: Record<string, unknown>, fields: string[]): Record<string, unknown> {
  const result: Record<string, unknown> = {};
  for (const field of fields) {
    if (obj && typeof obj === "object" && field in obj) result[field] = obj[field];
  }
  return result;
}

/**
 * Per-column rendering hints for `outputList`, keyed by the row key.
 *
 * - `priority`: drop order when the terminal is too narrow for every column at
 *   its minimum width. Higher numbers are hidden first (0, the default, last);
 *   ties hide the rightmost column first. `-o wide` never hides a column.
 * - `overflow`: what a too-long cell does. Default `wrap` (the cell continues
 *   on the next lines), or `truncate-middle` for identifier columns (name, id,
 *   ref, connection, host), which stay on one line.
 * - `width`: the most the column may take in a table (`-o wide` ignores it).
 * - `protected`: never truncated or hidden, unless the protected columns alone
 *   are wider than the terminal.
 * - `format`: turns the raw value into cell text; `ctx.wide` is true under
 *   `-o wide`. See `fmt` for the built-in formatters.
 */
export interface ColumnHint {
  priority?: number;
  overflow?: Overflow;
  width?: number;
  protected?: boolean;
  format?: CellFormatter;
}

export type Overflow =
  | "wrap"
  | "truncate"
  | "truncate-start"
  | "truncate-middle"
  | "truncate-end";

export type CellFormatter = (
  value: unknown,
  row: Record<string, unknown>,
  ctx: { wide: boolean },
) => string;

export interface TableSpec {
  columns: string[];
  keys: string[];
  hints?: Record<string, ColumnHint>;
}

/** Built-in cell formatters. Each keeps the full value under `-o wide`. */
export const fmt = {
  /** `["a", "b", "c"]` → `a +2`; every item, comma-separated, under `-o wide`. */
  list: (value, _row, ctx) => {
    if (!Array.isArray(value)) return String(value ?? "");
    const items = value.map((v) => String(v));
    if (ctx.wide || items.length <= 1) return items.join(", ");
    return `${items[0]} +${items.length - 1}`;
  },

  /**
   * ISO timestamp (or epoch seconds) → `3h ago` / `in 2d`; the full UTC
   * timestamp under `-o wide`. Empty for null; a string that is not a date
   * (a placeholder such as `never`) passes through.
   */
  relativeTime: (value, _row, ctx) => {
    const ms =
      typeof value === "number"
        ? value * 1000
        : typeof value === "string"
          ? Date.parse(value)
          : Number.NaN;
    if (Number.isNaN(ms)) return typeof value === "string" ? value : "";
    if (ctx.wide) return new Date(ms).toISOString().replace(/\.\d{3}Z$/, "Z");
    return relativeTime(ms, Date.now());
  },

  /** UUID or long hex id → its first 8 characters; the full id under `-o wide`. */
  shortId: (value, _row, ctx) => {
    const id = String(value ?? "");
    if (ctx.wide || !/^[0-9a-f]{8}(-?[0-9a-f]{4}){3}-?[0-9a-f]{12}$|^[0-9a-f]{16,}$/i.test(id)) {
      return id;
    }
    return id.slice(0, 8);
  },

  /** Multi-line text → its first non-empty line; all of it under `-o wide`. */
  firstLine: (value, _row, ctx) => {
    const text = String(value ?? "");
    if (ctx.wide) return text;
    return text.split("\n").find((line) => line.trim() !== "")?.trim() ?? "";
  },
} satisfies Record<string, CellFormatter>;

function relativeTime(ms: number, now: number): string {
  const seconds = Math.round((now - ms) / 1000);
  const abs = Math.abs(seconds);
  if (abs < 10) return "just now";
  const [n, unit] =
    abs < 60
      ? [abs, "s"]
      : abs < 3600
        ? [Math.floor(abs / 60), "m"]
        : abs < 86_400
          ? [Math.floor(abs / 3600), "h"]
          : abs < 30 * 86_400
            ? [Math.floor(abs / 86_400), "d"]
            : abs < 365 * 86_400
              ? [Math.floor(abs / (30 * 86_400)), "mo"]
              : [Math.floor(abs / (365 * 86_400)), "y"];
  return seconds >= 0 ? `${n}${unit} ago` : `in ${n}${unit}`;
}

/**
 * A list: the raw API result as JSON, the chosen fields of each row with `--json <fields>`, or
 * a table fitted to the terminal. `rows` are the API's rows (for field selection); `display`
 * are the rows the table shows (default: `rows`).
 */
export async function outputList(
  cmd: Command,
  raw: unknown,
  opts: TableSpec & { rows: Record<string, unknown>[]; display?: Record<string, unknown>[] },
): Promise<void> {
  if (getOutputFormat(cmd) === "json") {
    const fields = getJsonFields(cmd);
    printJson(fields ? selectFields(opts.rows, fields) : raw);
    return;
  }
  const data = opts.display ?? opts.rows;
  if (data.length === 0) {
    process.stderr.write("No items found.\n");
    return;
  }
  await writeTable(data, opts, isWideOutput(cmd));
}

/**
 * Write rows as the human table (fitted to the terminal) to stdout, and name
 * any columns hidden to fit on stderr. For views that print their own
 * heading or help around the table; `outputList` uses it too.
 */
export async function writeTable(
  data: Record<string, unknown>[],
  spec: TableSpec,
  wide = false,
  /** Where the hidden columns are: `-o wide` unless the table is already wide. */
  hiddenHint = "-o wide",
): Promise<void> {
  const { text, hidden } = await renderTable(data, spec, {
    wide,
    width: terminalWidth(),
  });
  process.stdout.write(`${text}\n`);
  if (hidden.length > 0) {
    const noun = hidden.length === 1 ? "column" : "columns";
    process.stderr.write(
      `${chalk.dim(`${hidden.length} ${noun} hidden (${hidden.join(", ")}): ${hiddenHint}`)}\n`,
    );
  }
}

/**
 * The width tables fit to: one less than `COLUMNS` when set (as `ls` and
 * most CLIs honor it), else than the TTY's width; undefined when neither is
 * known (piped `-o table`), which leaves columns at their natural width.
 *
 * The last column stays empty because many terminals wrap a line that fills
 * it: every full-width row then leaves a blank line behind it until a resize
 * reflows the screen.
 */
export function terminalWidth(): number | undefined {
  const fromEnv = Number.parseInt(process.env.COLUMNS ?? "", 10);
  const columns = fromEnv > 0 ? fromEnv : process.stdout.columns || 0;
  return columns > 1 ? columns - 1 : undefined;
}

type PlainTableModule = typeof import("./plain-table.js");
let plainTableModule: Promise<PlainTableModule> | undefined;

/**
 * Render rows as a headers-only table string (no trailing newline) and name
 * the columns that were hidden to fit `layout.width`. The renderer loads here,
 * on first use, so JSON output never pays for it.
 */
export async function renderTable(
  rows: Record<string, unknown>[],
  spec: TableSpec,
  layout: { wide?: boolean; width?: number } = {},
): Promise<{ text: string; hidden: string[] }> {
  const wide = layout.wide ?? false;
  const hints = spec.keys.map((key) => spec.hints?.[key]);
  const cells = rows.map((row) =>
    spec.keys.map((key, i) => cellText(row[key], row, hints[i], wide)),
  );
  const columns = spec.columns.map((header, i) => ({
    header,
    natural: cells.reduce((w, r) => Math.max(w, textWidth(r[i] ?? "")), textWidth(header)),
    hint: hints[i],
  }));
  const widths = calculateColWidths(columns, layout.width, wide);
  const shown = spec.keys.flatMap((_, i) => (widths[i] === null ? [] : [i]));

  plainTableModule ??= import("./plain-table.js");
  const { plainTable } = await plainTableModule;
  const text = plainTable(
    cells.map((r) => Object.fromEntries(shown.map((i) => [`c${i}`, r[i] ?? ""]))),
    shown.map((i) => ({
      key: `c${i}`,
      name: spec.columns[i] ?? "",
      // Widths include one space of padding on each side.
      width: (widths[i] ?? 0) + 2,
      overflow: hints[i]?.overflow ?? defaultOverflow(spec.keys[i] ?? "", spec.columns[i] ?? ""),
    })),
  );
  return {
    text: text.replace(/\n+$/, ""),
    hidden: spec.columns.filter((_, i) => widths[i] === null),
  };
}

function cellText(
  value: unknown,
  row: Record<string, unknown>,
  hint: ColumnHint | undefined,
  wide: boolean,
): string {
  const text = hint?.format ? hint.format(value, row, { wide }) : String(value ?? "");
  // A cell is one line unless its column wraps.
  return hint?.overflow === "wrap" ? text : text.replace(/\s*\r?\n\s*/g, " ");
}

function textWidth(text: string): number {
  return Math.max(0, ...stripVTControlCharacters(text).split("\n").map((line) => line.length));
}

const IDENTIFIER = /(^|[^a-z])(name|id|ref|connection|host)$/i;

function defaultOverflow(key: string, header: string): Overflow {
  return IDENTIFIER.test(key) || IDENTIFIER.test(header) ? "truncate-middle" : "wrap";
}

/** Columns cost their content plus one padding space each side and a border. */
const COLUMN_OVERHEAD = 3;
/** Narrowest a truncatable column gets (or its header, if wider) before columns hide. */
const MIN_COLUMN_WIDTH = 12;

/**
 * Content width per column, or null for a column hidden to fit `termWidth`.
 *
 * - `wide`: every column at its natural width, none hidden.
 * - No `termWidth` (piped `-o table`): natural widths, capped by `hint.width`.
 * - Otherwise: while the columns cannot fit even at their minimum widths
 *   (`MIN_COLUMN_WIDTH` or the header; protected columns at full width), hide
 *   the unprotected column with the highest `priority`. The rest start at
 *   their minimum and grow narrowest-first toward their natural width until
 *   the terminal is full. If the protected columns alone overflow, they
 *   truncate too.
 */
export function calculateColWidths(
  columns: Array<{ header: string; natural: number; hint?: ColumnHint }>,
  termWidth: number | undefined,
  wide = false,
): Array<number | null> {
  const natural = columns.map(({ header, natural, hint }) =>
    Math.max(
      1,
      !wide && hint?.width ? Math.min(natural, Math.max(hint.width, textWidth(header))) : natural,
    ),
  );
  if (wide || !termWidth) return natural;

  const min = columns.map(({ header, hint }, i) =>
    hint?.protected
      ? natural[i]!
      : Math.min(natural[i]!, Math.max(MIN_COLUMN_WIDTH, textWidth(header))),
  );
  const shown = columns.map((_, i) => i);
  const budget = (): number => termWidth - COLUMN_OVERHEAD * shown.length;
  const total = (sizes: number[]): number => shown.reduce((sum, i) => sum + sizes[i]!, 0);
  const priority = (i: number): number => columns[i]!.hint?.priority ?? 0;

  while (total(min) > budget()) {
    const hideable = shown.filter((i) => !columns[i]!.hint?.protected);
    if (hideable.length === 0) break;
    const drop = hideable.reduce((a, b) => (priority(b) >= priority(a) ? b : a));
    shown.splice(shown.indexOf(drop), 1);
  }

  // The protected columns alone overflow: let everything truncate.
  const floor = total(min) > budget() ? columns.map(() => 1) : min;
  const widths: Array<number | null> = columns.map((_, i) => (shown.includes(i) ? floor[i]! : null));
  let spare = budget() - total(floor);
  while (spare > 0) {
    let grow = -1;
    for (const i of shown) {
      if (widths[i]! < natural[i]! && (grow < 0 || widths[i]! < widths[grow]!)) grow = i;
    }
    if (grow < 0) break;
    widths[grow]! += 1;
    spare -= 1;
  }
  return widths;
}

/**
 * One record: the raw API result as JSON (or its chosen fields), or `Label: value` lines
 * wrapped to the terminal. `display` holds the values to show (default: the raw record).
 */
export function outputDetail(
  cmd: Command,
  raw: Record<string, unknown>,
  opts: { labels: string[]; keys: string[]; display?: Record<string, unknown> },
): void {
  if (getOutputFormat(cmd) === "json") {
    const fields = getJsonFields(cmd);
    printJson(fields ? selectFields(raw, fields) : raw);
    return;
  }
  const data = opts.display ?? raw;
  const maxLabelLen = Math.max(...opts.labels.map((l) => l.length));
  const width = terminalWidth();
  const lines: string[] = [];
  for (let i = 0; i < opts.labels.length; i++) {
    const label = opts.labels[i];
    const key = opts.keys[i];
    if (label !== undefined && key !== undefined) {
      const padded = `${label}:`.padEnd(maxLabelLen + 2);
      const value = wrapHanging(cell(data[key]), maxLabelLen + 3, width);
      lines.push(`${chalk.bold(padded)} ${value}`);
    }
  }
  process.stdout.write(`${lines.join("\n")}\n`);
}

function cell(value: unknown): string {
  if (value === undefined || value === null) return "";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

/**
 * Word-wrap a detail value that starts at column `indent` to `width`,
 * continuing each wrapped or embedded line under the value's first character.
 * Left alone when the width is unknown, too narrow to help, or the value
 * carries ANSI styling.
 */
export function wrapHanging(value: string, indent: number, width: number | undefined): string {
  const room = (width ?? 0) - indent;
  if (room < 20 || value.includes("\u001b")) return value;
  return value
    .split("\n")
    .flatMap((line) => wrapLine(line, room))
    .join(`\n${" ".repeat(indent)}`);
}

function wrapLine(line: string, room: number): string[] {
  if (line.length <= room) return [line];
  const lead = /^\s*/.exec(line)?.[0] ?? "";
  const width = Math.max(1, room - lead.length);
  const out: string[] = [];
  let current = "";
  for (let word of line.slice(lead.length).split(/\s+/).filter(Boolean)) {
    // Words longer than a line (URLs, ids) break mid-word.
    while (word.length > width) {
      if (current) out.push(current);
      current = "";
      out.push(word.slice(0, width));
      word = word.slice(width);
    }
    if (!current) current = word;
    else if (current.length + 1 + word.length <= width) current += ` ${word}`;
    else {
      out.push(current);
      current = word;
    }
  }
  if (current) out.push(current);
  return out.map((part) => `${lead}${part}`);
}

export function printJson(data: unknown): void {
  process.stdout.write(`${JSON.stringify(data ?? null, null, 2)}\n`);
}

/**
 * Report a finished mutation. With JSON output, a parseable result object on stdout (only the
 * chosen fields with `--json <fields>`); otherwise the human success line on stderr.
 */
export function reportMutation(cmd: Command, result: unknown, successMessage: string): void {
  if (getOutputFormat(cmd) === "json") {
    const fields = getJsonFields(cmd);
    const isRecord = result !== null && typeof result === "object" && !Array.isArray(result);
    printJson(fields && isRecord ? selectFields(result as Record<string, unknown>, fields) : result);
    return;
  }
  writeSuccess(successMessage);
}

export function writeError(msg: string): void {
  process.stderr.write(`${chalk.red("Error:")} ${msg}\n`);
}

export function writeSuccess(msg: string): void {
  process.stderr.write(`${chalk.green("Success:")} ${msg}\n`);
}

export function writeWarning(msg: string): void {
  process.stderr.write(`${chalk.yellow("Warning:")} ${msg}\n`);
}

/** `--no-color`: no colors from here on, also in help text. */
export function disableColor(): void {
  process.env.NO_COLOR = "1";
  chalk.level = 0;
}

/** The dim context line under a list, in Ixora's `a · b` form: `<project> · <api url>`. */
export function contextLine(parts: (string | undefined)[]): string {
  return chalk.dim(parts.filter(Boolean).join(" · "));
}

/** The context line for a server and project: `<server> · <project> · <url>`, the project only when one is pinned. */
export function targetLine(t: { name: string; url: string; project?: string }): string {
  return contextLine([t.name, t.project, t.url]);
}

// -- bobos cell formatters --------------------------------------------------------

/** Session state, coloured: running cyan, idle green, awaiting approval yellow, ended dim, error red. */
export function sessionStateText(state: string, reason?: string | null): string {
  const text = `${state}${reason ? ` (${reason})` : ""}`;
  if (state === "running") return chalk.cyan(text);
  if (state === "ended") return chalk.dim(text);
  if (reason === "awaiting_approval") return chalk.yellow(text);
  if (reason === "error") return chalk.red(text);
  return chalk.green(text);
}

/** Environment status, coloured: ready green, building yellow, failed red. */
export function envStatusText(status: string): string {
  if (status === "ready") return chalk.green(status);
  if (status === "building") return chalk.yellow(status);
  if (status === "failed") return chalk.red(status);
  return status;
}

// -- bobos helpers ------------------------------------------------------------------

export function print(line = ""): void {
  process.stdout.write(line + "\n");
}

export const printError = writeError;
export const printWarning = writeWarning;

/** Progress text goes to stderr, so stdout stays clean for data. */
export function info(message: string): void {
  process.stderr.write(message + "\n");
}

export function ago(iso?: string | null): string {
  if (!iso) return "";
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return iso;
  const s = Math.round((Date.now() - t) / 1000);
  if (s < 60) return `${Math.max(s, 0)}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}

export function money(n: unknown): string {
  return typeof n === "number" ? `$${n.toFixed(2)}` : "";
}
