import { describe, expect, it } from "vitest";
import { contextError, deploymentBody, emptyForm, formatContext, formOf, isDirty, nameError, previewBody, PREVIEW_NAME, timeZones, utcOffset } from "../src/lib/deployment";
import type { Deployment } from "../src/lib/api";

const form = (over = {}) => ({ ...emptyForm("America/Chicago"), name: "nightly", cron: " 0 2 * * * ", agent: "hello", message: " Triage. ", ...over });

describe("deploymentBody", () => {
  it("sends the required fields and leaves out empty optional ones", () => {
    expect(deploymentBody(form())).toEqual({
      name: "nightly", agent: "hello", message: "Triage.", schedule: { cron: "0 2 * * *", timezone: "America/Chicago" },
    });
  });

  it("sends the description, environment, version and repository when they are set", () => {
    expect(deploymentBody(form({ description: " Nightly. ", environment: "py", agentVersion: "1", repo: "https://github.com/a/b", ref: "dev", push: "off" }))).toEqual({
      name: "nightly", agent: "hello", message: "Triage.", schedule: { cron: "0 2 * * *", timezone: "America/Chicago" },
      description: "Nightly.", environment: "py", agent_version: 1, repository: { url: "https://github.com/a/b", ref: "dev", push: "off" },
    });
    // No ref, and a ref without a repository, are left out.
    expect(deploymentBody(form({ repo: "https://github.com/a/b" })).repository).toEqual({ url: "https://github.com/a/b", push: "branches" });
    expect(deploymentBody(form({ ref: "dev" })).repository).toBeUndefined();
  });

  it("sends an empty cron as a deployment without a schedule, with its time zone unless it is UTC", () => {
    expect(deploymentBody(form({ cron: "  ", timezone: "UTC" })).schedule).toBeNull();
    expect(previewBody(form({ cron: "", timezone: "UTC" })).body.schedule).toBeNull();
    expect(deploymentBody(form({ cron: "  " })).schedule).toEqual({ cron: null, timezone: "America/Chicago" });
    expect(previewBody(form({ cron: "" })).body.schedule).toEqual({ cron: null, timezone: "America/Chicago" });
  });
});

describe("previewBody", () => {
  it("uses stand-ins for a blank or bad name and a blank message", () => {
    expect(previewBody(form())).toMatchObject({ named: true, body: { name: "nightly", message: "Triage." } });
    expect(previewBody(form({ name: "", message: "" }))).toMatchObject({ named: false, body: { name: PREVIEW_NAME, message: "Preview." } });
    expect(previewBody(form({ name: "Bad Name" })).named).toBe(false);
  });
});

describe("nameError", () => {
  it("follows the server's rule", () => {
    for (const ok of ["", "a", "nightly-triage", "a1", "x".repeat(63)]) expect(nameError(ok), ok).toBeUndefined();
    for (const bad of ["Nightly", "-a", "a-", "a_b", "a b", "x".repeat(64)]) expect(nameError(bad), bad).toMatch(/lowercase/);
  });
});

describe("time zones", () => {
  it("shows the UTC offset of a zone", () => {
    expect(utcOffset("America/Chicago", new Date("2026-01-15T12:00:00Z"))).toBe("UTC−6");
    expect(utcOffset("America/Chicago", new Date("2026-07-15T12:00:00Z"))).toBe("UTC−5");
    expect(utcOffset("Asia/Kolkata", new Date("2026-01-15T12:00:00Z"))).toBe("UTC+5:30");
    expect(utcOffset("UTC")).toBe("UTC");
  });

  it("lists the zones with UTC and the current zone, sorted", () => {
    const zones = timeZones("Etc/Alias-Not-In-List");
    expect(zones).toContain("UTC");
    expect(zones).toContain("America/Chicago");
    expect(zones).toContain("Etc/Alias-Not-In-List");
    expect([...zones].sort()).toEqual(zones);
  });
});

describe("isDirty", () => {
  it("counts typed text, not the defaults", () => {
    expect(isDirty(emptyForm("UTC"))).toBe(false);
    expect(isDirty({ ...emptyForm("UTC"), message: "x" })).toBe(true);
  });
});

