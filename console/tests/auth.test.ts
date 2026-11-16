// @vitest-environment jsdom
import { createElement } from "react";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../src/App";
import { captureToken, readToken, tokenFromHash, watchTokenHash } from "../src/lib/auth";

// React's act() needs this flag outside a test framework that sets it.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

/** What `bobos console` does in a tab that is already open: only the fragment changes, no reload. */
function loadHash(hash: string) {
  window.history.replaceState(null, "", `/console/sessions${hash}`);
  window.dispatchEvent(new HashChangeEvent("hashchange"));
}

beforeEach(() => {
  sessionStorage.clear();
  window.history.replaceState(null, "", "/console/sessions");
  // No server in these tests: every API call fails at once, except the caller (an older server).
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/v1/me") return new Response('{"detail":"Not Found"}', { status: 404 });
    throw new TypeError("no server in this test");
  }));
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the token in the URL fragment", () => {
  it("is read, stored and removed from the address bar at load", () => {
    expect(tokenFromHash("#token=abc&x=1")).toBe("abc");
    expect(tokenFromHash("#other=1")).toBeUndefined();
    window.history.replaceState(null, "", "/console/sessions?q=1#token=bobos_first");
    expect(captureToken()).toBe("bobos_first");
    expect(readToken()).toBe("bobos_first");
    expect(window.location.hash).toBe("");
    expect(window.location.pathname + window.location.search).toBe("/console/sessions?q=1");
  });

  it("is taken on a hash change without a reload, and removed from the address bar", () => {
    const seen: string[] = [];
    const stop = watchTokenHash((t) => seen.push(t));
    loadHash("#token=bobos_second");
    expect(seen).toEqual(["bobos_second"]);
    expect(readToken()).toBe("bobos_second");
    expect(window.location.hash).toBe("");
    loadHash("#section");
    expect(seen).toEqual(["bobos_second"]);
    stop();
    loadHash("#token=bobos_third");
    expect(seen).toEqual(["bobos_second"]);
  });

  it("signs the open sign-in page in (regression: it needed a reload)", async () => {
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    await act(async () => {
      root.render(createElement(MemoryRouter, { initialEntries: ["/no-such-page"] }, createElement(App, {})));
    });
    expect(container.textContent).toContain("Or paste the API token");
    expect(container.textContent).toContain("--stack <name>");
    expect(container.textContent).toContain("--server <name>");
    expect(container.textContent).not.toContain("--project");
    expect(container.textContent).not.toContain("the machine that runs Bob OS");

    await act(async () => loadHash("#token=bobos_from_cli"));
    expect(container.textContent).not.toContain("Or paste the API token");
    expect(container.textContent).toContain("Page not found");
    expect(readToken()).toBe("bobos_from_cli");
    expect(window.location.hash).toBe("");
    await act(async () => root.unmount());
    container.remove();
  });
});
