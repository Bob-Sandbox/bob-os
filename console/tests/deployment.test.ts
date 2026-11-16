import { describe, expect, it } from "vitest";
import { deploymentBody, emptyForm, isDirty, nameError, previewBody, PREVIEW_NAME, timeZones, utcOffset } from "../src/lib/deployment";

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
