// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CallerContext, HealthContext } from "../src/components/Layout";
import type { Caller } from "../src/lib/access";
import { ApiError, type AgentPayload, type Api, type ApplyResult, type Definition, type EnvApplyResult, type Health } from "../src/lib/api";
import { ApiContext } from "../src/lib/hooks";
import { AgentEditor } from "../src/pages/AgentEditor";
import { EnvironmentEditor } from "../src/pages/Environments";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const ADMIN: Caller = { project: "p", role: "admin", member: { id: "key_ada", name: "ada" }, installation: false, legacy: false };
const MEMBER: Caller = { ...ADMIN, role: "member", member: { id: "key_bob", name: "bob" } };
const HEALTH = { status: "ok", sandbox_image: "ghcr.io/bob-sandbox/bobos-sandbox:0.5.3" } as unknown as Health;

const stored: Definition = {
  name: "pr-reviewer", description: "Reviews.", instructions: "You review.", groups: ["read", "skill"], mode: null,
  skills: ["review-checklist"], subagents: [], mcp_servers: {}, hooks: {}, approval: "ask", max_turns: 5, max_cost: null,
  secrets: [], files: { "rules/style.md": "Be short.", "skills/review-checklist/SKILL.md": "# list" },
};

const plan = (over: Partial<ApplyResult> = {}): ApplyResult => ({ id: "x", version: 1, action: "create", changes: [], warnings: [], dry_run: true, ...over });

function fakeApi(dryAgent: (p: AgentPayload) => ApplyResult | Error = (p) => plan({ id: String(p.manifest.name) })) {
  return {
    applyAgent: vi.fn(async (p: AgentPayload, dry: boolean) => {
      if (!dry) return plan({ id: String(p.manifest.name), dry_run: undefined });
      const r = dryAgent(p);
      if (r instanceof Error) throw r;
      return r;
    }),
    agent: vi.fn(async () => ({ id: stored.name, name: stored.name, version: 3, definition: stored, archived: false, created_at: null, updated_at: null })),
    usableSecrets: vi.fn(async () => [{ name: "GITHUB_TOKEN", updated_at: "" }]),
    applyEnvironment: vi.fn(async (b: Record<string, unknown>, dry: boolean): Promise<EnvApplyResult> =>
      ({ name: String(b.name), action: "create", changes: [], image: "i", status: "ready", warnings: [], dry_run: dry || undefined })),
    environment: vi.fn(async () => ({ name: "data", description: "Data.", image: "i", base_image: HEALTH.sandbox_image, status: "ready" as const, network: { mode: "open" as const } })),
  };
}

let root: Root | undefined;
let host: HTMLDivElement;

async function render(api: ReturnType<typeof fakeApi>, path: string, caller: Caller = ADMIN) {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  const router = createMemoryRouter([
    { path: "/agents/new", element: <AgentEditor /> },
    { path: "/agents/:id/edit", element: <AgentEditor /> },
    { path: "/agents/:id", element: <div className="page">agent page</div> },
    { path: "/environments/new", element: <EnvironmentEditor /> },
    { path: "/environments/:name/edit", element: <EnvironmentEditor /> },
    { path: "/environments/:name", element: <div className="page">environment page</div> },
  ], { initialEntries: [path] });
  await act(async () => {
    root!.render(
      <ApiContext.Provider value={api as unknown as Api}>
        <CallerContext.Provider value={caller}>
          <HealthContext.Provider value={{ health: HEALTH }}>
            <RouterProvider router={router} />
          </HealthContext.Provider>
        </CallerContext.Provider>
      </ApiContext.Provider>,
    );
  });
  await until(() => !host.querySelector(".loading"));
}

async function until(ok: () => unknown) {
  for (let i = 0; i < 150; i++) {
    if (ok()) return;
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
  }
  throw new Error("timed out");
}

