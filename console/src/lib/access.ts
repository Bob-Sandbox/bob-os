/**
 * Who the console acts as, and what that caller may do (docs/PROJECTS.md sections 2 and 3).
 * The pages ask this module; the server still decides and answers 403 when it refuses.
 * A function that returns a string returns the reason why the action is not allowed, or
 * undefined when it is allowed.
 */

import { ApiError, type Api, type Deployment, type Me, type Session } from "./api";

/** The caller. `legacy`: a server without `GET /v1/me` (before projects). */
export interface Caller extends Me {
  legacy: boolean;
}

/** A server before projects: the installation key, as an admin of `default`. */
export const LEGACY_CALLER: Caller = {
  project: "default",
  role: "admin",
  member: { id: "installation", name: "installation" },
  installation: true,
  legacy: true,
};

/**
 * Load the caller with `GET /v1/me`. When the project that `api.project` names is gone, or
 * the token is a project key of another project, ask again without it. A project key never
 * sends the header, so `api.project` is cleared for it.
 */
export async function loadCaller(api: Api): Promise<Caller> {
  let me: Me;
  try {
    me = await api.me();
  } catch (e) {
    if (!(e instanceof ApiError)) throw e;
    if (api.project && (e.code === "project_not_found" || e.code === "wrong_project")) {
      api.project = undefined;
      return loadCaller(api);
    }
    if (e.status === 404) {
      api.project = undefined;
      return LEGACY_CALLER;
    }
    throw e;
  }
  const caller = { ...me, legacy: false };
  if (!anyProject(caller)) api.project = undefined;
  return caller;
}

export const isAdmin = (c: Caller) => c.role === "admin";

/**
 * The token works in every project: the installation key or an admin key. A server before
 * 0.6 sends no `scope`; there only the installation key does.
 */
export const anyProject = (c: Caller) => (c.scope ? c.scope === "installation" : c.installation);

/** Members, member secrets and "Started by" exist (not on an older server). */
export const hasMembers = (c: Caller) => !c.legacy;

/** The Members page: the keys of the project. */
export const canManageKeys = (c: Caller) => hasMembers(c) && isAdmin(c);

/** The project list and New project. */
export const canManageProjects = (c: Caller) => hasMembers(c) && anyProject(c);

/** The Platform page (the AgentOS routes are served only to admins). */
export const canSeePlatform = (c: Caller) => anyProject(c);

/** The caller started the session. A session without `created_by` (an older server) counts as theirs. */
export const startedBy = (c: Caller, s: Pick<Session, "created_by">) => !s.created_by || s.created_by.id === c.member.id;

/** Send a message: only the member who started the session. */
export function messageBlock(c: Caller, s: Pick<Session, "created_by">): string | undefined {
  return startedBy(c, s) ? undefined : `Only ${s.created_by!.name} can send messages to this session.`;
}

/** Push the branch: only the member who started the session. */
export function pushBlock(c: Caller, s: Pick<Session, "created_by">): string | undefined {
  return startedBy(c, s) ? undefined : `Only ${s.created_by!.name} can push this session.`;
}

/** Interrupt, answer an approval, archive: the member who started the session, or an admin. */
export function steerBlock(c: Caller, s: Pick<Session, "created_by">): string | undefined {
  return isAdmin(c) || startedBy(c, s) ? undefined : `Only ${s.created_by!.name} or an admin can do this.`;
}

/** Delete a session: the same rule as archive (the member who started it, or an admin). */
export const deleteBlock = steerBlock;

/** Set and delete project secrets. */
export function projectSecretBlock(c: Caller): string | undefined {
  return isAdmin(c) ? undefined : "An admin sets project secrets.";
}

/** Pause, unpause, run and archive a deployment: its owner, or an admin. */
export function deploymentBlock(c: Caller, d: Pick<Deployment, "owner">): string | undefined {
  return isAdmin(c) || d.owner.id === c.member.id ? undefined : `Only ${d.owner.name}, who owns this deployment, or an admin can do this.`;
}
