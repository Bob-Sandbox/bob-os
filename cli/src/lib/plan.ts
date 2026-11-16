import chalk, { Chalk } from "chalk";

export interface PlanItem {
  kind: "memory_store" | "agent" | "environment" | "deployment";
  name: string;
  action: "create" | "update" | "unchanged" | string;
  changes?: string[];
  version?: number;
  warnings?: string[];
  status?: string;
}

const SIGN: Record<string, string> = { create: "+", update: "~", unchanged: "=" };

/** Plan lines, one per definition, plus warnings. */
export function renderPlan(items: PlanItem[], color = true): string {
  const c = color ? chalk : new Chalk({ level: 0 });
  const lines: string[] = [];
  for (const it of items) {
    const sign = SIGN[it.action] ?? "?";
    const label = `${kindLabel(it.kind)} ${it.name}`;
    let line: string;
    if (it.action === "create") {
      line = c.green(`${sign} ${label}`) + c.dim(" (create)");
    } else if (it.action === "update") {
      const what = it.changes?.length ? it.changes.join(", ") : "definition";
      line = c.yellow(`${sign} ${label}`) + c.dim(` (update: ${what})`);
    } else if (it.action === "unchanged") {
      line = c.dim(`${sign} ${label} (unchanged)`);
    } else {
      line = `${sign} ${label} (${it.action})`;
    }
    lines.push(line);
    for (const w of it.warnings ?? []) lines.push(c.yellow(`    warning: ${w}`));
  }
  return lines.join("\n");
}

/** `memory_store` reads as "memory store". */
export function kindLabel(kind: string): string {
  return kind.replace(/_/g, " ");
}

export function countChanges(items: PlanItem[]): number {
  return items.filter((i) => i.action !== "unchanged").length;
}
