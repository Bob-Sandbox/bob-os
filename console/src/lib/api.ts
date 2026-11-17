import { memoryUrlPath } from "./memory";

/**
 * The client for the Bob OS /v1 API (docs/CONTRACTS.md section 3), the same API as the CLI.
 * Every call carries the bearer token. Errors become `ApiError` with the API's code and message.
 */

export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
    public code: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export type Query = Record<string, string | number | boolean | undefined | null>;
export type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;

export function errorFromResponse(status: number, data: unknown, text: string): ApiError {
  const e = (data as { error?: { code?: string; message?: string } } | undefined)?.error;
  const detail = (data as { detail?: unknown } | undefined)?.detail;
  let message = e?.message;
  if (!message && detail !== undefined) message = typeof detail === "string" ? detail : JSON.stringify(detail);
  if (!message) message = text.trim().slice(0, 500) || `HTTP ${status}`;
  return new ApiError(message, status, e?.code ?? `http_${status}`);
}

export const enc = encodeURIComponent;

export class Api {
  /** Called when the server answers 401: the token is missing or wrong. */
  onUnauthorized?: () => void;
  /** The project to act in, sent as `X-Bobos-Project`. Only for the installation key and admin keys. */
  project?: string;

  constructor(
    public token: string | undefined,
    public base = "",
    private fetcher: FetchLike = (input, init) => fetch(input, init),
  ) {}

  url(path: string, query?: Query): string {
    const params = new URLSearchParams();
    for (const [k, v] of Object.entries(query ?? {})) {
      if (v !== undefined && v !== null && v !== "") params.set(k, String(v));
    }
    const qs = params.toString();
    return this.base + path + (qs ? `?${qs}` : "");
  }

  headers(extra: Record<string, string> = {}): Record<string, string> {
    const h: Record<string, string> = { ...extra };
    if (this.token) h.Authorization = `Bearer ${this.token}`;
    if (this.project) h["X-Bobos-Project"] = this.project;
    return h;
  }

  /** A raw authorized fetch, for the event stream. */
  async raw(path: string, query?: Query, init: RequestInit = {}): Promise<Response> {
    let res: Response;
    try {
      res = await this.fetcher(this.url(path, query), {
        ...init,
        headers: { ...this.headers(), ...(init.headers as Record<string, string> | undefined) },
      });
    } catch (err) {
      if ((err as { name?: string }).name === "AbortError") throw err;
      throw new ApiError(`Cannot reach Bob OS (${(err as Error).message}). Is the stack running? Check with \`bobos status\`.`, 0, "unreachable");
    }
    if (res.status === 401) this.onUnauthorized?.();
    return res;
  }

  async request<T = unknown>(method: string, path: string, opts: { query?: Query; body?: unknown; signal?: AbortSignal } = {}): Promise<T> {
    const res = await this.raw(path, opts.query, {
      method,
      headers: opts.body !== undefined ? { "Content-Type": "application/json" } : {},
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
      signal: opts.signal,
    });
    if (res.status === 204) return undefined as T;
    const text = await res.text();
    let data: unknown;
    if (text) {
      try {
        data = JSON.parse(text);
      } catch {
        data = undefined;
      }
    }
    if (!res.ok) throw errorFromResponse(res.status, data, text);
    return data as T;
  }

  get<T = unknown>(path: string, query?: Query, signal?: AbortSignal): Promise<T> {
    return this.request<T>("GET", path, { query, signal });
  }
  post<T = unknown>(path: string, body?: unknown, query?: Query): Promise<T> {
    return this.request<T>("POST", path, { body: body ?? {}, query });
  }
  put<T = unknown>(path: string, body?: unknown): Promise<T> {
    return this.request<T>("PUT", path, { body });
  }
  del<T = unknown>(path: string): Promise<T> {
    return this.request<T>("DELETE", path);
  }

  // -- the /v1 calls -------------------------------------------------------

  health = () => this.get<Health>("/v1/health");
  me = () => this.get<Me>("/v1/me");

  projects = () => this.get<{ projects: Project[] }>("/v1/projects").then((r) => r.projects);
  createProject = (name: string, description?: string) => this.post<Project>("/v1/projects", description ? { name, description } : { name });

