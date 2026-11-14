import { describe, expect, it } from "vitest";
import { bobDark, bobLight, themes } from "../src/theme/themes";

function lum(hex: string): number {
  const v = hex.replace("#", "").slice(0, 6);
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(v.slice(i, i + 2), 16) / 255)
    .map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
const contrast = (a: string, b: string) => {
  const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p);
  return (x + 0.05) / (y + 0.05);
};

describe("themes", () => {
  it("define the same tokens", () => {
    expect(Object.keys(bobLight.tokens).sort()).toEqual(Object.keys(bobDark.tokens).sort());
  });

  it.each(themes)("$label keeps panel, deep panel and code chips apart", (t) => {
    const k = t.tokens;
    expect(k["bg-panel"]).not.toBe(k["bg-deep"]);
    expect(k["bg-code"]).not.toBe(k["bg-panel"]);
    expect(k["bg-code"]).not.toBe(k["bg-page"]);
    expect(k["user-bubble"]).not.toBe(k["bg-deep"]);
  });

  it.each(themes)("$label status dots stand out on the status bar (3:1)", (t) => {
    for (const dot of ["status-good", "status-warn", "status-bad"]) {
      expect(contrast(t.tokens[dot], t.tokens["status-bar"]), dot).toBeGreaterThanOrEqual(3);
    }
  });

  it("Bob Light state colours and links reach 4.5:1 on the gray layers", () => {
    const k = bobLight.tokens;
    for (const fg of ["error", "warning", "success", "success-soft", "deleted-soft", "text-muted"]) {
      for (const bg of ["bg-page", "bg-panel", "bg-hover"]) expect(contrast(k[fg], k[bg]), `${fg} on ${bg}`).toBeGreaterThanOrEqual(4.5);
    }
    for (const bg of ["bg-hover", "bg-tab"]) expect(contrast(k["link-strong"], k[bg]), bg).toBeGreaterThanOrEqual(4.5);
    expect(contrast(k["border-strong"], k["bg-raised"])).toBeGreaterThanOrEqual(3);
  });

  it("Bob Dark links on hover and tab backgrounds reach 4.5:1", () => {
    const k = bobDark.tokens;
    for (const bg of ["bg-hover", "bg-tab"]) expect(contrast(k["link-strong"], k[bg]), bg).toBeGreaterThanOrEqual(4.5);
  });
});
