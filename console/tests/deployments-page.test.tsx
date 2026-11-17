// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CallerContext } from "../src/components/Layout";
import type { Caller } from "../src/lib/access";
import { ApiError, type Api, type Deployment, type DeploymentApplyResult, type NewDeployment } from "../src/lib/api";
import { browserZone } from "../src/lib/deployment";
import { ApiContext } from "../src/lib/hooks";
import { DeploymentDetail, Deployments } from "../src/pages/Deployments";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const ADMIN: Caller = { project: "p", role: "admin", member: { id: "key_ada", name: "ada" }, installation: false, legacy: false };
const MEMBER: Caller = { ...ADMIN, role: "member", member: { id: "key_bob", name: "bob" } };

const dep = (name: string, over: Partial<Deployment> = {}): Deployment => ({
  name, project: "p", description: `About ${name}`, agent: "hello", agent_version: 2, environment: "default", repository: null,
  message: `Secret plan for ${name}`, schedule: { cron: "0 9 * * 1-5", timezone: "America/Chicago" }, state: "active", paused_reason: null,
  owner: { id: "key_ada", name: "ada" }, next_run_at: "2026-11-17T15:00:00Z", created_at: "2026-11-16T10:00:00Z", updated_at: "2026-11-16T10:00:00Z", ...over,
});

const created = (over: Partial<DeploymentApplyResult> = {}): DeploymentApplyResult => ({
  name: "preview", action: "create", changes: [], agent_version: 2, warnings: [], dry_run: true,
  upcoming_runs_at: ["2026-11-17T15:00:00Z", "2026-11-18T15:00:00Z", "2026-11-19T15:00:00Z", "2026-11-20T15:00:00Z"], ...over,
});

function fakeApi(rows: Deployment[], dryRun: (body: NewDeployment) => DeploymentApplyResult | Error = () => created()) {
  const list = [...rows];
  const api = {
    deployments: vi.fn(async () => list.map((d) => ({ ...d }))),
    deployment: vi.fn(async (name: string) => ({ ...list.find((d) => d.name === name)!, upcoming_runs_at: [] })),
    deploymentRuns: vi.fn(async () => []),
    setDeployment: vi.fn(async (name: string, what: string) => {
      const d = list.find((x) => x.name === name)!;
      d.state = what === "pause" ? "paused" : what === "unpause" ? "active" : "archived";
      return d;
    }),
    applyDeployment: vi.fn(async (body: NewDeployment, dry: boolean) => {
      if (dry) {
        const r = dryRun(body);
        if (r instanceof Error) throw r;
        return r;
      }
      const next = dep(body.name, { message: body.message, context: body.context ?? null, schedule: { cron: body.schedule?.cron ?? null, timezone: body.schedule?.timezone ?? "UTC" }, agent_version: body.agent_version ?? 2 });
      const i = list.findIndex((d) => d.name === body.name);
      if (i >= 0) list[i] = next;
      else list.push(next);
      return { ...created({ name: body.name }), dry_run: undefined, upcoming_runs_at: undefined };
    }),
    agents: vi.fn(async () => [{ id: "hello", name: "hello", description: "", version: 2, updated_at: null, archived: false }]),
    environments: vi.fn(async () => [{ name: "default", image: "i", status: "ready" as const }]),
    agentVersions: vi.fn(async () => [{ version: 1, created_at: null }, { version: 2, created_at: null }]),
    memoryStores: vi.fn(async () => []),
  };
  return api;
}

let root: Root | undefined;
let host: HTMLDivElement;

async function render(api: ReturnType<typeof fakeApi>, caller: Caller = ADMIN, path = "/deployments") {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  const router = createMemoryRouter([
    { path: "/deployments", element: <Deployments /> },
    { path: "/deployments/:name", element: <DeploymentDetail /> },
  ], { initialEntries: [path] });
  await act(async () => {
    root!.render(
      <ApiContext.Provider value={api as unknown as Api}>
        <CallerContext.Provider value={caller}>
          <RouterProvider router={router} />
        </CallerContext.Provider>
      </ApiContext.Provider>,
    );
  });
  await until(() => !host.querySelector(".loading"));
}

/** Let effects, timers and promises run until `ok` holds (at most about 3 seconds). */
async function until(ok: () => unknown) {
  for (let i = 0; i < 150; i++) {
    if (ok()) return;
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
  }
  throw new Error("timed out");
}