  keys = () => this.get<{ keys: ApiKey[] }>("/v1/keys").then((r) => r.keys);
  createKey = (name: string) => this.post<ApiKey & { token: string }>("/v1/keys", { name, role: "member" });
  revokeKey = (id: string) => this.del<void>(`/v1/keys/${enc(id)}`);

  agents = () => this.get<{ agents: AgentSummary[] }>("/v1/agents").then((r) => r.agents);
  agent = (id: string, version?: number) => this.get<AgentRecord>(`/v1/agents/${enc(id)}`, { version });
  agentVersions = (id: string) => this.get<{ versions: AgentVersion[] }>(`/v1/agents/${enc(id)}/versions`).then((r) => r.versions);
  applyAgent = (payload: AgentPayload, dryRun: boolean) => this.post<ApplyResult>("/v1/agents/apply", payload, { dry_run: dryRun });
  archiveAgent = (id: string) => this.post<{ id: string; archived: boolean }>(`/v1/agents/${enc(id)}/archive`);

  environments = () => this.get<{ environments: Environment[] }>("/v1/environments").then((r) => r.environments);
  environment = (name: string) => this.get<Environment>(`/v1/environments/${enc(name)}`);
  applyEnvironment = (body: Record<string, unknown>, dryRun: boolean) => this.post<EnvApplyResult>("/v1/environments/apply", body, { dry_run: dryRun });
  archiveEnvironment = (name: string) => this.post<Environment>(`/v1/environments/${enc(name)}/archive`);

  secrets = () => this.get<{ secrets: Secret[] }>("/v1/secrets").then((r) => r.secrets);
  setSecret = (name: string, value: string) => this.put<Secret>(`/v1/secrets/${enc(name)}`, { value });
  deleteSecret = (name: string) => this.del<void>(`/v1/secrets/${enc(name)}`);
  mySecrets = () => this.get<{ secrets: Secret[] }>("/v1/me/secrets").then((r) => r.secrets);
  setMySecret = (name: string, value: string) => this.put<Secret>(`/v1/me/secrets/${enc(name)}`, { value });
  deleteMySecret = (name: string) => this.del<void>(`/v1/me/secrets/${enc(name)}`);
  /** The names a new session of the caller can use: the project's and the caller's own (none on an older server). */
  usableSecrets = () =>
    Promise.all([this.secrets(), this.mySecrets().catch((e) => (e instanceof ApiError && e.status === 404 ? [] : Promise.reject(e)))]).then(([p, m]) => [...p, ...m]);

  sessions = (q: { agent?: string; state?: string; limit?: number; mine?: boolean } = {}) =>
    this.get<{ sessions: Session[] }>("/v1/sessions", q).then((r) => r.sessions);
  session = (id: string) => this.get<Session>(`/v1/sessions/${enc(id)}`);
  startSession = (body: NewSession) => this.post<Session>("/v1/sessions", body);
  sendMessage = (id: string, message: string) => this.post<Session>(`/v1/sessions/${enc(id)}/messages`, { message });
  interrupt = (id: string) => this.post<Session>(`/v1/sessions/${enc(id)}/interrupt`);
  decide = (id: string, approvalId: string, decision: "allow" | "deny") =>
    this.post<Session>(`/v1/sessions/${enc(id)}/approvals/${enc(approvalId)}`, { decision });
  events = (id: string, after = 0, limit = 1000) => this.get<{ events: SessionEvent[]; last_seq: number }>(`/v1/sessions/${enc(id)}/events`, { after, limit });
  result = (id: string, patch = true) => this.get<SessionResult>(`/v1/sessions/${enc(id)}/result`, { patch: patch ? undefined : "false" });
  push = (id: string) => this.post<Session>(`/v1/sessions/${enc(id)}/push`);
  archiveSession = (id: string) => this.post<Session>(`/v1/sessions/${enc(id)}/archive`);
  /** A new session from a copy of this one: its workspace and, unless `empty`, Bob's conversation. */
  forkSession = (id: string, body: ForkSession) => this.post<Session>(`/v1/sessions/${enc(id)}/fork`, body);
  /** Continue the session in place: stop its turn, clear a stuck run, optionally change its agent version. */
  restartSession = (id: string, body: RestartSession) => this.post<Session>(`/v1/sessions/${enc(id)}/restart`, body);
  /** Removes the session for good: its events, result and workspace. The server answers 204. */
  deleteSession = (id: string) => this.del<void>(`/v1/sessions/${enc(id)}`);

