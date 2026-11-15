import { describe, expect, it } from "vitest";
import { edgeEnabled, GAP, MARGIN, MAX_HEIGHT, MAX_WIDTH, nextEnabled, placeMenu, typeahead } from "../src/lib/select";

const opts = (...labels: string[]) => labels.map((l) => (l.startsWith("!") ? { label: l.slice(1), disabled: true } : { label: l }));

describe("nextEnabled", () => {
  const o = opts("a", "!b", "c", "!d");

  it("moves down and up and skips disabled rows", () => {
    expect(nextEnabled(o, 0, 1)).toBe(2);
    expect(nextEnabled(o, 2, -1)).toBe(0);
    expect(nextEnabled(o, -1, 1)).toBe(0);
  });

  it("stops at the ends instead of wrapping", () => {
    expect(nextEnabled(o, 2, 1)).toBe(2);
    expect(nextEnabled(o, 0, -1)).toBe(0);
  });
});

describe("edgeEnabled", () => {
  it("is the first or the last row that can be chosen", () => {
    expect(edgeEnabled(opts("!a", "b", "c", "!d"), 1)).toBe(1);
    expect(edgeEnabled(opts("!a", "b", "c", "!d"), -1)).toBe(2);
  });

  it("is -1 when no row can be chosen", () => {
    expect(edgeEnabled(opts("!a", "!b"), 1)).toBe(-1);
    expect(edgeEnabled(opts("!a", "!b"), -1)).toBe(-1);
    expect(edgeEnabled([], 1)).toBe(-1);
  });
});

describe("typeahead", () => {
  const o = opts("All agents", "alpha", "beta", "!bravo", "billing");

  it("finds the next row that starts with the letter, without case, and wraps", () => {
    expect(typeahead(o, "b", 0)).toBe(2);
    expect(typeahead(o, "b", 2)).toBe(4); // skips the disabled "bravo"
    expect(typeahead(o, "b", 4)).toBe(2);
    expect(typeahead(o, "A", 1)).toBe(0);
  });

  it("matches a longer prefix and keeps the current row while it still matches", () => {
    expect(typeahead(o, "bi", 0)).toBe(4);
    expect(typeahead(o, "al", 1)).toBe(1);
    expect(typeahead(o, "all", 1)).toBe(0);
  });

  it("cycles through the rows when one letter is typed again and again", () => {
    expect(typeahead(o, "bb", 2)).toBe(4);
  });

  it("is -1 when nothing matches", () => {
    expect(typeahead(o, "z", 0)).toBe(-1);
    expect(typeahead(o, "", 0)).toBe(-1);
  });
});

describe("placeMenu", () => {
  const vp = { width: 1280, height: 800 };
  const trigger = (top: number, left = 100, width = 160) => ({ top, bottom: top + 32, left, width });

  it("opens below the trigger, left-aligned, at least as wide", () => {
    const p = placeMenu(trigger(100), 200, 120, vp);
    expect(p.above).toBe(false);
    expect(p.top).toBe(132 + GAP);
    expect(p.left).toBe(100);
    expect(p.minWidth).toBe(160);
    expect(p.maxWidth).toBe(MAX_WIDTH);
  });

  it("flips above only when it does not fit below and there is more room above", () => {
    const p = placeMenu(trigger(700), 200, 120, vp);
    expect(p.above).toBe(true);
    expect(p.top).toBe(700 - GAP - 200);
    // It does not fit either way but there is more room below: it stays below and scrolls.
    const q = placeMenu(trigger(300), 600, 120, vp);
    expect(q.above).toBe(false);
    expect(q.maxHeight).toBe(MAX_HEIGHT);
    const small = placeMenu(trigger(150), 600, 120, { width: 400, height: 500 });
    expect(small.above).toBe(false);
    expect(small.maxHeight).toBe(500 - 182 - GAP - MARGIN);
  });

  it("caps the height by the room on its side", () => {
    const p = placeMenu(trigger(200), 300, 120, { width: 1280, height: 440 });
    expect(p.above).toBe(false);
    expect(p.maxHeight).toBe(440 - 232 - GAP - MARGIN);
    expect(placeMenu(trigger(700), 1000, 120, vp).maxHeight).toBe(MAX_HEIGHT);
  });

  it("stays inside the window", () => {
    const right = placeMenu(trigger(100, 1200, 70), 100, 300, vp);
    expect(right.left).toBe(1280 - MARGIN - 300);
    const narrow = placeMenu(trigger(100, 10, 395), 100, 500, { width: 400, height: 800 });
    expect(narrow.maxWidth).toBe(400 - 2 * MARGIN);
    expect(narrow.minWidth).toBe(400 - 2 * MARGIN);
    expect(narrow.left).toBe(MARGIN);
  });

  it("may be wider than a short trigger, up to the maximum width", () => {
    const p = placeMenu(trigger(100, 100, 120), 100, 1000, vp);
    expect(p.maxWidth).toBe(MAX_WIDTH);
    expect(placeMenu(trigger(100, 100, 500), 100, 1000, vp).maxWidth).toBe(500);
  });
});