const $ = <T extends Element = HTMLElement>(sel: string) => host.querySelector<T>(sel)!;
const text = () => host.textContent ?? "";
const button = (label: string) => [...host.querySelectorAll("button")].find((b) => b.textContent?.trim() === label)!;
const click = (el: Element) => act(async () => { (el as HTMLElement).click(); });

/** Type into a React-controlled input or textarea. */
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

describe("the deployments table", () => {
  it("shows one compact row per deployment, without the message or the description", async () => {
    await render(fakeApi([dep("nightly")]));
    expect([...host.querySelectorAll("th")].map((th) => th.textContent)).toEqual(["Enabled", "Name", "Cron", "Agent", "Next run", "Updated at", ""]);
    const row = host.querySelector("tbody tr")!;
    expect(row.textContent).toContain("nightly");
    expect(row.textContent).toContain("0 9 * * 1-5");
    expect(row.textContent).toContain("v2");
    expect($(".table-card").textContent).not.toContain("Secret plan");
    expect($(".table-card").textContent).not.toContain("About nightly");
    expect(row.querySelector("[title='Time zone: America/Chicago']")).not.toBeNull();
  });

  it("shows No schedule for a deployment without one, in the list and on its page", async () => {
    const api = fakeApi([dep("on-demand", { schedule: { cron: null, timezone: "UTC" }, next_run_at: null })]);
    await render(api);
    const row = host.querySelector("tbody tr")!;
    expect(row.textContent).toContain("No schedule");
    expect(row.querySelector("[title^='Time zone']")).toBeNull();
    act(() => root?.unmount());
    host.remove();
    await render(api, ADMIN, "/deployments/on-demand");
    await until(() => text().includes("Next runs"));
    const card = [...host.querySelectorAll(".card")].find((c) => c.textContent?.startsWith("Schedule"))!;
    expect(card.textContent).toContain("No schedule");
    expect(card.textContent).not.toContain("none while");
  });

  it("pauses and unpauses with the Enabled switch", async () => {
    const api = fakeApi([dep("nightly"), dep("weekly", { state: "paused" })]);
    await render(api);
    const sw = (name: string) => $(`[aria-label='Enabled: ${name}']`);
    expect(sw("nightly").getAttribute("aria-checked")).toBe("true");
    expect(sw("weekly").getAttribute("aria-checked")).toBe("false");
    await click(sw("nightly"));
    await until(() => sw("nightly").getAttribute("aria-checked") === "false");
    expect(api.setDeployment).toHaveBeenCalledWith("nightly", "pause");
    await click(sw("weekly"));
    await until(() => sw("weekly").getAttribute("aria-checked") === "true");
    expect(api.setDeployment).toHaveBeenCalledWith("weekly", "unpause");
  });

  it("keeps each switch disabled until its own request ends", async () => {
    const api = fakeApi([dep("a"), dep("b")]);
    const done: Record<string, () => void> = {};
    const set = api.setDeployment.getMockImplementation()!;
    api.setDeployment.mockImplementation((name: string, what: string) =>
      new Promise((resolve) => { done[name] = () => resolve(set(name, what)); }));
    await render(api);
    const sw = (name: string) => $<HTMLButtonElement>(`[aria-label='Enabled: ${name}']`);
    await click(sw("a"));
    await click(sw("b"));
    expect(sw("a").disabled && sw("b").disabled).toBe(true);
    await act(async () => { done.b(); });
    await until(() => !sw("b").disabled);
    expect(sw("a").disabled).toBe(true);
    await act(async () => { done.a(); });
    await until(() => !sw("a").disabled);
  });

  it("disables the switch of an archived deployment and of one the caller may not change", async () => {
    await render(fakeApi([dep("old", { state: "archived" }), dep("theirs")]), MEMBER);
    await click($(".table-bar input[type=checkbox]"));
    await until(() => host.querySelector("[aria-label='Enabled: old']"));
    expect($<HTMLButtonElement>("[aria-label='Enabled: old']").disabled).toBe(true);
    expect($<HTMLButtonElement>("[aria-label='Enabled: theirs']").disabled).toBe(true);
    expect($("[aria-label='Enabled: theirs']").title).toMatch(/Only ada/);
  });
});

