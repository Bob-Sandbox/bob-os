import { chmodSync, existsSync, readFileSync, writeFileSync } from "node:fs";

/**
 * A compose `.env` file as an ordered map. Only `KEY=value` lines are kept; comments and
 * blank lines are dropped on write. Quotes around a value are removed on read.
 */
export function parseEnv(text: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line || line.startsWith("#")) continue;
    const m = /^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$/.exec(line);
    if (!m) continue;
    let value = m[2]!;
    if (/^(['"]).*\1$/.test(value)) value = value.slice(1, -1);
    out[m[1]!] = value;
  }
  return out;
}

export function readEnvFile(path: string): Record<string, string> {
  return existsSync(path) ? parseEnv(readFileSync(path, "utf8")) : {};
}

export function formatEnv(values: Record<string, string>): string {
  const lines = ["# Written by the bobos CLI. Keep this file private: it holds the stack's secrets."];
  for (const [k, v] of Object.entries(values)) {
    if (/[\r\n]/.test(v)) throw new Error(`The value of ${k} contains a line break.`);
    lines.push(`${k}=${v}`);
  }
  return lines.join("\n") + "\n";
}

/** Write a `.env` with mode 0600. */
export function writeEnvFile(path: string, values: Record<string, string>): void {
  writeFileSync(path, formatEnv(values), { mode: 0o600 });
  chmodSync(path, 0o600);
}
