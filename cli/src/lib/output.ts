import chalk from "chalk";
import Table from "cli-table3";
import type { Command } from "commander";

/*
 * Output helpers ported from the Ixora CLI (ixora-cli/src/lib/agentos-output.ts): the output
 * format from `-o/--output`, `--json [fields]` and the terminal, field selection, lists as
 * tables that fit the terminal, details as key-value lines, and mutation reports.
 *
 * One deliberate difference: bare JSON output is the raw /v1 API result (the bobos contract).
 * Lists are not wrapped in Ixora's {data, meta} envelope. `--json <fields>` picks fields from
 * the rows of the list and prints a flat array, as Ixora does. Ixora's `compact` format is not
 * ported.
 */

export type OutputFormat = "table" | "json";

/**
 * The output format. `--json` always wins over `--output`; without either, JSON when stdout is
 * not a terminal (piped), a table when it is.
 */
export function getOutputFormat(cmd: Command): OutputFormat {
  const globals = cmd.optsWithGlobals();
  if (globals.json !== undefined) return "json";
  if (globals.output === "json") return "json";
  if (globals.output === "table") return "table";
  return process.stdout.isTTY ? "table" : "json";
}

/** JSON when `--json`, `-o json`, or when stdout is not a terminal. */
export function wantsJson(cmd: Command): boolean {
  return getOutputFormat(cmd) === "json";
}

/** The field list of `--json <fields>`, if any. */
export function getJsonFields(cmd: Command): string | undefined {
  const globals = cmd.optsWithGlobals();
  if (typeof globals.json === "string") return globals.json;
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

function cell(value: unknown): string {
  if (value === undefined || value === null) return "";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

/**
 * A list: the raw API result as JSON, the chosen fields of each row with `--json <fields>`, or
 * a table that fits the terminal. `rows` are the API's rows (for field selection); `display`
 * are the rows the table shows (default: `rows`).
 */
export function outputList(
  cmd: Command,
  raw: unknown,
  opts: {
    rows: Record<string, unknown>[];
    columns: string[];
    keys: string[];
    display?: Record<string, unknown>[];
  },
): void {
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
  const colWidths = calculateColWidths(opts.columns.length);
  const table = new Table({
    head: opts.columns.map((c) => chalk.bold(c)),
    style: { head: [], border: [] },
    ...(colWidths ? { colWidths, wordWrap: true } : {}),
  });
  for (const row of data) table.push(opts.keys.map((key) => cell(row[key])));
  process.stdout.write(`${table.toString()}\n`);
}

/**
 * One record: the raw API result as JSON (or its chosen fields), or `label: value` lines.
 * `display` holds the values to show (default: the raw record).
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
  const lines: string[] = [];
  for (let i = 0; i < opts.labels.length; i++) {
    const label = opts.labels[i];
    const key = opts.keys[i];
    if (label !== undefined && key !== undefined) {
      lines.push(`${chalk.bold(`${label}:`.padEnd(maxLabelLen + 2))} ${cell(data[key])}`);
    }
  }
  process.stdout.write(`${lines.join("\n")}\n`);
}

export function printJson(data: unknown): void {
  process.stdout.write(JSON.stringify(data ?? null, null, 2) + "\n");
}

/**
 * Report a finished mutation. With JSON output, a parseable result object on stdout;
 * otherwise the human success line on stderr. `-o json` never leaves stdout empty.
 */
export function reportMutation(cmd: Command, result: unknown, successMessage: string): void {
  if (getOutputFormat(cmd) === "json") {
    printJson(result);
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

/** Equal column widths that fit the terminal; undefined when stdout is not a terminal. */
export function calculateColWidths(numCols: number, termWidth: number | undefined = process.stdout.columns): number[] | undefined {
  if (!termWidth) return undefined;
  const available = termWidth - numCols * 3;
  const colWidth = Math.max(10, Math.floor(available / numCols));
  return Array.from({ length: numCols }, () => colWidth);
}

// -- bobos helpers --------------------------------------------------------------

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