describe("the new-deployment panel", () => {
  const open = async (api = fakeApi([dep("nightly")])) => {
    await render(api);
    await click(button("Create deployment"));
    await until(() => host.querySelector(".side-panel"));
    return api;
  };
  const cron = () => $<HTMLInputElement>("input[placeholder^='e.g., 0 * * * *']");

  it("opens beside the table, with a placeholder row at the top", async () => {
    await open();
    expect($("[role=dialog]").getAttribute("aria-label")).toBe("New deployment");
    const first = host.querySelector("tbody tr")!;
    expect(first.className).toBe("row-draft");
    expect(first.textContent).toContain("New deployment");
    expect(first.textContent).toContain("–");
    expect(button("Create")).toBeDefined();
    await click(button("Cancel"));
    expect(host.querySelector(".side-panel")).toBeNull();
    expect(host.querySelector(".row-draft")).toBeNull();
  });

  it("fills the cron expression from a preset", async () => {
    await open();
    await click(button("Weekdays 09:00"));
    expect(cron().value).toBe("0 9 * * 1-5");
  });

  it("previews the next three fire times with a dry run", async () => {
    const api = await open();
    await type(cron(), "0 * * * *");
    await until(() => text().includes("Next runs"));
    const [body, dry] = api.applyDeployment.mock.calls.at(-1)!;
    expect(dry).toBe(true);
    expect(body).toMatchObject({ name: "preview", agent: "hello", schedule: { cron: "0 * * * *" } });
    expect($(".schedule-preview").textContent!.split("·")).toHaveLength(3);
  });

  it("shows the server's error inline when the dry run fails", async () => {
    await open(fakeApi([], () => new ApiError("schedule.cron '0 0 30 2 *' never fires", 422, "invalid_schedule")));
    await type(cron(), "0 0 30 2 *");
    await until(() => text().includes("never fires"));
    expect($(".schedule-preview").className).toContain("error-text");
  });

  it("warns before Create when the name is taken", async () => {
    await open(fakeApi([dep("nightly")], (b) => created(b.name === "nightly" ? { name: "nightly", action: "update", changes: ["message", "schedule"] } : {})));
    await type($<HTMLInputElement>("input[placeholder='Enter deployment name']"), "nightly");
    await type(cron(), "0 * * * *");
    await until(() => text().includes("already exists"));
    expect(text()).toContain("Create updates it: schedule.");
  });

  it("creates the deployment, closes the panel and highlights the new row", async () => {
    const api = await open(fakeApi([]));
    await type($<HTMLInputElement>("input[placeholder='Enter deployment name']"), "every-minute");
    await type(cron(), "* * * * *");
    await type($<HTMLTextAreaElement>("textarea[placeholder^='What should Bob do']"), "Say hello.");
    const loads = api.deployments.mock.calls.length;
    await click(button("Create"));
    await until(() => !host.querySelector(".side-panel"));
    const [body, dry] = api.applyDeployment.mock.calls.at(-1)!;
    expect(dry).toBe(false);
    expect(body).toMatchObject({ name: "every-minute", agent: "hello", message: "Say hello.", schedule: { cron: "* * * * *" } });
    await until(() => host.querySelector(".row-fresh"));
    expect(api.deployments.mock.calls.length).toBeGreaterThan(loads);
    expect($(".row-fresh").textContent).toContain("every-minute");
  });

  it("checks the context as JSON, blocks Create while it is not an object, and formats it", async () => {
    const api = await open(fakeApi([]));
    await type($<HTMLInputElement>("input[placeholder='Enter deployment name']"), "with-context");
    await type(cron(), "* * * * *");
    await type($<HTMLTextAreaElement>("textarea[placeholder^='What should Bob do']"), "Go.");
    const context = $<HTMLTextAreaElement>("#deployment-context");
    await type(context, "[1, 2]");
    expect(text()).toContain("must be a JSON object");
    expect(button("Create").disabled).toBe(true);
    await type(context, '{"team":"web","n":1}');
    expect(text()).not.toContain("must be a JSON object");
    await click(button("Format"));
    expect(context.value).toBe('{\n  "team": "web",\n  "n": 1\n}');
    await click(button("Create"));
    await until(() => !host.querySelector(".side-panel"));
    expect(api.applyDeployment.mock.calls.at(-1)![0]).toMatchObject({ context: { team: "web", n: 1 } });
  });

  it("creates a deployment without a schedule from an empty cron", async () => {
    const api = await open(fakeApi([]));
    await type($<HTMLInputElement>("input[placeholder='Enter deployment name']"), "on-demand");
    await type($<HTMLTextAreaElement>("textarea[placeholder^='What should Bob do']"), "Say hello.");
    expect(text()).toContain("No schedule");
    // The form's time zone is the browser's: kept unless it is UTC, the server's default.
    const none = browserZone() === "UTC" ? null : { cron: null, timezone: browserZone() };
    await until(() => api.applyDeployment.mock.calls.length > 0);
    const [preview, dry] = api.applyDeployment.mock.calls.at(-1)!;
    expect([preview.schedule, dry]).toEqual([none, true]);
    expect(text()).not.toContain("Next runs");
    expect(button("Create").disabled).toBe(false);
    await click(button("Create"));
    await until(() => !host.querySelector(".side-panel"));
    const [body, saved] = api.applyDeployment.mock.calls.at(-1)!;
    expect(saved).toBe(false);
    expect(body).toMatchObject({ name: "on-demand", message: "Say hello.", schedule: none });
    await until(() => host.querySelector(".row-fresh"));
    expect($(".row-fresh").textContent).toContain("No schedule");
  });

  it("asks before it discards edits", async () => {
    await open();
    await type(cron(), "0 * * * *");
    await click(button("Cancel"));
    expect(text()).toContain("Discard the new deployment?");
    await click(button("Discard"));
    await until(() => !host.querySelector(".side-panel"));
  });
});

