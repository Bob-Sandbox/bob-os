/** The pure parts of the console's Select: keyboard moves, typeahead and where the menu goes. */

export interface Choice {
  label: string;
  disabled?: boolean;
}

/**
 * The next row that can be chosen, `step` rows from `from` (+1 down, -1 up). It skips disabled
 * rows and stops at the ends. `from` -1 starts before the first row, `options.length` after the
 * last. It returns `from` when there is no such row.
 */
export function nextEnabled(options: Choice[], from: number, step: 1 | -1): number {
  for (let i = from + step; i >= 0 && i < options.length; i += step) {
    if (!options[i].disabled) return i;
  }
  return from;
}

/** The first (`step` 1) or the last (`step` -1) row that can be chosen, or -1 if there is none. */
export function edgeEnabled(options: Choice[], step: 1 | -1): number {
  const i = nextEnabled(options, step === 1 ? -1 : options.length, step);
  return i === -1 || i === options.length ? -1 : i;
}

/**
 * The row whose label starts with what the user typed, or -1. The search starts after `from`
 * and wraps. When the user types one letter again and again ("aaa"), it goes to the next row
 * that starts with that letter, as a native select does.
 */
export function typeahead(options: Choice[], query: string, from: number): number {
  const q = query.toLowerCase();
  if (!q) return -1;
  const repeated = q.length > 1 && [...q].every((c) => c === q[0]);
  const prefix = repeated ? q[0] : q;
  // A longer query keeps the current row if it still matches; one letter moves on.
  const start = q.length > 1 && !repeated ? from : from + 1;
  const n = options.length;
  for (let k = 0; k < n; k++) {
    const i = (((start + k) % n) + n) % n;
    if (!options[i].disabled && options[i].label.toLowerCase().startsWith(prefix)) return i;
  }
  return -1;
}

export interface Rect {
  top: number;
  bottom: number;
  left: number;
  width: number;
}

export interface Placement {
  top: number;
  left: number;
  minWidth: number;
  maxWidth: number;
  maxHeight: number;
  above: boolean;
}

/** The gap between the trigger and the menu, and the margin the menu keeps from the window edge. */
export const GAP = 4;
export const MARGIN = 8;
export const MAX_HEIGHT = 320;
/** The menu may be wider than its trigger, up to this, so a short trigger can show long rows. */
export const MAX_WIDTH = 360;

/**
 * Where the menu goes: below the trigger and left-aligned with it, at least as wide. It goes
 * above only when it does not fit below and there is more room above. It is at most as wide as
 * the trigger or MAX_WIDTH, whichever is wider. It never leaves the window: it is moved left if
 * it is too wide, and its height is capped by the room it has.
 * `menuHeight` and `menuWidth` are the menu's natural size.
 */
export function placeMenu(trigger: Rect, menuHeight: number, menuWidth: number, viewport: { width: number; height: number }): Placement {
  const below = viewport.height - trigger.bottom - GAP - MARGIN;
  const aboveRoom = trigger.top - GAP - MARGIN;
  const wanted = Math.min(menuHeight, MAX_HEIGHT);
  const above = wanted > below && aboveRoom > below;
  const maxHeight = Math.max(0, Math.min(MAX_HEIGHT, above ? aboveRoom : below));
  const height = Math.min(wanted, maxHeight);
  const maxWidth = Math.max(0, Math.min(viewport.width - 2 * MARGIN, Math.max(trigger.width, MAX_WIDTH)));
  const minWidth = Math.min(trigger.width, maxWidth);
  const width = Math.min(Math.max(menuWidth, minWidth), maxWidth);
  const left = Math.max(MARGIN, Math.min(trigger.left, viewport.width - MARGIN - width));
  const top = above ? trigger.top - GAP - height : trigger.bottom + GAP;
  return { top, left, minWidth, maxWidth, maxHeight, above };
}
