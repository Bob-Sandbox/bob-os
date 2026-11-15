/** Git settings of a new session: the push rule and the git credential. */

import type { NewSession, Secret } from "./api";

export type PushRule = "branches" | "session" | "all" | "off";

/** The push rules of `repository.push`, in the order the form shows them. The first is the default. */
export const PUSH_RULES: { id: PushRule; label: string; sentence: string }[] = [
  { id: "branches", label: "Branches (default)", sentence: "Bob can push any branch except the one it started from. It cannot push tags or delete branches." },
  { id: "session", label: "Session branch only", sentence: "Bob can push only its session branch, bobos/<session id>." },
  { id: "all", label: "All", sentence: "Bob can push whatever the git token allows." },
  { id: "off", label: "Off (read-only)", sentence: "Bob cannot push and cannot open pull requests." },
];

export const DEFAULT_PUSH: PushRule = "branches";

export interface NewSessionForm {
  agent: string;
  message: string;
  environment?: string;
  repo?: string;
  ref?: string;
  push?: PushRule;
  title?: string;
  agentVersion?: string;
}

/** The body of `POST /v1/sessions` for the new-session form. Empty fields are left out. */
export function newSessionBody(f: NewSessionForm): NewSession {
  const body: NewSession = { agent: f.agent, message: f.message.trim() };
  if (f.environment && f.environment !== "default") body.environment = f.environment;
  const url = f.repo?.trim();
  if (url) {
    const ref = f.ref?.trim();
    body.repository = { url, ...(ref ? { ref } : {}), push: f.push ?? DEFAULT_PUSH };
  }
  if (f.title?.trim()) body.title = f.title.trim();
  if (f.agentVersion) body.agent_version = Number(f.agentVersion);
  return body;
}

/** Whether `GIT_TOKEN` is in the vault, or undefined before the secrets load. */
export function hasGitToken(secrets: Secret[] | undefined): boolean | undefined {
  return secrets ? secrets.some((s) => s.name === "GIT_TOKEN") : undefined;
}