  usage = (days: number) => this.get<UsageReport>("/v1/usage", { days });

  deployments = () => this.get<{ deployments: Deployment[] }>("/v1/deployments").then((r) => r.deployments);
  deployment = (name: string) => this.get<Deployment>(`/v1/deployments/${enc(name)}`);
  deploymentRuns = (name: string, failed = false) =>
    this.get<{ runs: DeploymentRun[] }>(`/v1/deployments/${enc(name)}/runs`, { failed: failed || undefined }).then((r) => r.runs);
  /** pause, unpause or archive. */
  applyDeployment = (body: NewDeployment, dryRun: boolean) => this.post<DeploymentApplyResult>("/v1/deployments/apply", body, { dry_run: dryRun });
  setDeployment = (name: string, action: "pause" | "unpause" | "archive") => this.post<Deployment>(`/v1/deployments/${enc(name)}/${action}`);
  runDeployment = (name: string) => this.post<DeploymentRun>(`/v1/deployments/${enc(name)}/run`);

  // Memory stores (CONTRACTS section 6). `path` is a memory path that starts with `/`, checked
  // first: see lib/memory `memoryUrlPath`.
  memoryStores = (includeArchived = false) =>
    this.get<{ memory_stores: MemoryStore[] }>("/v1/memory_stores", { include_archived: includeArchived || undefined }).then((r) => r.memory_stores);
  memoryStore = (name: string) => this.get<MemoryStore>(`/v1/memory_stores/${enc(name)}`);
  applyMemoryStore = (body: { name: string; description?: string }, dryRun = false) =>
    this.post<MemoryStoreApplyResult>("/v1/memory_stores/apply", body, { dry_run: dryRun || undefined });
  archiveMemoryStore = (name: string) => this.post<MemoryStore>(`/v1/memory_stores/${enc(name)}/archive`);
  deleteMemoryStore = (name: string) => this.del<void>(`/v1/memory_stores/${enc(name)}`);
  memories = (name: string) => this.get<{ memories: MemoryEntry[] }>(`/v1/memory_stores/${enc(name)}/memories`).then((r) => r.memories);
  memory = (name: string, path: string) => this.get<Memory>(`/v1/memory_stores/${enc(name)}/memories/${memoryUrlPath(path)}`);
  putMemory = (name: string, path: string, content: string, preconditionSha256?: string) =>
    this.put<Memory>(`/v1/memory_stores/${enc(name)}/memories/${memoryUrlPath(path)}`,
      preconditionSha256 ? { content, precondition_sha256: preconditionSha256 } : { content });
  deleteMemory = (name: string, path: string) => this.del<void>(`/v1/memory_stores/${enc(name)}/memories/${memoryUrlPath(path)}`);
  memoryVersions = (name: string, path?: string, limit?: number) =>
    this.get<{ versions: MemoryVersion[] }>(`/v1/memory_stores/${enc(name)}/versions`, { path, limit }).then((r) => r.versions);
  memoryVersion = (name: string, id: string) => this.get<MemoryVersion>(`/v1/memory_stores/${enc(name)}/versions/${enc(id)}`);
  restoreMemoryVersion = (name: string, id: string) => this.post<Memory>(`/v1/memory_stores/${enc(name)}/versions/${enc(id)}/restore`);
  redactMemoryVersion = (name: string, id: string) => this.post<MemoryVersion>(`/v1/memory_stores/${enc(name)}/versions/${enc(id)}/redact`);
}

// -- types (CONTRACTS section 3) ----------------------------------------------

export interface Health {
  status: string;
  version: string;
  sandbox_image: string;
  engine: string;
  database: string;
  runner?: string;
  backend?: string;
  project?: string;
}

export type Role = "admin" | "member";

/** `GET /v1/me` (PROJECTS section 2). */
export interface Me {
  project: string;
  role: Role;
  member: { id: string; name: string };
  /** True only for the installation key. */
  installation: boolean;
  /** `installation` for the installation key and admin keys, `project` for a member key. An older server does not send it. */
  scope?: "installation" | "project";
}