describe("editing a deployment", () => {
  const edit = async (api: ReturnType<typeof fakeApi>, name: string, caller: Caller = ADMIN) => {
    await render(api, caller);
    await click($(`[aria-label='Edit ${name}']`));
    await until(() => host.querySelector(".side-panel"));
  };
  const message = () => $<HTMLTextAreaElement>("textarea[placeholder^='What should Bob do']");

  it("opens the panel prefilled, with the name locked and the row highlighted", async () => {
    await edit(fakeApi([dep("nightly", { agent_version: 1 })]), "nightly");
    expect($("[role=dialog]").getAttribute("aria-label")).toBe("Edit deployment");
    const name = $<HTMLInputElement>("input[placeholder='Enter deployment name']");
    expect(name.value).toBe("nightly");
    expect(name.readOnly).toBe(true);
    expect($<HTMLInputElement>("input[placeholder^='e.g., 0 * * * *']").value).toBe("0 9 * * 1-5");
    expect(message().value).toBe("Secret plan for nightly");
    expect($<HTMLTextAreaElement>("textarea[placeholder='What the deployment is for']").value).toBe("About nightly");
    expect(host.querySelector("tbody tr.row-editing")!.textContent).toContain("nightly");
    expect(host.querySelector("tbody tr.row-draft")).toBeNull();
    expect(text()).not.toContain("New deployment");
    expect(button("Save").disabled).toBe(true);
  });

  it("saves with the pinned version, lists the changes first, and refreshes", async () => {
    const api = fakeApi([dep("nightly", { agent_version: 1 })], (b) => created({ name: b.name, action: "update", changes: ["message"] }));
    await edit(api, "nightly");
    await type(message(), "A new plan.");
    await until(() => text().includes("Save changes: message."));
    const [preview] = api.applyDeployment.mock.calls.at(-1)!;
    expect(preview).toMatchObject({ name: "nightly", agent_version: 1 });
    const loads = api.deployments.mock.calls.length;
    await click(button("Save"));
    await until(() => !host.querySelector(".side-panel"));
    const [body, dry] = api.applyDeployment.mock.calls.at(-1)!;
    expect(dry).toBe(false);
    expect(body).toMatchObject({ name: "nightly", agent_version: 1, message: "A new plan.", schedule: { cron: "0 9 * * 1-5", timezone: "America/Chicago" } });
    await until(() => api.deployments.mock.calls.length > loads);
  });

  it("edits a deployment without a schedule, and clears the cron of one with a schedule", async () => {
    const api = fakeApi([dep("on-demand", { schedule: { cron: null, timezone: "UTC" } }), dep("chicago", { schedule: { cron: null, timezone: "America/Chicago" } }), dep("nightly")],
      (b) => created({ name: b.name, action: "update", changes: ["message"] }));
    await edit(api, "on-demand");
    expect($<HTMLInputElement>("input[placeholder^='e.g., 0 * * * *']").value).toBe("");
    await type(message(), "A new plan.");
    await until(() => text().includes("Save changes: message."));
    await click(button("Save"));
    await until(() => !host.querySelector(".side-panel"));
    expect(api.applyDeployment.mock.calls.at(-1)![0]).toMatchObject({ name: "on-demand", message: "A new plan.", schedule: null });
    // A time zone other than UTC is sent back as it is, so that the schedule does not change.
    await click($("[aria-label='Edit chicago']"));
    await until(() => host.querySelector(".side-panel"));
    await type(message(), "A new plan.");
    await until(() => text().includes("Save changes: message."));
    await click(button("Save"));
    await until(() => !host.querySelector(".side-panel"));
    expect(api.applyDeployment.mock.calls.at(-1)![0]).toMatchObject({ name: "chicago", message: "A new plan.", schedule: { cron: null, timezone: "America/Chicago" } });
    await click($("[aria-label='Edit nightly']"));
    await until(() => host.querySelector(".side-panel"));
    await type($<HTMLInputElement>("input[placeholder^='e.g., 0 * * * *']"), "");
    await until(() => text().includes("No schedule"));
    expect(button("Save").disabled).toBe(false);
    await click(button("Save"));
    await until(() => !host.querySelector(".side-panel"));
    expect(api.applyDeployment.mock.calls.at(-1)![0]).toMatchObject({ name: "nightly", schedule: { cron: null, timezone: "America/Chicago" } });
  });

  it("prefills the context, and the deployment's page shows it", async () => {
    const api = fakeApi([dep("nightly", { context: { team: "web" } })]);
    await edit(api, "nightly");
    expect($<HTMLTextAreaElement>("#deployment-context").value).toBe('{\n  "team": "web"\n}');
    act(() => root?.unmount());
    host.remove();
    await render(api, ADMIN, "/deployments/nightly");
    await until(() => text().includes("Context"));
    expect(text()).toContain('"team": "web"');
  });

  it("keeps the memory stores and their instructions on a save, and the deployment's page shows them", async () => {
    const memory = [{ store: "notes", access: "read_only" as const, instructions: "Read the lessons first." }];
    const api = fakeApi([dep("nightly", { agent_version: 1, memory_stores: memory })], (b) => created({ name: b.name, action: "update", changes: ["message"] }));
    await edit(api, "nightly");
    expect($(".memory-attach").textContent).toContain("notes");
    expect($(".memory-attach").textContent).toContain("Read the lessons first.");
    await type(message(), "A new plan.");
    await click(button("Save"));
    await until(() => !host.querySelector(".side-panel"));
    const [body] = api.applyDeployment.mock.calls.at(-1)!;
    expect(body.memory_stores).toEqual([{ store: "notes", access: "read_only", instructions: "Read the lessons first." }]);
    act(() => root?.unmount());
    host.remove();
    await render(fakeApi([dep("nightly", { memory_stores: memory })]), ADMIN, "/deployments/nightly");
    await until(() => text().includes("Memory"));
    expect(host.querySelector("a[href='/memory/notes']")).not.toBeNull();
    expect(text()).toContain("Read only");
  });

  it("opens from the deployment's page", async () => {
    await render(fakeApi([dep("nightly")]), ADMIN, "/deployments/nightly");
    await until(() => button("Edit"));
    await click(button("Edit"));
    await until(() => host.querySelector(".side-panel"));
    expect($("[role=dialog]").getAttribute("aria-label")).toBe("Edit deployment");
  });

  it("tells an admin who is not the owner that they become the owner", async () => {
    await edit(fakeApi([dep("theirs", { owner: { id: "key_bob", name: "bob" } })]), "theirs");
    expect(text()).toContain("You will become the owner of this deployment, in place of bob");
  });

  it("does not say so to the owner", async () => {
    await edit(fakeApi([dep("mine")]), "mine");
    expect(text()).not.toContain("You will become the owner");
  });

  it("cannot edit an archived deployment, or one the caller does not own", async () => {
    await render(fakeApi([dep("old", { state: "archived" }), dep("theirs")]), MEMBER);
    await click($(".table-bar input[type=checkbox]"));
    await until(() => host.querySelector("[aria-label='Edit old']"));
    expect($<HTMLButtonElement>("[aria-label='Edit old']").disabled).toBe(true);
    expect($("[aria-label='Edit old']").title).toMatch(/archived/);
    expect($<HTMLButtonElement>("[aria-label='Edit theirs']").disabled).toBe(true);
  });
});
