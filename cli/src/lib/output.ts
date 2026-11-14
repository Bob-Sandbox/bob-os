import chalk from "chalk";
import Table from "cli-table3";
import type { Command } from "commander";

/** JSON when `--json` is given or when stdout is not a terminal. */
export function wantsJson(cmd: Command): boolean {
  if (cmd.optsWithGlobals().json) return true;
  return !process.stdout.isTTY;
}

export function printJson(data: unknown): void {
  process.stdout.write(JSON.stringify(data ?? null, null, 2) + "\n");
}

export function print(line = ""): void {
  process.stdout.write(line + "\n");
}

export function printError(message: string): void {
  process.stderr.write(`${chalk.red("Error:")} ${message}\n`);
}

export function printWarning(message: string): void {
  process.stderr.write(`${chalk.yellow("Warning:")} ${message}\n`);
}

export function info(message: string): void {
  // Progress text goes to stderr, so stdout stays clean for data.
  process.stderr.write(message + "\n");
}

export function table(head: string[], rows: (string | number | null | undefined)[][]): void {
  if (rows.length === 0) {
    print(chalk.dim("(none)"));
    return;
  }
  const t = new Table({
    head: head.map((h) => chalk.bold(h)),
    style: { head: [], border: [] },
  });
  for (const r of rows) t.push(r.map((c) => (c === null || c === undefined ? "" : String(c))));
  print(t.toString());
}

/** Print `key: value` lines for a human. */
export function fields(pairs: [string, unknown][]): void {
  const width = Math.max(...pairs.map(([k]) => k.length));
  for (const [k, v] of pairs) {
    if (v === undefined || v === null || v === "") continue;
    const value = typeof v === "object" ? JSON.stringify(v) : String(v);
    print(`${chalk.dim((k + ":").padEnd(width + 1))} ${value}`);
  }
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
