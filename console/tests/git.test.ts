import { describe, expect, it } from "vitest";
import { DEFAULT_PUSH, hasGitToken, newSessionBody, PUSH_RULES } from "../src/lib/git";

describe("newSessionBody", () => {
  it("sends only the agent and the trimmed message when nothing else is set", () => {
    expect(newSessionBody({ agent: "a", message: "  hi  ", environment: "default", repo: " ", ref: "x", push: "all", title: " ", agentVersion: "" }))
      .toEqual({ agent: "a", message: "hi" });
  });

  it("sends the repository with the default push rule", () => {
    expect(newSessionBody({ agent: "a", message: "m", repo: " https://github.com/o/r " }))
      .toEqual({ agent: "a", message: "m", repository: { url: "https://github.com/o/r", push: "branches" } });
  });

  it("sends the chosen push rule, the ref and the other fields", () => {
    expect(newSessionBody({ agent: "a", message: "m", environment: "py", repo: "https://h/r", ref: " dev ", push: "session", title: " T ", agentVersion: "3" }))
      .toEqual({ agent: "a", message: "m", environment: "py", repository: { url: "https://h/r", ref: "dev", push: "session" }, title: "T", agent_version: 3 });
    expect(newSessionBody({ agent: "a", message: "m", repo: "https://h/r", push: "off" }).repository?.push).toBe("off");
  });
});

describe("PUSH_RULES", () => {
  it("has the four rules of the API, the default first", () => {
    expect(PUSH_RULES.map((r) => r.id)).toEqual(["branches", "session", "all", "off"]);
    expect(PUSH_RULES[0].id).toBe(DEFAULT_PUSH);
  });
});

describe("hasGitToken", () => {
  it("is undefined before the secrets load, then says whether GIT_TOKEN is there", () => {
    expect(hasGitToken(undefined)).toBeUndefined();
    expect(hasGitToken([{ name: "GIT_USERNAME", updated_at: "" }])).toBe(false);
    expect(hasGitToken([{ name: "BOB_API_KEY", updated_at: "" }, { name: "GIT_TOKEN", updated_at: "" }])).toBe(true);
  });
});