export interface Project {
  name: string;
  description: string;
  archived: boolean;
  created_at: string;
  /** The number of active keys. */
  members: number;
}

/** A key of a project: a member (PROJECTS section 5). */
export interface ApiKey {
  id: string;
  name: string;
  role: Role;
  prefix: string;
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
}

export interface UsageRow {
  sessions: number;
  turns: number;
  cost: number;
}

/** `GET /v1/usage`. Only the part that the console reads. */
export interface UsageReport {
  by_member?: (UsageRow & { member: string })[];
}

export interface AgentSummary {
  id: string;
  name: string;
  description: string;
  version: number | null;
  updated_at: string | null;
  archived: boolean;
}

export interface Hook {
  matcher?: string;
  command: string;
  timeout?: number;
}

/** The compiled agent definition of CONTRACTS section 2. */
export interface Definition {
  name: string;
  description: string;
  instructions: string;
  groups: string[] | null;
  mode: string | null;
  skills: string[];
  subagents: string[];
  mcp_servers: Record<string, Record<string, unknown>>;
  hooks: Record<string, Hook[]>;
  approval: "ask" | "auto";
  max_turns: number | null;
  max_cost: number | null;
  secrets: string[];
  files: Record<string, string>;
}

export interface AgentRecord {
  id: string;
  name: string;
  version: number;
  definition: Definition;
  archived: boolean;
  created_at: string | null;
  updated_at: string | null;
}

export interface AgentVersion {
  version: number;
  created_at: string | null;
}

export interface AgentPayload {
  manifest: Record<string, unknown>;
  instructions: string;
  files: Record<string, string>;
}

export interface ApplyResult {
  id: string;
  version: number;
  action: "create" | "update" | "unchanged";
  changes: string[];
  warnings: string[];
  dry_run?: boolean;
}

export interface Environment {
  name: string;
  description?: string;
  image: string;
  base_image?: string;
  packages?: { apt?: string[]; pip?: string[]; npm?: string[] };
  env?: Record<string, string>;
  secrets?: string[];
  network?: { mode: "open" | "restricted"; allow?: string[] };
  status: "ready" | "building" | "failed";
  build_log?: string;
  warnings?: string[];
  archived?: boolean;
  created_at?: string;
  updated_at?: string;
}

export interface EnvApplyResult {
  name: string;
  action: "create" | "update" | "unchanged";
  changes: string[];
  image: string;
  status: string;
  warnings?: string[];
  dry_run?: boolean;
}

export interface Secret {
  name: string;
  updated_at: string;
}

export type SessionState = "running" | "idle" | "ended";

export interface PendingApproval {
  id: string;
  tool: string;
  input: unknown;
  tool_call_id?: string;
}

export interface Usage {
  total_cost?: number;
  last_turn_cost?: number;
  num_turns?: number;
  duration_ms?: number;
  num_tool_calls?: number;
  cost?: number;
}

export interface Session {
  id: string;
  title: string | null;
  agent: string;
  agent_version: number;
  environment: string;
  /** `push`: what Bob may push through the git proxy (branches, session, all or off). */
  repository: { url: string; ref?: string | null; push?: string } | null;
  state: SessionState;
  reason: string | null;
  pending_approvals: PendingApproval[];
  turns: number;
  usage: Usage;
  created_at: string;
  updated_at: string;
  last_seq: number;
  /** Absent on a server before projects. */
  project?: string;
  created_by?: { id: string; name: string };
  /** The attached memory stores (absent on a server before memory stores). */
  memory_stores?: MemoryAttachment[];
  /** The session this one was forked from, and that session's last event at the fork. */
  forked_from?: { session: string; seq: number } | null;
}

export interface ForkSession {
  agent_version?: number | "latest";
  environment?: string;
  title?: string;
  message?: string;
  empty?: boolean;
}

export interface RestartSession {
  agent_version?: number | "latest";
  message?: string;
}

export interface NewSession {
  agent: string;
  agent_version?: number;
  environment?: string;
  repository?: { url: string; ref?: string; push?: string };
  message: string;
  title?: string;
  memory_stores?: MemoryAttachmentInput[];
}

export interface SessionEvent {
  seq?: number;
  session_id: string;
  type: string;
  created_at: string;
  data: Record<string, unknown>;
}

