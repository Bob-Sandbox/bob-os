import { describe, expect, it } from "vitest";
import { Api } from "../src/lib/api";
import {
  anyProject, canManageKeys, canManageProjects, canSeePlatform, deleteBlock, deploymentBlock, hasMembers, LEGACY_CALLER, loadCaller,
  messageBlock, projectSecretBlock, pushBlock, startedBy, steerBlock, type Caller,
} from "../src/lib/access";

type Call = { url: string; headers: Record<string, string> };

/** A fake server: `answer` gets the project header and returns [status, body]. */
function server(answer: (project: string | undefined) => [number, unknown], calls: Call[] = []) {
  return async (url: string, init?: RequestInit) => {
    const headers = (init?.headers ?? {}) as Record<string, string>;
    calls.push({ url, headers });
    const [status, body] = answer(headers["X-Bobos-Project"]);
    return new Response(JSON.stringify(body), { status });
  };
}

const err = (code: string, message = code) => ({ error: { code, message } });
const dana: Caller = { project: "payments", role: "member", member: { id: "key_dana", name: "dana" }, installation: false, legacy: false };
/** An admin key (0.6): role admin in every project. */
const lee: Caller = { ...dana, role: "admin", member: { id: "adm_lee", name: "lee" }, scope: "installation" };
/** A project admin of a server before 0.6: no scope, bound to its project. */
const oldAdmin: Caller = { ...dana, role: "admin", member: { id: "key_old", name: "old" } };
const install: Caller = { ...dana, role: "admin", member: { id: "installation", name: "installation" }, installation: true };
const byLee = { created_by: { id: "adm_lee", name: "lee" } };
const byDana = { created_by: { id: "key_dana", name: "dana" } };

describe("loadCaller", () => {
  it("reads /v1/me and keeps the project header of the installation key", async () => {
    const calls: Call[] = [];
    const api = new Api("t", "", server((p) => [200, { project: p ?? "default", role: "admin", member: { id: "installation", name: "installation" }, installation: true }], calls));
    api.project = "payments";
    const c = await loadCaller(api);
    expect(c).toMatchObject({ project: "payments", installation: true, legacy: false });
    expect(calls[0].url).toBe("/v1/me");
    expect(calls[0].headers["X-Bobos-Project"]).toBe("payments");
    expect(api.project).toBe("payments");
  });

  it("asks again without the header when the stored project is gone", async () => {
    const calls: Call[] = [];
    const api = new Api("t", "", server((p) => (p ? [404, err("project_not_found")] : [200, { ...install, project: "default", legacy: undefined }]), calls));
    api.project = "gone";
    const c = await loadCaller(api);
    expect(c.project).toBe("default");
    expect(api.project).toBeUndefined();
    expect(calls.map((c) => c.headers["X-Bobos-Project"])).toEqual(["gone", undefined]);
  });

  it("keeps the project header of an admin key", async () => {
    const api = new Api("t", "", server((p) => [200, { ...lee, project: p ?? "default", legacy: undefined }]));
    api.project = "payments";
    const c = await loadCaller(api);
    expect(c).toMatchObject({ project: "payments", role: "admin", installation: false, scope: "installation" });
    expect(api.project).toBe("payments");
  });

  it("drops the header for a project key", async () => {
    const api = new Api("t", "", server((p) => (p && p !== "payments" ? [403, err("wrong_project")] : [200, { ...dana, legacy: undefined }])));
    api.project = "other";
    const c = await loadCaller(api);
    expect(c).toMatchObject({ project: "payments", role: "member", installation: false, legacy: false });
    expect(api.project).toBeUndefined();
  });

  it("treats a server without /v1/me as the installation key in default", async () => {
    const api = new Api("t", "", server(() => [404, { detail: "Not Found" }]));
    api.project = "payments";
    expect(await loadCaller(api)).toEqual(LEGACY_CALLER);
    expect(api.project).toBeUndefined();
  });

  it("passes other errors on, and a 401 still signs out", async () => {
    let signedOut = 0;
    const api = new Api("t", "", server(() => [401, err("unauthorized")]));
    api.onUnauthorized = () => signedOut++;
    await expect(loadCaller(api)).rejects.toMatchObject({ status: 401 });
    expect(signedOut).toBe(1);
  });
});

describe("what a caller may do", () => {
  it("lets only the starter send messages and push", () => {
    expect(messageBlock(dana, byDana)).toBeUndefined();
    expect(messageBlock(lee, byDana)).toBe("Only dana can send messages to this session.");
    expect(messageBlock(install, byDana)).toBe("Only dana can send messages to this session.");
    expect(pushBlock(lee, byDana)).toBe("Only dana can push this session.");
    expect(pushBlock(dana, byDana)).toBeUndefined();
  });

  it("lets the starter or an admin interrupt, answer approvals and archive", () => {
    expect(steerBlock(dana, byDana)).toBeUndefined();
    expect(steerBlock(lee, byDana)).toBeUndefined();
    expect(steerBlock(install, byDana)).toBeUndefined();
    expect(steerBlock(dana, byLee)).toBe("Only lee or an admin can do this.");
  });

  it("lets the owner or an admin pause, unpause, run and archive a deployment", () => {
    const ownedByDana = { owner: byDana.created_by };
    expect(deploymentBlock(dana, ownedByDana)).toBeUndefined();
    expect(deploymentBlock(lee, ownedByDana)).toBeUndefined();
    expect(deploymentBlock(install, ownedByDana)).toBeUndefined();
    expect(deploymentBlock(dana, { owner: byLee.created_by })).toBe("Only lee, who owns this deployment, or an admin can do this.");
  });

  it("lets the starter or an admin delete a session, the same rule as archive", () => {
    expect(deleteBlock(dana, byDana)).toBeUndefined();
    expect(deleteBlock(lee, byDana)).toBeUndefined();
    expect(deleteBlock(install, byDana)).toBeUndefined();
    expect(deleteBlock(dana, byLee)).toBe("Only lee or an admin can do this.");
    expect(deleteBlock(dana, {})).toBeUndefined();
  });

  it("counts a session without created_by (an older server) as the caller's", () => {
    expect(startedBy(dana, {})).toBe(true);
    expect(messageBlock(dana, {})).toBeUndefined();
    expect(steerBlock(dana, {})).toBeUndefined();
  });

  it("keeps project secrets for admins", () => {
    expect(projectSecretBlock(dana)).toBe("An admin sets project secrets.");
    expect(projectSecretBlock(lee)).toBeUndefined();
    expect(projectSecretBlock(install)).toBeUndefined();
  });

  it("shows Members to admins, projects and Platform to admin keys and the installation key, and nothing new on an older server", () => {
    expect([canManageKeys(dana), canManageKeys(lee), canManageKeys(install)]).toEqual([false, true, true]);
    expect([anyProject(dana), anyProject(lee), anyProject(oldAdmin), anyProject(install)]).toEqual([false, true, false, true]);
    expect([canManageProjects(dana), canManageProjects(lee), canManageProjects(oldAdmin), canManageProjects(install)]).toEqual([false, true, false, true]);
    expect([canSeePlatform(dana), canSeePlatform(lee), canSeePlatform(oldAdmin), canSeePlatform(install)]).toEqual([false, true, false, true]);
    expect(hasMembers(LEGACY_CALLER)).toBe(false);
    expect(canManageKeys(LEGACY_CALLER)).toBe(false);
    expect(canManageProjects(LEGACY_CALLER)).toBe(false);
    expect(canSeePlatform(LEGACY_CALLER)).toBe(true);
  });
});
