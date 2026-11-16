/** Git settings of a new session: the push rule and the git credential. */

import type { MemoryAttachment, NewSession, Secret } from "./api";
import { attachmentsBody } from "./memory";

export type PushRule = "branches" | "session" | "all" | "off";

/** The push rules of `repository.push`, in the order the form shows them. The first is the default. */
export const PUSH_RULES: { id: PushRule; label: string; sentence: string }[] = [
  { id: "branches", label: "Branches", sentence: "Any branch except the start branch." },
  { id: "session", label: "Session branch", sentence: "Only the session branch." },
  { id: "all", label: "All", sentence: "Anything the token allows." },
  { id: "off", label: "Off", sentence: "Read-only: no push, no pull requests." },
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
  /** The memory stores to attach. */
  memoryStores?: MemoryAttachment[];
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
  const memory = attachmentsBody(f.memoryStores ?? []);
  if (memory) body.memory_stores = memory;
  return body;
}

/** Whether `GIT_TOKEN` is in the vault, or undefined before the secrets load. */
export function hasGitToken(secrets: Secret[] | undefined): boolean | undefined {
  return secrets ? secrets.some((s) => s.name === "GIT_TOKEN") : undefined;
}