describe("context", () => {
  it("accepts a blank text or a JSON object, and says why anything else is refused", () => {
    expect(contextError("")).toBeUndefined();
    expect(contextError(' {"team": "web"} ')).toBeUndefined();
    expect(contextError("[1, 2]")).toMatch(/must be a JSON object/);
    expect(contextError('"web"')).toMatch(/must be a JSON object/);
    expect(contextError("null")).toMatch(/must be a JSON object/);
    expect(contextError("{team: web}")).toMatch(/^Not valid JSON/);
  });

  it("formats a valid object and leaves other text alone", () => {
    expect(formatContext('{"a":1,"b":[true]}')).toBe('{\n  "a": 1,\n  "b": [\n    true\n  ]\n}');
    expect(formatContext("{oops")).toBe("{oops");
  });

  it("sends a non-empty object only", () => {
    expect(deploymentBody(form({ context: '{"team": "web"}' })).context).toEqual({ team: "web" });
    expect(deploymentBody(form({ context: "{}" })).context).toBeUndefined();
    expect(deploymentBody(form({ context: "[1]" })).context).toBeUndefined();
  });
});

describe("formOf", () => {
  it("fills the form from a deployment, with its pinned version and its context", () => {
    const d = {
      name: "n", description: "D", agent: "hello", agent_version: 1, environment: "py", message: "M",
      repository: { url: "https://github.com/a/b", ref: "dev", push: "off" }, context: { team: "web" },
      schedule: { cron: "0 9 * * 1", timezone: "Europe/Berlin" },
    } as unknown as Deployment;
    expect(formOf(d)).toEqual({
      name: "n", cron: "0 9 * * 1", agent: "hello", environment: "py", message: "M", description: "D", timezone: "Europe/Berlin",
      agentVersion: "1", repo: "https://github.com/a/b", ref: "dev", push: "off", context: '{\n  "team": "web"\n}', memoryStores: [],
    });
  });

  it("reads a null cron as an empty one, and saves it as null again", () => {
    const d = {
      name: "n", description: "", agent: "hello", agent_version: 1, environment: "default", message: "M", repository: null, context: null,
      schedule: { cron: null, timezone: "UTC" },
    } as unknown as Deployment;
    const f = formOf(d);
    expect(f.cron).toBe("");
    expect(deploymentBody(f).schedule).toBeNull();
  });

  it("keeps the time zone of a deployment without a schedule, so that an edit changes nothing in it", () => {
    const d = {
      name: "n", description: "", agent: "hello", agent_version: 1, environment: "default", message: "M", repository: null, context: null,
      schedule: { cron: null, timezone: "America/Chicago" },
    } as unknown as Deployment;
    const f = { ...formOf(d), message: "A new plan." };
    expect(f.timezone).toBe("America/Chicago");
    // The server stores what get showed: `changes` does not list the schedule.
    expect(deploymentBody(f).schedule).toEqual(d.schedule);
  });

  it("keeps the memory stores with their instructions, and sends them back unchanged", () => {
    const d = {
      name: "n", description: "", agent: "hello", agent_version: 1, environment: "default", message: "M", repository: null, context: null,
      schedule: { cron: "0 9 * * 1", timezone: "UTC" },
      memory_stores: [{ store: "notes", access: "read_write", instructions: "Write lessons here." }, { store: "docs", access: "read_only", instructions: null }],
    } as unknown as Deployment;
    const f = formOf(d);
    expect(f.memoryStores).toEqual([{ store: "notes", access: "read_write", instructions: "Write lessons here." }, { store: "docs", access: "read_only", instructions: null }]);
    expect(deploymentBody(f).memory_stores).toEqual([{ store: "notes", instructions: "Write lessons here." }, { store: "docs", access: "read_only" }]);
    expect(deploymentBody({ ...f, memoryStores: [] }).memory_stores).toBeUndefined();
    expect(isDirty({ ...emptyForm("UTC"), memoryStores: [{ store: "notes", access: "read_write" }] })).toBe(true);
  });
});
