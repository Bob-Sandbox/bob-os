import type { Session } from "./api";

/** A session with the forks of it that are in the same list. */
export interface SessionNode {
  session: Session;
  children: SessionNode[];
  /** The newest `updated_at` of the session and every fork below it. */
  latest: string;
}

/** One visible row of the session tree. */
export interface SessionRow {
  node: SessionNode;
  depth: number;
}

/**
 * Nest forked sessions under their parent. A fork whose parent is not in `sessions` (filtered out,
 * or beyond the limit) is a top-level session. Top-level sessions are ordered by the newest
 * `updated_at` in their group, so fresh fork activity lifts the group; forks by their own
 * `updated_at`, newest first. Equal times keep the order of `sessions`.
 */
export function sessionTree(sessions: Session[]): SessionNode[] {
  const nodes = new Map<string, SessionNode>();
  for (const s of sessions) {
    if (!nodes.has(s.id)) nodes.set(s.id, { session: s, children: [], latest: s.updated_at });
  }
  const parentOf = (s: Session): string | undefined => {
    const p = s.forked_from?.session;
    return p && p !== s.id && nodes.has(p) ? p : undefined;
  };
  // A loop of parents cannot come from the server; if one does, its sessions stay top level.
  const inLoop = (s: Session): boolean => {
    const seen = new Set<string>([s.id]);
    for (let p = parentOf(s); p; p = parentOf(nodes.get(p)!.session)) {
      if (seen.has(p)) return true;
      seen.add(p);
    }
    return false;
  };
  const roots: SessionNode[] = [];
  for (const node of nodes.values()) {
    const parent = parentOf(node.session);
    if (parent && !inLoop(node.session)) nodes.get(parent)!.children.push(node);
    else roots.push(node);
  }
  const order = new Map(sessions.map((s, i) => [s.id, i]));
  const byTime = (key: (n: SessionNode) => string) => (a: SessionNode, b: SessionNode) =>
    key(b).localeCompare(key(a)) || order.get(a.session.id)! - order.get(b.session.id)!;
  const settle = (node: SessionNode): string => {
    for (const child of node.children) {
      const latest = settle(child);
      if (latest > node.latest) node.latest = latest;
    }
    node.children.sort(byTime((n) => n.session.updated_at));
    return node.latest;
  };
  roots.forEach(settle);
  return roots.sort(byTime((n) => n.latest));
}

/** The rows to show: every top-level session, and the forks of each expanded session. */
export function visibleRows(roots: SessionNode[], expanded: ReadonlySet<string>): SessionRow[] {
  const rows: SessionRow[] = [];
  const walk = (node: SessionNode, depth: number) => {
    rows.push({ node, depth });
    if (expanded.has(node.session.id)) node.children.forEach((c) => walk(c, depth + 1));
  };
  roots.forEach((r) => walk(r, 0));
  return rows;
}