export interface ChangedFile {
  path: string;
  status: string;
}

export interface Workspace {
  branch?: string;
  base_commit?: string;
  head_commit?: string;
  changed_files?: ChangedFile[];
  patch?: string;
  patch_truncated?: boolean;
  patch_base64?: string;
  pushed?: boolean;
  warnings?: string[];
}

export interface SessionResult {
  session: Session;
  answer: string | null;
  usage: Usage;
  workspace: Workspace;
}

export interface Deployment {
  name: string;
  project: string;
  description: string;
  agent: string;
  agent_version: number;
  environment: string;
  repository: { url: string; ref?: string; push?: string } | null;
  message: string;
  /** Keys and values that each run adds to its first message as JSON. */
  context?: Record<string, unknown> | null;
  /** The memory stores each run attaches (absent on a server before memory stores). */
  memory_stores?: MemoryAttachment[];
  /** `cron` is null for a deployment without a schedule: only a run call starts it. */
  schedule: { cron: string | null; timezone: string };
  state: "active" | "paused" | "archived";
  paused_reason: { type: "manual" | "error"; error?: { code: string; message: string }; run_id?: string } | null;
  owner: { id: string; name: string };
  next_run_at: string | null;
  upcoming_runs_at?: string[];
  created_at: string;
  updated_at: string;
}

/** The body of `POST /v1/deployments/apply`: a deployment file as JSON. */
export interface NewDeployment {
  name: string;
  description?: string;
  agent: string;
  agent_version?: number;
  environment?: string;
  repository?: { url: string; ref?: string; push?: string };
  /** null, or a null cron: no schedule. */
  schedule: { cron: string | null; timezone?: string } | null;
  message: string;
  context?: Record<string, unknown>;
  memory_stores?: MemoryAttachmentInput[];
}

export interface DeploymentApplyResult {
  name: string;
  action: "create" | "update" | "unchanged";
  changes: string[];
  /** The agent version the deployment pins (null in a dry run before the agent exists). */
  agent_version: number | null;
  warnings: string[];
  dry_run?: boolean;
  /** Dry run only: the next fire times. */
  upcoming_runs_at?: string[];
}

export interface DeploymentRun {
  id: string;
  deployment: string;
  trigger: "schedule" | "manual";
  scheduled_at: string | null;
  agent_version: number;
  session_id: string | null;
  error: { code: string; message: string } | null;
  created_at: string;
}

// -- memory stores (CONTRACTS section 6) --------------------------------------------

export interface MemoryStore {
  /** Null in a dry run that would create the store. */
  id: string | null;
  name: string;
  description: string;
  /** The number of memories. */
  memories: number;
  bytes: number;
  /** The name of the member who created it. */
  created_by: string;
  created_at: string | null;
  updated_at: string | null;
  archived_at: string | null;
}

export interface MemoryStoreApplyResult {
  store: MemoryStore;
  action: "create" | "update" | "unchanged";
  dry_run?: boolean;
}

/** A memory in a list: no content. `version` is the id of its current version. */
export interface MemoryEntry {
  path: string;
  size?: number;
  sha256?: string;
  version?: string;
  updated_at?: string;
  /** "prefix" for a folder in a list with depth 1. */
  type?: "prefix";
}

export interface Memory {
  path: string;
  content: string;
  size: number;
  sha256: string;
  /** The id of the current version (`memver_...`). */
  version: string;
  updated_at: string;
}

export interface MemoryVersion {
  id: string;
  memory_id: string;
  path: string;
  operation: "create" | "update" | "delete";
  sha256: string | null;
  size: number;
  session_id: string | null;
  member: string | null;
  created_at: string;
  redacted_at: string | null;
  /** Only from `GET .../versions/{id}`: null when redacted or deleted. */
  content?: string | null;
}

export type MemoryAccess = "read_write" | "read_only";

/** A store attached to a session or a deployment, as the server shows it. */
export interface MemoryAttachment {
  store: string;
  access: MemoryAccess;
  instructions?: string | null;
}

/** A store to attach, as `POST /v1/sessions` and the deployment apply take it. */
export interface MemoryAttachmentInput {
  store: string;
  access?: MemoryAccess;
  instructions?: string;
}