const text = () => host.textContent ?? "";
const button = (label: string) => [...host.querySelectorAll("button")].find((b) => b.textContent?.trim() === label)!;
const field = (label: string) => [...host.querySelectorAll(".field")].find((f) => f.querySelector(".field-label")?.textContent === label)!;
const input = <T extends HTMLElement = HTMLInputElement>(label: string) => field(label).querySelector<T>("input, textarea")!;
const click = (el: Element) => act(async () => { (el as HTMLElement).click(); });
async function type(el: HTMLInputElement | HTMLTextAreaElement, value: string) {
  const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  await act(async () => {
    Object.getOwnPropertyDescriptor(proto, "value")!.set!.call(el, value);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

afterEach(() => {
  act(() => root?.unmount());
  root = undefined;
  host?.remove();
});

describe("the new-agent form", () => {
  it("checks the agent with a dry run and creates it with the same body", async () => {
    const api = fakeApi();
    await render(api, "/agents/new");
    expect(button("Create agent").disabled).toBe(true);
    await type(input("Agent name"), "release-notes");
    await type(input("Description"), "Writes release notes.");
    await until(() => text().includes("Write the instructions"));
    await type(input<HTMLTextAreaElement>("Instructions"), "You write release notes.\n");
    await until(() => text().includes("Create makes the agent release-notes"));
    expect(api.applyAgent).toHaveBeenLastCalledWith(
      { manifest: { name: "release-notes", description: "Writes release notes." }, instructions: "You write release notes.", files: {} }, true);
    expect(host.querySelector(".summary-card")!.textContent).toContain("Writes release notes.");
    await click(button("Create agent"));
    await until(() => text().includes("agent page"));
    expect(api.applyAgent).toHaveBeenLastCalledWith(expect.objectContaining({ instructions: "You write release notes." }), false);
  });

  it("shows the server's error next to its field and keeps Create off", async () => {
    const api = fakeApi((p) => ((p.manifest.limits as { max_turns?: unknown } | undefined)?.max_turns === 0
      ? new ApiError("limits.max_turns must be a positive integer", 422, "invalid_manifest") : plan()));
    await render(api, "/agents/new");
    await type(input("Agent name"), "a");
    await type(input<HTMLTextAreaElement>("Instructions"), "Do it.");
    await click([...host.querySelectorAll("button.disclosure")].find((b) => b.textContent?.startsWith("Limits"))!);
    await type(input("Max turns"), "0");
    await until(() => field("Max turns").querySelector("[role=alert]"));
    expect(field("Max turns").querySelector("[role=alert]")!.textContent).toBe("limits.max_turns must be a positive integer");
    expect(button("Create agent").disabled).toBe(true);
    await type(input("Max turns"), "30");
    await until(() => !host.querySelector("[role=alert]") && text().includes("Create makes"));
    expect(button("Create agent").disabled).toBe(false);
  });

  it("starts from an example, and the form shows the example's files", async () => {
    const api = fakeApi();
    await render(api, "/agents/new");
    await click(button("Template or file"));
    const card = [...host.querySelectorAll(".template-card")].find((c) => c.querySelector(".template-name")?.textContent === "pr-reviewer")!;
    await click(card);
    await until(() => host.querySelector(".editor-tab"));
    expect([...host.querySelectorAll(".editor-tab [role=tab]")].map((t) => t.textContent)).toContain("rules/style.md");
    await click(button("Fill in a form"));
    expect(input("Agent name").value).toBe("pr-reviewer");
    expect([...host.querySelectorAll(".file-list li")].map((l) => l.textContent)).toContain("skills/review-checklist/SKILL.md");
    await until(() => text().includes("Create makes the agent pr-reviewer"));
    await click(button("Create agent"));
    await until(() => text().includes("agent page"));
    const [body] = api.applyAgent.mock.calls.at(-1)!;
    expect(body.manifest).toMatchObject({ name: "pr-reviewer", skills: ["./skills/review-checklist"], subagents: ["./agents/test-runner.md"] });
    expect(Object.keys(body.files)).toContain("hooks/check-command.sh");
  });
});

describe("the agent File view", () => {
  it("says why Create is off when agent.md has a bad name", async () => {
    const api = fakeApi();
    await render(api, "/agents/new?view=file");
    await click([...host.querySelectorAll(".template-card")].find((c) => c.querySelector(".template-name")?.textContent === "hello")!);
    const md = host.querySelector<HTMLTextAreaElement>("textarea[aria-label='Text of agent.md']")!;
    await type(md, md.value.replace("name: hello", "name: My_Agent"));
    await until(() => text().includes("Use 1 to 63 lowercase letters"));
    expect(button("Create agent").disabled).toBe(true);
  });

  it("opens a folded section of the form when the server's error is about its field", async () => {
    const api = fakeApi((p) => ((p.manifest.limits as { max_turns?: unknown } | undefined)?.max_turns === 0
      ? new ApiError("limits.max_turns must be a positive integer", 422, "invalid_manifest") : plan()));
    await render(api, "/agents/new?view=file");
    await click([...host.querySelectorAll(".template-card")].find((c) => c.querySelector(".template-name")?.textContent === "hello")!);
    const md = host.querySelector<HTMLTextAreaElement>("textarea[aria-label='Text of agent.md']")!;
    await type(md, md.value.replace("name: hello", "name: hello\nlimits:\n  max_turns: 0"));
    await until(() => text().includes("limits.max_turns must be a positive integer"));
    await click(button("Fill in a form"));
    await until(() => field("Max turns")?.querySelector("[role=alert]"));
  });
});

describe("the agent edit form", () => {
  it("opens filled in, with Save off until something changes, and keeps what the form does not show", async () => {
    const api = fakeApi((p) => plan({ id: "pr-reviewer", version: p.manifest.approval === "auto" ? 4 : 3, action: p.manifest.approval === "auto" ? "update" : "unchanged", changes: p.manifest.approval === "auto" ? ["approval"] : [] }));
    await render(api, "/agents/pr-reviewer/edit");
    expect(input("Agent name").readOnly).toBe(true);
    expect(input<HTMLTextAreaElement>("Instructions").value).toBe("You review.");
    await until(() => text().includes("Nothing changes"));
    expect(button("Save").disabled).toBe(true);
    // Through agent.md and back: still nothing to save.
    await click(button("agent.md"));
    await click(button("Form"));
    expect(button("Save").disabled).toBe(true);
    await click(button("Bob decides"));
    await until(() => text().includes("Save stores version 4"));
    expect(text()).toContain("Changes: approval");
    await click(button("Save"));
    await until(() => text().includes("agent page"));
    const [body, dry] = api.applyAgent.mock.calls.at(-1)!;
    expect(dry).toBe(false);
    expect(body.manifest).toMatchObject({ name: "pr-reviewer", approval: "auto", skills: ["./skills/review-checklist"], groups: ["read", "skill"] });
    expect(body.files).toEqual(stored.files);
  });
});

describe("the environment form", () => {
  it("creates an environment with a limited network, packages and variables", async () => {
    const api = fakeApi();
    await render(api, "/environments/new");
    await type(input("Name"), "data");
    await click(button("Limited"));
    await type(input<HTMLTextAreaElement>("Allowed hosts"), "pypi.org\nfiles.pythonhosted.org");
    await click([...host.querySelectorAll("button.disclosure")].find((b) => b.textContent?.startsWith("Packages"))!);
    await type(input<HTMLTextAreaElement>("pip"), "pandas  pytest==8.3.0");
    await click([...host.querySelectorAll("button.disclosure")].find((b) => b.textContent?.startsWith("Variables"))!);
    await click(button("+ Add variable"));
    await type(host.querySelector<HTMLInputElement>("[aria-label='Name 1']")!, "CI");
    await type(host.querySelector<HTMLInputElement>("[aria-label='Value 1']")!, "1");
    await click(button("+ GITHUB_TOKEN"));
    await until(() => text().includes("Create makes the environment data"));
    await click(button("Create environment"));
    await until(() => text().includes("environment page"));
    expect(api.applyEnvironment).toHaveBeenLastCalledWith({
      name: "data", network: { mode: "restricted", allow: ["pypi.org", "files.pythonhosted.org"] },
      packages: { pip: ["pandas", "pytest==8.3.0"] }, env: { CI: "1" }, secrets: ["GITHUB_TOKEN"],
    }, false);
  });

  it("puts the server's error next to its field", async () => {
    const api = fakeApi();
    api.applyEnvironment.mockImplementation(async (b) => {
      if ((b.packages as { npm?: string[] } | undefined)?.npm) throw new ApiError("packages.npm must be a list of package names", 422, "invalid_environment");
      return { name: String(b.name), action: "create", changes: [], image: "i", status: "ready", warnings: [] };
    });
    await render(api, "/environments/new");
    await type(input("Name"), "data");
    await click([...host.querySelectorAll("button.disclosure")].find((b) => b.textContent?.startsWith("Packages"))!);
    await type(input<HTMLTextAreaElement>("npm"), "bad|name");
    await until(() => field("npm").querySelector("[role=alert]"));
    expect(button("Create environment").disabled).toBe(true);
  });

  it("applies an archived environment again with no edit, to restore it", async () => {
    const api = fakeApi();
    api.environment.mockResolvedValue({ name: "data", description: "Data.", image: "i", base_image: HEALTH.sandbox_image, status: "ready", network: { mode: "open" }, archived: true } as never);
    api.applyEnvironment.mockImplementation(async (b, dry) => ({ name: String(b.name), action: "update", changes: ["archived"], image: "i", status: "ready", warnings: [], dry_run: dry || undefined }));
    await render(api, "/environments/data/edit");
    await until(() => text().includes("Save updates data"));
    expect(button("Save").disabled).toBe(false);
    await click(button("Save"));
    await until(() => text().includes("environment page"));
    expect(api.applyEnvironment).toHaveBeenLastCalledWith({ name: "data", description: "Data.", network: { mode: "open" } }, false);
  });

  it("opens an environment filled in, and a member cannot save", async () => {
    const api = fakeApi();
    await render(api, "/environments/data/edit", MEMBER);
    expect(input("Name").value).toBe("data");
    expect(input("Name").readOnly).toBe(true);
    expect(text()).toContain("Only an admin can change environments.");
    expect(button("Save").disabled).toBe(true);
    expect(api.applyEnvironment).not.toHaveBeenCalled();
  });
});
