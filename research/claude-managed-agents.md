# Claude Managed Agents: product and architecture research

Research date: 2026-11-13. Purpose: input to the design of "Bob OS" (a self-hostable agent management platform for IBM Bob that emulates Claude Managed Agents, "CMA" below).

## How to read this report

- Every fact comes from the official docs or the Anthropic engineering blog, with the source URL inline. Docs base: `https://platform.claude.com/docs/en/`. I shorten Managed Agents doc URLs as `MA:/<page>`, which means `https://platform.claude.com/docs/en/managed-agents/<page>`. CLI pages are `CLI:/<page>` = `https://platform.claude.com/docs/en/cli-sdks-libraries/cli/<page>`. API reference pages are `API:/<path>` = `https://platform.claude.com/docs/en/api/beta/<path>`.
- **(inference)** marks my own conclusions. **(unverified)** marks something I could not confirm.
- Method: I enumerated pages from `https://platform.claude.com/llms.txt` and downloaded the Markdown version of all 59 Managed Agents and `ant` CLI pages (append `.md` to a docs URL). I read the core pages myself. Two helper agents read the feature pages and the self-hosted pages in full and wrote notes, which I used. I also read the API reference for agents, sessions, environments and the Environments Work API, the pricing page, and the engineering post.
- Pages that failed to load: none. Pages only skimmed: the full API reference schemas for vaults, files, memory stores, skills and deployments (I used the guide pages for those).
- Big news since early 2026 that matters for Bob OS: Anthropic now ships **self-hosted sandboxes** (you run the tool-execution workers) and **self-hosted Claude Managed Agents** (you run the whole service: `cma-server` + PostgreSQL + workers, Docker Compose or Helm). The self-hosted product is, in effect, a reference design for "CMA but self-hostable". See section 11.

---

## 1. Concept model

### 1.1 The four core concepts

The docs name four core concepts (MA:/overview):

| Concept | What it is (docs wording, condensed) |
|---|---|
| **Agent** | "The model, system prompt, tools, MCP servers, and skills". A reusable, **versioned** configuration (MA:/agent-setup). |
| **Environment** | "Configuration for where sessions run: an Anthropic-managed cloud sandbox, or a self-hosted sandbox on your own infrastructure" (MA:/overview). Not versioned (MA:/environments). |
| **Session** | "A running agent instance within an environment, performing a specific task and generating outputs" (MA:/overview). Stateful; keeps history until deleted. |
| **Events** | "Messages exchanged between your application and the agent (user turns, tool results, status updates)" (MA:/overview). |

"How it works" flow (MA:/overview): create an agent, create an environment, start a session, send events and stream responses over SSE, then steer or interrupt.

### 1.2 All first-class resources

| Resource | ID prefix | Scope | Versioned? | Lifecycle / status | Source |
|---|---|---|---|---|---|
| Agent | `agent_` | workspace | Yes: `version` starts at 1, +1 on each changing update; no-op updates make no version | active, then archived (read-only, irreversible; running sessions continue, new sessions refused) | MA:/agent-setup |
| Environment | `env_` | workspace (`scope`: `organization` or `account`) | No | active, archived (read-only, no new sessions), deleted | MA:/environments, API:/environments |
| Session | `sesn_` | workspace | No, but it snapshots the agent version it runs | `idle`, `running`, `rescheduling`, `terminated`; can be archived or deleted | MA:/session-operations |
| Session thread | `sthr_` | session | n/a | running / idle / rescheduled / terminated | MA:/session-threads |
| Event | `sevt_` | session | Immutable, append-only log (inference from blog: "the append-only log") | has `processed_at` | MA:/events-and-streaming, https://www.anthropic.com/engineering/managed-agents |
| Session resource | (resource `id`) | session | n/a | `file`, `github_repository`, `memory_store` | MA:/files, MA:/github, MA:/memory |
| Vault | `vlt_` | workspace | No | active, archived (secrets purged, record kept), deleted | MA:/vaults |
| Vault credential | `vcrd_` | vault | No; key fields immutable | active, archived, deleted | MA:/vaults |
| File (Files API) | `file_` | workspace; session outputs scoped to session | No | deleted explicitly; session-produced files deleted with session | MA:/files |
| Skill | `skill_` | workspace | Yes (custom skills get new versions; `version: latest` or pinned) | | MA:/skills |
| Memory store | `memstore_` | workspace | Each memory change creates an immutable memory version `memver_` (kept 30 days) | active, archived (one-way), deleted | MA:/memory |
| Deployment (scheduled) | `depl_` | workspace | Pins one agent version | `active`, paused (`paused_reason`), archived | MA:/scheduled-deployments |
| Deployment run | `drun_` | deployment | n/a | success has `session_id`; failure has `error` | MA:/scheduled-deployments |
| Workflow run | `wrun_` (phases `wrph_`) | session | n/a | running, idle, ended | MA:/workflow-runs |
| Outcome | `outc_` | session | n/a | evaluation results `satisfied`, `needs_revision`, `max_iterations_reached`, `failed`, `interrupted` | MA:/define-outcomes |
| Dream (research preview) | `drm_` | workspace | n/a | `pending`, `running`, `completed`, `failed`, `canceled` | MA:/dreams |
| Work item (self-hosted) | `work_` | environment | n/a | `queued`, `starting`, `active`, `stopping`, `stopped` | API:/environments/work |
| Environment key (self-hosted) | `etok_` | environment | n/a | expires after 365 days | MA:/self-hosted/call-the-api |

### 1.3 How they relate

- A **session binds** one agent (by ID, by pinned version, or with per-session overrides), one environment, optional `vault_ids`, optional `resources`, optional `budget`, `title`, `metadata`, and optional `initial_events` (MA:/sessions; API:/sessions create body: `agent`, `environment_id`, `budget`, `initial_events`, `metadata`, `resources`, `title`, `vault_ids`).
- **Separation of concerns is deliberate:** the agent holds no secrets. It declares MCP servers by name and URL only. The session supplies credentials through vaults (MA:/mcp-connector). In the docs' words, vault reference "is a per-session parameter, so you can manage your product at the `agent` resource granularity and your users at the `session` resource granularity" (MA:/vaults).
- One environment serves many sessions, but "each session gets its own isolated sandbox (a fresh Linux container)" and "Sessions do not share filesystem state" (MA:/environments).
- **Snapshot semantics:** a session copies the agent config at creation. Agent updates reach only new sessions (MA:/permission-policies: "Running sessions keep the toolset configuration they were created with"). Subagent lists pin versions when the listing agent is saved (MA:/agent-setup). Deployments pin one agent version until you re-send the agent ID (MA:/scheduled-deployments).
- Deleting a session does not affect memory stores, vaults, skills, environments, agents or uploaded files (MA:/session-operations).

---

## 2. Agent definition

### 2.1 Fields

From MA:/agent-setup and API:/agents (create body):

| Field | Required | Notes |
|---|---|---|
| `name` | yes | Human-readable name. Cannot be cleared. |
| `model` | yes | String ID or object `{id, speed, effort, inference_geo}`. `effort`: `low`/`medium`/`high`/`xhigh`/`max` or `{"type": "high"}`. `speed`: `standard` or `fast`. `inference_geo`: `us` or `global`. Claude 4.5 and later. |
| `system` | no | System prompt. "distinct from user messages, which should describe the work to be done". |
| `tools` | no | Array of `agent_toolset_20260401` (built-in tools), `mcp_toolset` (tools from a declared MCP server), and `custom` tools. Max 256 entries (MA:/self-hosted-sandboxes-custom-tools). |
| `mcp_servers` | no | `[{type: url, name, url}]`; max 20 per agent; each must be referenced by an `mcp_toolset` (MA:/mcp-connector). |
| `skills` | no | `[{type: anthropic|custom, skill_id, version}]` (MA:/skills). |
| `multiagent` | no | `multiagent_20261001` (subagents, dynamic workflows, advisor) or legacy `coordinator` (MA:/multiagent-orchestration). |
| `description` | no | |
| `metadata` | no | Arbitrary key-value pairs; merged per key on update. |
| `execution_identity` | no | AWS only: `{type: aws_role, role_arn}`, set at creation (MA:/scheduled-deployments; API:/agents). |

The response adds `id`, `type: "agent"`, `version`, `created_at`, `updated_at`, `archived_at` and fills defaults (MA:/agent-setup). The agent definition does **not** expose `max_tokens` or thinking settings; "runtime handles" them (MA:/migration).

### 2.2 Real examples copied from the docs

API create response (MA:/agent-setup):

```json
{
  "id": "agent_01HqR2k7vXbZ9mNpL3wYcT8f",
  "type": "agent",
  "name": "Coding Assistant",
  "model": {
    "id": "claude-opus-5-5",
    "effort": { "type": "medium" },
    "speed": "standard"
  },
  "system": "You are a helpful coding agent.",
  "description": null,
  "tools": [
    {
      "type": "agent_toolset_20260401",
      "default_config": {
        "permission_policy": { "type": "always_allow" }
      }
    }
  ],
  "skills": [],
  "mcp_servers": [],
  "multiagent": null,
  "metadata": {},
  "version": 1,
  "created_at": "2026-04-03T18:24:10.412Z",
  "updated_at": "2026-04-03T18:24:10.412Z",
  "archived_at": null
}
```

**The agent manifest format is Markdown with YAML frontmatter** (frontmatter = agent fields, body = `system` prompt). Example from MA:/permission-policies:

```markdown
---
name: Ops Agent
model: claude-opus-5-5
mcp_servers:
  - type: url
    name: github
    url: https://mcp.example.com/github
tools:
  - type: agent_toolset_20260401
    default_config:
      permission_policy:
        type: auto
    configs:
      - name: bash
        permission_policy:
          type: always_ask
  - type: mcp_toolset
    mcp_server_name: github
    default_config:
      permission_policy:
        type: auto
---
```

A multi-agent project with file-path references (CLI:/apply):

```markdown
---
name: Code reviewer
model: claude-opus-5-5
tools:
  - type: agent_toolset_20260401
    configs:
      - name: web_search
        enabled: false
      - name: web_fetch
        enabled: false
  - ./tools/*.json # the tools in these files are inserted here
skills:
  - ../skills/* # every skill under skills/
---

You review pull requests for correctness, security, and readability.
```

```markdown
---
name: Engineering lead
model: claude-opus-5-5
multiagent:
  type: multiagent_20261001
  subagents:
    type: enabled
    predefined_agents:
      - ./reviewer.md
---

You coordinate engineering work. Delegate code review to the reviewer.
```

A least-privilege agent in YAML (MA:/secure-deployment, trimmed by helper):

```yaml
name: Support Agent
model: claude-opus-5-5
tools:
  - type: agent_toolset_20260401
    default_config:
      enabled: false
      permission_policy: {type: always_ask}
    configs:
      - {name: read, enabled: true, permission_policy: {type: always_allow}}
      - {name: write, enabled: true, permission_policy: {type: auto}}
      - {name: web_fetch, enabled: true, allowed_domains: [help.example.com], permission_policy: {type: auto}}
  - type: custom
    name: lookup_order
    description: Look up one order by its ID. Returns the status, the items, and the delivery date.
    input_schema: {type: object, properties: {order_id: {type: string, description: The order ID from the ticket}}, required: [order_id]}
```

### 2.3 Versions and updates

All from MA:/agent-setup unless noted:

- Update is `POST /v1/agents/{id}`. A changing update creates a new version. A no-op update returns the existing version.
- **Optimistic concurrency:** optional `version` in the body. If supplied and stale, 409. If omitted, last write wins. Docs: supplying `version` is right for interactive callers; omitting it "fits declarative apply loops where the loop owns the agent, such as a CI job that syncs checked-in agent definitions".
- Omitted fields are preserved. Scalars (`model`, `system`, `name`, `description`) are replaced; `null` clears `system`/`description`. `model` is replaced as a whole object (except `effort` is kept if the model id is unchanged). Arrays (`tools`, `mcp_servers`, `skills`) are fully replaced. `metadata` merges per key; `null` deletes a key. `multiagent` merges when both sides are `multiagent_20261001`.
- `GET /v1/agents/{id}/versions` lists full history (`ant beta:agents:versions list --agent-id ...`).
- Archive is irreversible: `POST /v1/agents/{id}/archive`. There is no agent delete in the guide; webhooks list `agent.deleted` (MA:/webhooks) (unverified how delete is exposed).
- **Session-level pinning:** `agent` on session create can be a string (latest version), `{type: agent, id, version}` (pinned), or `{type: agent_with_overrides, id, version?, model?, system?, tools?, mcp_servers?, skills?}`. Overrides replace in full, never merge, and do not create a version (MA:/sessions). The migration guide frames this as "pin sessions to a version to promote/roll back without a deploy" (MA:/migration).
- **Mid-session changes:** only `agent.tools` and `agent.mcp_servers` can change on an existing session, and only while it is `idle`; full replacement; session-local (MA:/session-operations). Model, system and skills are fixed for the session. A `system.message` event can append system-level context mid-session on supported models (MA:/events-and-streaming).

---

## 3. Environment definition

### 3.1 Fields (API:/environments, MA:/environments)

```
name: string (required)
description: string | null
metadata: map
scope: "organization" | "account"     # API orgs support only organization
config:
  type: cloud | self_hosted
  # cloud only:
  networking:
    type: unrestricted | limited
    allowed_hosts: [..]            # bare hostnames or *.example.com; no scheme/port/path
    allow_package_managers: bool   # default false; required true if packages set
    allow_mcp_servers: bool        # default false
  packages: { apt: [], cargo: [], gem: [], go: [], npm: [], pip: [] }
```

Real example (MA:/environments):

```yaml
# yaml-language-server: $schema=https://platform.claude.com/schemas/ant/beta/environment.json
name: data-analysis
config:
  type: cloud
  packages:
    pip:
      - pandas
      - numpy
      - scikit-learn
    npm:
      - express
  networking:
    type: limited
    allow_package_managers: true
```

Self-hosted environment (MA:/self-hosted-sandboxes):

```yaml
# yaml-language-server: $schema=https://platform.claude.com/schemas/ant/beta/environment.json
name: self-hosted
config:
  type: self_hosted
```

### 3.2 Semantics worth copying

- Packages install before the agent uses the sandbox, in alphabetical manager order (apt, cargo, gem, go, npm, pip); versions can be pinned, e.g. `"sqlalchemy==2.0.30"`, `"rails:7.1.0"` (MA:/environments).
- Networking: `limited` allows only `allowed_hosts` plus optional package-manager hosts (a maintained list: GitHub, npm, PyPI, crates, Go proxy, Maven, RubyGems, Packagist, Ubuntu, Docker registries). A refused request on 80/443 gets a 403 naming the blocked host. API default when `networking` is omitted is `unrestricted`; the Console form defaults to **Limited** (MA:/environments).
- `allowed_hosts` also filters `web_search`/`web_fetch`, which "run on Anthropic's servers" not in the sandbox (MA:/environments).
- If `allow_mcp_servers` is false, session creation fails with 400 when the agent declares an MCP host not in `allowed_hosts` (MA:/environments).
- The docs warn that network access "is granted by host, not by operation", so `git push` to an allowed host is possible (MA:/environments).
- Environments "are not versioned. If you update an environment frequently, keep your own record of the changes" (MA:/environments).
- Lifecycle commands: `ant beta:environments list|retrieve|archive|delete` (MA:/environments). Update exists: `POST /v1/environments/{id}` (API:/environments).

### 3.3 Cloud sandbox spec (MA:/cloud-sandboxes-reference)

Ubuntu 24.04, x86_64, up to 8 GB memory and 10 GB disk. Preinstalled: Python 3.10-3.13, Node 20-22, Go, Rust, Java 21, Ruby, PHP, GCC/Clang, PostgreSQL 16 and Redis 7 (not running), git, jq, ripgrep, ffmpeg, pandoc, LibreOffice, TeX Live, Playwright with Chromium. Paths: `/workspace` (working directory), `/mnt/session/uploads/`, `/mnt/session/outputs/`, `/mnt/memory/<slug>/`.

### 3.4 Cloud vs self-hosted options (MA:/choosing-an-environment, MA:/self-hosted)

| Option | Sandboxes | Service (API, agent loop, storage) | Model |
|---|---|---|---|
| Cloud sandboxes (default) | Anthropic | Anthropic | Anthropic |
| Self-hosted sandboxes | You | Anthropic | Anthropic |
| Self-hosted Managed Agents | You | You | Anthropic, or a provider you choose |

"The agent definition is the same whichever you choose" (MA:/choosing-an-environment). Self-hosted sandboxes give up `file` and `github_repository` session resources, repo skill discovery, env-var vault credentials and the preinstalled runtimes (MA:/choosing-an-environment). Partner sandbox platforms publish guides: AWS Lambda MicroVMs, Blaxel, Cloudflare, Daytona, E2B, Fly.io, GKE Agent Sandbox, Modal, Namespace, Superserve, Vercel (MA:/self-hosted-sandboxes).

---

## 4. Session lifecycle

### 4.1 Create and start

- Two-step lifecycle: create the session, then send a `user.message` event. Or seed with `initial_events` (max 50; only `user.message` and `user.define_outcome`); a non-empty list creates the session directly in `running` (MA:/sessions).
- "The environment's sandbox starts provisioning as soon as the session is created, so the first tool call does not wait on it" (MA:/sessions). The engineering post says the opposite design goal for the brain: containers are provisioned lazily "via a tool call ... only if they are needed", which cut p50 TTFT about 60% and p95 over 90% (https://www.anthropic.com/engineering/managed-agents). (inference: provisioning starts eagerly in the background, but inference does not wait for it.) The self-hosted server exposes this as `scheduler.sandbox_claim: immediate | tool_call` (MA:/self-hosted/configuration-reference).
- Create rejections: >1 `user.define_outcome`, outcome without rubric, >100 file document blocks, body >32 MB (413) (MA:/sessions).

```bash
ant beta:sessions create --agent "$AGENT_ID" --environment-id "$ENVIRONMENT_ID"

ant beta:sessions create <<YAML
agent:
  type: agent
  id: $AGENT_ID
  version: 1
environment_id: $ENVIRONMENT_ID
YAML
```
(MA:/sessions)

### 4.2 Resources mounted into the session

| Resource | Shape | Behavior | Source |
|---|---|---|---|
| `file` | `{type: file, file_id, mount_path?}` | Read-only copy under `/mnt/session/uploads/`; max 500 per session; can be added/removed at runtime via `/v1/sessions/{id}/resources` | MA:/files |
| `github_repository` | `{type, url, authorization_token?, mount_path?, checkout?: {type: branch|commit}}` | Cloned under `/workspace/<repo>`; repos cached across sessions; token never echoed; token can be rotated; also discovers skills in `.claude/skills/` | MA:/github |
| `memory_store` | `{type, memory_store_id, access: read_write|read_only, instructions}` | Mounted at `/mnt/memory/<slug>/`; max 8 per session; fixed at creation | MA:/memory |

Outputs: files the agent writes to `/mnt/session/outputs/` become Files API files scoped to the session (`GET /v1/files?scope_id=sesn_...`) (MA:/files).

### 4.3 Statuses (MA:/session-operations)

| Status | Meaning |
|---|---|
| `idle` | Waiting for input (user message or tool confirmation). Start state without `initial_events`. "A session that completes its work goes `idle`, not `terminated`." |
| `running` | Agent executing. |
| `rescheduling` | Transient error, retrying automatically. |
| `terminated` | Unrecoverable error, or archived. |

Idle carries `stop_reason.type`: `end_turn`, `requires_action` (with `event_ids` to answer), `budget_reached` (MA:/events-and-streaming); also `retries_exhausted` and `refusal` (MA:/workflow-runs; API:/sessions). `retries_exhausted` covers, among others, `tool_use_limit_reached_error` and `compaction_limit_reached_error` (API:/sessions).

### 4.4 Resume, interrupt, long-running behavior

- **Resume:** send another `user.message`; history persists until deletion (MA:/events-and-streaming).
- **Checkpointing:** "When a session goes idle, Claude Managed Agents checkpoints its sandbox", preserving filesystem and installed packages. Sandbox state is kept **30 days after the sandbox is created**; after that a resumed session starts from a fresh sandbox (MA:/events-and-streaming).
- **Interrupt:** `user.interrupt`, optionally followed by a `user.message` in the same request. A model response stops immediately; a running tool call may take longer. The turn ends with `session.status_idle` / `end_turn` (MA:/events-and-streaming). With `session_thread_id` it stops one thread (MA:/session-threads).
- **Waiting:** a session paused for a tool confirmation "waits indefinitely" (MA:/permission-policies).
- **Compaction** is built into the harness ("built-in prompt caching, compaction") and reported by `agent.thread_context_compacted` (MA:/overview, MA:/reference). Self-hosted default trigger is about 90% of the context window (MA:/self-hosted/configuration-reference).
- **Budgets:** optional hard USD cap per session, `{"type":"limit","max_list_cost":{"amount":"125","currency":"USD"}}` (cents as a string); only at creation; pauses the session with `budget_reached`; can be raised or removed (removal is permanent) (MA:/sessions, MA:/budgets).

### 4.5 Archive and delete (MA:/session-operations)

- Archive (`POST /v1/sessions/{id}/archive`): blocks new events, keeps history. A `running` session must be interrupted first.
- Delete (`DELETE /v1/sessions/{id}`): permanent; deletes record, events and sandbox; also session-produced files.
- Listing: cursor pagination with `next_page`/`prev_page`; filters `agent_id`, `agent_version`, `created_at[...]`, `deployment_id`, `memory_store_id`, `statuses`, `include_archived`, `order` (API:/sessions).

### 4.6 Session object (API:/sessions)

`id`, `type: session`, `agent` (resolved snapshot), `environment_id`, `status`, `title`, `metadata`, `resources`, `vault_ids`, `budget`, `usage` (tokens, `list_cost`, `active_seconds`, `server_tool_use`), `stats`, `outcome_evaluations`, `deployment_id`, `created_at`, `updated_at`, `archived_at`.

---

## 5. Events

### 5.1 Complete catalog (MA:/reference)

Naming convention: `{domain}.{action}`.

**User-sent:**

| Type | Purpose |
|---|---|
| `user.message` | Text, image or document content. Starts or continues work. |
| `user.interrupt` | Stop the agent (optionally one thread via `session_thread_id`). |
| `user.custom_tool_result` | Answer an `agent.custom_tool_use` (`custom_tool_use_id`, content). |
| `user.tool_confirmation` | Allow or deny a paused built-in or MCP call (`tool_use_id`, `result: allow|deny`, `deny_message`). |
| `user.define_outcome` | Set a goal plus rubric; a grader loop runs (MA:/define-outcomes). |
| `user.tool_result` | Self-hosted environments only: the worker posts built-in tool results. |
| `system.message` | Append privileged system context mid-session (supported models only). |

**Agent-emitted:** `agent.message`, `agent.thinking` (progress signal only, no content), `agent.tool_use`, `agent.tool_result`, `agent.mcp_tool_use`, `agent.mcp_tool_result`, `agent.custom_tool_use`, `agent.thread_context_compacted`, `agent.thread_message_received`, `agent.thread_message_sent`.

**Session-emitted:** `session.status_running`, `session.status_idle` (with `stop_reason`), `session.status_rescheduled`, `session.status_terminated`, `session.deleted`, `session.updated`, `session.error` (typed `error` with `retry_status`: `retrying`, `exhausted`, `terminal`), `session.usage`, `session.thread_created`, `session.thread_status_running`, `session.thread_status_idle`, `session.thread_status_rescheduled`, `session.thread_status_terminated`, and `workflow_run.created|status_running|status_idle|status_ended|error|phase_started|phase_ended`.

**Span events (observability):** `span.model_request_start`, `span.model_request_end` (with `model_usage`), `span.outcome_evaluation_start|ongoing|end`.

**Stream-only deltas (opt-in, never persisted):** `event_start`, `event_delta` (MA:/event-deltas).

`session.error` types seen in the API reference: `billing_error`, `compaction_limit_reached_error`, `credential_host_unreachable_error`, `max_workflow_runs_error`, `mcp_authentication_failed_error`, `mcp_connection_failed_error`, `model_overloaded_error`, `model_rate_limited_error`, `model_request_failed_error`, `program_error`, `repository_authentication_error`, `repository_checkout_error`, `repository_clone_error`, `repository_forbidden_error`, `repository_not_found_error`, `thread_limit_error`, `timeout_error`, `tool_use_limit_reached_error`, `unknown_error` (API:/sessions).

### 5.2 Streaming mechanics (MA:/events-and-streaming)

- Send: `POST /v1/sessions/{id}/events` with `{"events": [...]}` (batch of events).
- Stream: `GET /v1/sessions/{id}/events/stream` with `accept: text/event-stream` (SSE). **A stream delivers only events emitted after it opens. There is no replay.** Open the stream before sending.
- History: `GET /v1/sessions/{id}/events`, paginated, filter by `types[]`.
- Reconnect recipe: open a new stream, list the full history to seed seen IDs, tail the stream and skip duplicates.
- `agent.message` is buffered: emitted after the model request completes. Live token previews need `event_deltas[]=agent.message` on the stream (MA:/event-deltas).
- `processed_at` is null while a sent event is still queued behind earlier events.
- Per-thread streams: `GET /v1/sessions/{id}/threads/{thread_id}/stream` and `.../events` (MA:/session-threads).
- The engineering post says the earlier design used "the WebSocket event stream" and moved to the session log (https://www.anthropic.com/engineering/managed-agents).

CLI:

```bash
ant beta:sessions:events stream --session-id "$SESSION_ID"
ant beta:sessions:events send --session-id "$SESSION_ID" <<'YAML'
events:
  - type: user.message
    content:
      - type: text
        text: Analyze the performance of the sort function in utils.py
YAML
ant beta:sessions:events list --session-id "$SESSION_ID" --type agent.tool_use --type agent.tool_result --format jsonl
```
(MA:/events-and-streaming)

### 5.3 Tool approval and custom tool flow (MA:/events-and-streaming, MA:/permission-policies)

1. The session emits `agent.custom_tool_use`, `agent.tool_use` or `agent.mcp_tool_use`.
2. It goes `session.status_idle` with `stop_reason.type: requires_action` and `stop_reason.event_ids`.
3. The client answers each ID with `user.custom_tool_result` or `user.tool_confirmation`. A custom tool result can be sent before step 2.
4. When all blocking events are resolved, the session returns to `running`. A denied call returns a rejection tool result that includes `deny_message`.

Each `agent.tool_use`/`agent.mcp_tool_use` carries `evaluated_permission` (`allow`/`ask`/`deny`) and usually `evaluation` (`{"type":"auto","evaluated_permission":{"type":"deny","reason_code":"high_risk"}}`). Confirming a call that is not `ask` returns 400. In multi-agent sessions a subagent's blocking events are cross-posted to the primary thread with `session_thread_id` (MA:/session-threads).

### 5.4 Webhooks (MA:/webhooks)

Separate vocabulary (`session.status_idled`, `session.status_run_started`, `session.budget_reached`, `session.thread_idled`, `session.outcome_evaluation_ended`, `vault_credential.refresh_failed`, `agent.created|updated|archived|deleted`, `deployment.*`, `deployment_run.*`, `environment.*`, `memory_store.*`). Thin payloads (type + ID only), Standard Webhooks signatures, at-least-once, no ordering, 3 attempts then dropped. Registered in the Console only.

---

## 6. Tools and permissions

### 6.1 Built-in toolset `agent_toolset_20260401` (MA:/tools)

`bash`, `read`, `write`, `edit`, `glob`, `grep`, `web_fetch`, `web_search`. All on by default. `default_config` sets the baseline (`enabled`, `permission_policy`); `configs[]` overrides per tool by `name`. Tool output over 100,000 characters is written to a sandbox file and the model gets a truncated preview plus the path. Web tools accept `allowed_domains` xor `blocked_domains`, `max_content_tokens`, `user_location` (MA:/tools-web-restrictions).

### 6.2 Custom tools (MA:/tools)

`{type: custom, name, description, input_schema}`. "Claude does not run a custom tool itself": your app receives `agent.custom_tool_use` and replies `user.custom_tool_result`. Names cannot start with `mcp__` or `ant__` or reuse a built-in name. In self-hosted sandboxes the SDK worker can serve custom tools from inside the sandbox, including wrapping an internal MCP server (MA:/self-hosted-sandboxes-custom-tools).

### 6.3 MCP (MA:/mcp-connector)

Agent declares `mcp_servers: [{type: url, name, url}]` plus an `mcp_toolset` per server, with allowlist/denylist via `default_config.enabled` and `configs`. Remote streamable HTTP (SSE fallback) (MA:/reference). **MCP calls are made from Anthropic's side, not the sandbox** (MA:/choosing-an-environment). Private servers need an MCP tunnel (research preview) or a worker-side wrapper. Connection failures do not block session start; they emit `session.error` (`mcp_connection_failed_error`, `mcp_authentication_failed_error`).

### 6.4 Permission policies (MA:/permission-policies)

| Policy | Behavior |
|---|---|
| `always_allow` | Runs with no confirmation. **Default for the agent toolset.** |
| `always_ask` | Pauses for approval. **Default for MCP toolsets** ("so new tools added to an MCP server do not run ... without approval"). |
| `auto` | The server evaluates each call: run, deny (`Permission to use {tool_name} has been denied.`, cannot be overridden), or pause. Considers tool, input, earlier calls and user intent from `user.message`. "`auto` is not a human checkpoint." |

Policies apply to server-executed tools only, not custom tools. Set per toolset (`default_config.permission_policy`) or per tool (`configs[].permission_policy`).

**Human approval UX:** `ant beta:sessions connect` shows "Allow tool call?" with Yes / No / "No, and tell the agent why" (CLI:/sessions-connect). The Console session viewer and the self-hosted console show Approve/Deny cards (MA:/self-hosted/console). An Anthropic quickstart renders "an inline Allow/Deny gate" per bash command (MA:/quickstart).

---

## 7. Credentials

### 7.1 Vaults (MA:/vaults)

- A vault is "the collection of credentials associated with an end user": `{display_name, metadata}`. Workspace-scoped: "any API key with workspace access can reference them". Max 20 credentials per vault.
- Credential types:
  - `mcp_oauth`: keyed by `mcp_server_url`; access token, `expires_at`, optional `refresh` block (`token_endpoint`, `client_id`, `scope`, `refresh_token`, `token_endpoint_auth: none|client_secret_basic|client_secret_post`). Anthropic refreshes tokens.
  - `static_bearer`: keyed by `mcp_server_url`; fixed token.
  - `environment_variable`: keyed by `secret_name`; "stored in the sandbox as an opaque placeholder ... substituted with the real secret at egress. The agent never sees the secret value." Scoped by its own `networking.allowed_hosts` and `injection_location: {header, body}`.
- Secret fields are write-only and never returned.
- Matching: MCP credential URL vs agent server URL after normalization; first vault with a match wins; no match means an unauthenticated attempt.
- Credentials are re-resolved periodically so rotation or archival applies to running sessions without restart. `POST .../credentials/{id}/mcp_oauth_validate` diagnoses refresh failures.
- Limits of the placeholder approach (docs): clients that validate key format or compute signatures (AWS SigV4) fail; tokens returned by an exchange arrive in the sandbox unredacted.

### 7.2 What the agent can and cannot see

- MCP credentials never enter the sandbox; env-var credentials appear only as placeholders (MA:/secure-deployment-risks).
- Engineering post: "the tokens are never reachable from the sandbox where Claude's generated code runs". Git: the token clones the repo at sandbox init and is wired into the local remote, so push/pull work "without the agent ever handling the token". MCP: "Claude calls MCP tools via a dedicated proxy; this proxy takes in a token associated with the session ... fetch the corresponding credentials from the vault". "The harness is never made aware of any credentials." (https://www.anthropic.com/engineering/managed-agents)
- Self-hosted server: Git traffic is proxied through the server, which adds the token ("The token that your client sends never reaches the sandbox") (MA:/self-hosted/differences). Env-var credentials need the `cma-egress` gateway, which swaps placeholders (`cma_ph_...`) into request headers only (MA:/self-hosted/agent-identity).
- Docs advice: never give the agent a Claude API key, because code could call the API directly and bypass tool settings, approvals and budget (MA:/secure-deployment).

---

## 8. The `ant` CLI user experience

### 8.1 Install and auth (CLI:/quickstart, CLI:/authentication)

```bash
brew install anthropics/tap/ant
# or: curl the release tarball from github.com/anthropics/anthropic-cli/releases (v2.9.0 in docs)
# or: go install github.com/anthropics/anthropic-cli/v2/cmd/ant@latest
ant --version
ant auth login            # browser OAuth against the Console; --no-browser for remote hosts
ant auth status
ant auth print-credentials --access-token
ant profile list | ant profile activate other-ws | ant --profile other-ws ...
ant @completion zsh > "${fpath[1]}/_ant"
```

Credential sources: `ANTHROPIC_API_KEY`, OAuth login profiles stored under `$ANTHROPIC_CONFIG_DIR` (`credentials/<profile>.json`, `configs/<profile>.json`), Workload Identity Federation for CI. `--base-url`/`ANTHROPIC_BASE_URL` points the CLI at another host, which is how it talks to a self-hosted server (CLI:/authentication, MA:/self-hosted/call-the-api).

### 8.2 Command grammar (CLI:/using)

`ant <resource>[:<subresource>] <action> [flags]`. Beta resources live under `beta:` and the CLI sends the beta header automatically. Examples: `ant beta:agents retrieve --agent-id ...`, `ant beta:sessions:events list --session-id ...`, `ant beta:vaults:credentials create`, `ant beta:environments:work stats`, `ant beta:worker poll`.

Input: scalar flags, relaxed-YAML structured flags (`--agent '{type: agent, id: ..., version: 1}'`), repeatable flags (`--tool`, `--event`), a JSON/YAML body on stdin merged with flags, and `@file` references (`system: "@./prompts/researcher.txt"`). Output: `--format auto|json|jsonl|yaml|pretty|raw|explore`; list/retrieve open an interactive fold-and-search TUI in a terminal; `--transform` (GJSON) plus `-r`; list endpoints auto-paginate; `--debug` prints HTTP.

```bash
AGENT_ID=$(ant beta:agents create \
  --name "My Agent" \
  --model '{id: claude-opus-5-5}' \
  --transform id --raw-output)
```
(CLI:/using)

### 8.3 `ant apply`: resources as code (CLI:/apply)

This is the heart of the "manifest + CLI" experience.

- "`ant apply` creates and updates Claude API resources from files: agents, environments, skills, memory stores, deployments, and vaults." You describe each resource in a file, run `ant apply`, approve the plan, and commit `claude-lock.json`.
- File-to-resource mapping: "A file holds the request body you would send to that kind's create endpoint."
  - Agent: Markdown in `agents/` (frontmatter = body, prose = `system`).
  - Environment: YAML in `environments/`. Memory store: YAML in `memory_stores/`. Vault: YAML in `vaults/` (`display_name`, `metadata` only; secrets are not in files).
  - Deployment: Markdown in `deployments/` (prose = first message).
  - Skill: a directory with `SKILL.md`, conventionally under `skills/`, uploaded as one bundle.
  - Any kind except skills can be YAML, JSON or Markdown. JSON Schemas for editor validation: `https://platform.claude.com/schemas/ant/beta/<kind>.json`.
- Kind inference order: top-level `type` field, then parent directory name, then file name prefix (not for vaults).
- **References by relative path:** wherever the API expects another resource's ID, write the path (`../skills/pr-summary`, `./reviewer.md`, `../environments/cloud.yaml`). `ant apply` creates in dependency order and pins agent and skill references to the version it just applied. Globs work under `skills` and `tools`. Skills can also be a GitHub tree URL, pinned to a commit until `--upgrade`.
- Interactive plan:

```text
± Name                    Plan
+ ./agents/summarizer.md  create

Resources  + 1 to create

Apply these changes? (y)es / (n)o / (d)etails y
...
+ ./agents/summarizer.md  created    agent_011CYm1BLqPXpQRk5khsSXrs
State written to ./claude-lock.json
```

- Lockfile:

```json
{
  "version": 1,
  "origin": {
    "base_url": "https://api.anthropic.com",
    "organization_id": "1b0c2a4d-6c1f-4f0e-9a57-2e8d1c3b4a5f",
    "workspace_id": "wrkspc_01JwQvzr7rXLA5AGx3HKfFUJ"
  },
  "resources": {
    "./agents/summarizer.md": {
      "kind": "agent",
      "id": "agent_011CYm1BLqPXpQRk5khsSXrs",
      "version": "1",
      "hash": "d23251c8d99b3613a64f3f8d87f5fad4",
      "remote_hash": "1b771bee5bdbf600a5ad972fdac32d94"
    }
  }
}
```

  "The two hashes fingerprint what was last sent and what the API returned." That is how drift is detected.
- Reconcile rules: `ant apply` with no args reconciles every tracked file; deleting a field clears it on the resource if clearable. Drift (edited, archived or deleted outside the files) blocks with `This plan cannot be applied:` unless `--force`. Deleting a file leaves the resource until `--prune` (archives it; deletes skills). Renaming a file declares a new resource. `ant apply` cannot adopt resources it did not create (except Console "Export as code" downloads, which include a lockfile).
- Flags: `--dry-run`, `--yes`, `--force`, `--prune`, `--upgrade`, `--lock-file <path>`, `--verbose`.
- CI: `ant apply --dry-run .` on PRs, `ant apply --yes .` on main, commit the lockfile even after a partial failure, one apply at a time (nothing locks the lockfile), Workload Identity Federation instead of stored keys. A GitHub Actions workflow is given in the page (uses `anthropics/setup-ant@v1`).
- Version requirements: `ant apply` needs CLI 1.30.0+; vault files 1.34.0+; paths in `predefined_agents` 1.40.0+.

### 8.4 Sessions from the shell (CLI:/scripting, CLI:/sessions-connect)

```bash
ant beta:sessions create --agent agent_011CYm1BLqPXpQRk5khsSXrs --environment-id env_01595EKxaaTTGwwY3kyXdtbs --title "Summarization task"
ant beta:sessions:events send --session-id session_01JZCh78XvmxJjiXVy3oSi7K \
  --event '{type: user.message, content: [{type: text, text: "Summarize the benefits of type safety in one sentence."}]}'
ant beta:sessions:events list --session-id session_01JZCh78XvmxJjiXVy3oSi7K --transform 'content.0.text' --raw-output --format auto
ant beta:sessions:events stream --session-id ... --format jsonl
ant beta:sessions connect sesn_011CZkZAtmR3yMPDzynEDxu7          # TUI
ant beta:sessions connect sesn_011CZkZAtmR3yMPDzynEDxu7 --web    # local web viewer
```

`ant beta:sessions connect` (CLI 1.32.0+) loads the transcript and follows live. Keys: Enter sends `user.message`, Esc sends `user.interrupt`, Ctrl+O toggles detail, Ctrl+C detaches ("The session keeps running"). It prompts "Allow tool call?" for pending approvals. In multi-agent sessions the TUI follows the primary thread. `--web` serves the Console session viewer from `127.0.0.1` through the local `ant` process, so "Your credentials never leave the CLI"; the URL is one-time and valid for 2 minutes (CLI:/sessions-connect).

### 8.5 Other CLI commands seen

`ant files upload --file`, `ant beta:files list --scope-id sesn_...`, `ant beta:sessions:resources add|list|update|delete`, `ant beta:sessions:threads list|archive`, `ant beta:sessions:threads:events stream|list`, `ant beta:sessions update --budget ...`, `ant beta:vaults:credentials create|update|mcp-oauth-validate`, `ant beta:memory-stores:memories ...`, `ant beta:deployments pause|unpause|archive|run`, `ant beta:deployment-runs list`, `ant beta:dreams create|retrieve|cancel|archive|list`, `ant beta:environments:work stats|stop`, `ant beta:worker poll|run` (MA:/files, MA:/session-threads, MA:/memory, MA:/scheduled-deployments, MA:/dreams, MA:/self-hosted-sandboxes-reference).

---

## 9. The shortest path (MA:/quickstart)

1. Create a Console account. Install the CLI (`brew install anthropics/tap/ant`) and run `ant auth login` (or export `ANTHROPIC_API_KEY`).
2. Write `coding-assistant.md`:

   ```markdown
   ---
   name: Coding Assistant
   model: claude-opus-5-5
   tools:
     - type: agent_toolset_20260401
       configs:
         - name: web_search
           enabled: false
         - name: web_fetch
           enabled: false
   ---

   You are a helpful coding assistant. Write clean, well-documented code.
   ```

3. Write `environment.yaml`:

   ```yaml
   # yaml-language-server: $schema=https://platform.claude.com/schemas/ant/beta/environment.json
   name: quickstart-env
   config:
     type: cloud
     networking:
       type: limited
       allow_package_managers: true
   ```

4. `ant apply coding-assistant.md environment.yaml` (IDs go to `claude-lock.json`).
5. `ant beta:sessions create --agent "$AGENT_ID" --environment-id "$ENVIRONMENT_ID" --title "Quickstart session"`.
6. Open the stream, send a `user.message`, and process events until `session.status_idle`. The docs say this step "needs more logic than a single shell command" and use the SDK. (From the shell, `ant beta:sessions connect` does the same interactively.)

What happens (MA:/quickstart): provision a sandbox, run the agent loop, run tools in the sandbox, stream events, then go idle with `session.status_idle`. There is also a Claude Code onboarding skill: `/claude-api managed-agents-onboard`.

---

## 10. Console / UI

- **Agent builder** (`platform.claude.com/workspaces/default/agent-quickstart/`): model and system prompt editor, add MCP servers by URL and authenticate, tools, skills; "Console shows the equivalent API request" as you configure; inline session runner (MA:/onboarding, via helper notes). Console can "Export as code" with a lockfile (CLI:/apply).
- **Environments page** (`platform.claude.com/environments`): create cloud or self-hosted environments; generating an environment key is Console-only (MA:/self-hosted-sandboxes).
- **Sessions list and viewer** (`platform.claude.com/sessions`, Developers and Admins): list with status, agent, tokens, cost, creator. Viewer has a timeline minimap with one lane per thread, a transcript grouped by model request, and inspector tabs: Session (cost over time vs budget), Events (raw, with deltas view), Tools (counts, failures, median duration), Resources (mounted files, repos, memory stores, outputs, skills), Threads (MA:/session-observability).
- **Webhooks** settings page (MA:/webhooks). Usage/Cost pages group by agent (MA:/session-observability).
- **Self-hosted console**: served by `cma-server` at the API address; SSO sign-in only; create agents, run sessions with Approve/Deny cards, manage environments (with a Workers tab), vaults, memory stores, skills (MA:/self-hosted/console).

---

## 11. Architecture

### 11.1 What Anthropic says publicly (engineering post)

Source for this subsection: "Scaling Managed Agents: Decoupling the brain from the hands", Lance Martin, Gabe Cemaj, Michael Cohen, April 8, 2026, https://www.anthropic.com/engineering/managed-agents.

- Three virtualized components: a **session** ("the append-only log of everything that happened"), a **harness** ("the loop that calls Claude and routes Claude's tool calls to the relevant infrastructure"), and a **sandbox** ("an execution environment where Claude can run code and edit files"). "We're opinionated about the shape of these interfaces, not about what runs behind them."
- First design put session, harness and sandbox in one container, which made the container a "pet": a failed container lost the session, debugging meant shelling into containers with user data, and VPC access required network peering.
- Interfaces named in the post:
  - Sandbox as a tool: `execute(name, input) → string`. Provisioning: `provision({resources})`. A dead container surfaces as a tool-call error that Claude may retry.
  - Harness recovery: `wake(sessionId)`, `getSession(id)` to fetch the event log and resume from the last event; `emitEvent(id, event)` to write durably during the loop.
  - Context access: `getEvents()` selects "positional slices of the event stream". The harness can transform fetched events before sending them to Claude (cache-friendly ordering, context engineering).
- "The session is not Claude's context window": the log is the durable, recoverable context store; compaction and trimming happen in the harness, not in storage.
- Security: credentials never reachable from the sandbox (Git token wired at clone time; MCP via a proxy that resolves vault credentials by session token).
- Performance: lazy container provisioning cut p50 TTFT about 60% and p95 over 90%. "Scaling to many brains just meant starting many stateless harnesses."
- "Many hands": each hand is a tool; "brains can pass hands to one another". Managed Agents is described as a "meta-harness" that can host Claude Code or task-specific harnesses.

### 11.2 Where each part runs (MA:/secure-deployment-risks)

| Part | Where | Limited by |
|---|---|---|
| Agent loop | Anthropic's servers (self-hosted: your server) | tool set, permission policies, budget |
| `bash` and file tools | the sandbox | environment networking, tool set, policies |
| `web_search`/`web_fetch` | Anthropic's servers | domain lists, org settings, `limited` hosts |
| Vault secrets | outside the sandbox | URL, hosts, injection location |
| Session history | Anthropic's servers until deleted | keys, roles, deletion |
| Custom tools | your application | your code |

### 11.3 Self-hosted sandboxes: the work-queue protocol

- "A `self_hosted` environment acts as a work queue." Creating a session enqueues a work item; your worker claims it, downloads skills and memory stores, runs each tool call locally and posts results back (MA:/self-hosted-sandboxes). Workers need only outbound HTTPS.
- Environments Work API (API:/environments/work):
  - `GET /v1/environments/{env}/work/poll?block_ms=1..999&reclaim_older_than_ms=` (long-poll; default reclaim of unacknowledged items after 5000 ms)
  - `POST .../work/{work_id}/ack` (queued to starting; removes it from the queue)
  - `POST .../work/{work_id}/heartbeat?desired_ttl_seconds=&expected_last_heartbeat=` (lease; first heartbeat uses `NO_HEARTBEAT`; 412 on mismatch; returns `lease_extended`, `ttl_seconds`, `state`)
  - `POST .../work/{work_id}/stop` (`force` optional), `GET .../work/{work_id}`, `GET .../work`, `GET .../work/stats` (`depth`, `pending`, `oldest_queued_at`, `workers_polling`), plus an update endpoint.
  - Work object: `id` (`work_...`), `data: {type: session, id}`, `state: queued|starting|active|stopping|stopped`, `secret` (per-session credential, only on poll), `metadata`, timestamps. "Work items are queued when sessions are created or when long-dormant sessions receive new messages."
- Tool results flow back as `user.tool_result` events (MA:/reference).
- Worker modes: always-on polling or webhook-triggered; in-process or sandbox-per-session (`ant beta:worker poll --on-work ./spawn.sh` launching a container whose entrypoint is `ant beta:worker run`) (MA:/self-hosted-sandboxes-workers).
- Credentials: environment key (scoped to one environment's queue, can read events and post results for every session in it) vs per-work-item `secret` (one session; required for memory endpoints) (MA:/self-hosted-sandboxes-security, MA:/self-hosted-data-and-access).
- Worker file tools confine paths, but "The confinement is a guardrail for the file tools only, not a sandbox. It does not constrain `bash`." (MA:/self-hosted-sandboxes-reference).

### 11.4 Self-hosted Managed Agents: the full stack

Sources: MA:/self-hosted, MA:/self-hosted/quickstart, MA:/self-hosted/configuration-reference, MA:/self-hosted/kubernetes, MA:/self-hosted-data-and-access (via helper notes unless noted).

- Components: **`cma-server`** ("Serves the API, runs the agent loop, and stores agents, sessions, and each session's history ... never runs an agent's shell or file tools"), **PostgreSQL 16+** (without it, an in-memory store that a restart erases), **workers** (`ant beta:worker` or SDK), a **console** served by the same binary, and an **admin CLI** `cma-server-admin` that creates environments and environment keys (MA:/self-hosted).
- Same API as the hosted service, so SDKs and `ant` work by changing base URL and key (MA:/self-hosted).
- Connection direction: apps and workers connect to the server. "The server never connects to a worker." (MA:/self-hosted-data-and-access).
- Scheduling: each server runs up to `scheduler.max_concurrent_turns` (64) turns at once plus reserved subagent slots; servers with free slots claim waiting work from the DB every `scheduler.claim_poll_interval` (1 s); events cross servers via DB polling every 25 ms (`store.event_poll_interval`) and a LISTEN connection; a DB heartbeat tracks live servers (MA:/self-hosted/configuration-reference, MA:/self-hosted/upgrade). No object store or message queue appears in the docs. (inference: Postgres is the only stateful dependency; servers are stateless replicas, matching the blog's "stateless harnesses".)
- Timeouts: `limits.model_call_timeout` 20m, `limits.stream_idle_timeout` 5m, `limits.mcp_call_timeout` 4m (MA:/self-hosted/configuration-reference).
- Deployments: Docker Compose for development (server, Postgres, a `migrate` container, 10 workers that each start one container per session; port 8400 on loopback). Production: two Helm charts, `cma-server` (two server replicas behind a Service) and `cma-sandboxes` (a dispatcher that polls the server and gives each session its own gVisor pod via the Kubernetes Agent Sandbox controller, with a 10 GiB PVC per session for `/workspace`) (MA:/self-hosted/quickstart, MA:/self-hosted/kubernetes).
- Sandbox lifetime on self-hosted: Compose containers exit about 1 minute after a turn ends and at most about 1 hour after start (the turn continues in a new container; interrupted tool calls re-run). Kubernetes pods go away about 5 minutes after a turn ends; `/workspace` persists on the PVC (MA:/self-hosted/call-the-api, MA:/self-hosted/kubernetes).
- Inference providers: `anthropic` (default), `bedrock`, `vertex`, `foundry`, or `gateway` (formats `bedrock-invoke`, `anthropic-messages`, `vertex-raw-predict`). Agents keep Claude model IDs and the server translates. Per-user short-lived gateway tokens via an `oauth_exchange` callback (MA:/self-hosted/inference-provider).
- Self-hosted-only features: SSO via OIDC with roles `admin`/`developer`/`user` (non-admins see only what they created; no sharing), external secret managers (AWS, GCP, Azure, HashiCorp Vault), server-signed agent identity JWTs for MCP gateways, and the `cma-egress` gateway (MA:/self-hosted/differences).
- Not available self-hosted: cloud environments, Files API, `mcp_oauth` credentials (no refresh flow), prebuilt Office skills, scheduled deployments, dreams, webhooks, dynamic workflows and advisor (only `coordinator` multi-agent) (MA:/self-hosted/differences).
- Allowlists default closed: `mcp.allowed_hostnames`, `git.allowed_hostnames` and `git.allowed_push_refs`, `web_tools.enabled: false` (MA:/self-hosted/differences).
- Tenancy: "one deployment = one tenant at one trust level"; environments do not separate trust levels (MA:/self-hosted-data-and-access).
- Upgrades: semver release archives; patch upgrades need no backup; minor upgrades run an online migration with rolling replacement; a guard refuses migration while servers of another release run (MA:/self-hosted/upgrade).
- Licensing and access: download by request through an Anthropic account team; licensed under "Software License Agreement: Claude Managed Agents Server" (MA:/self-hosted). It was previously named "cma-onprem" (MA:/self-hosted/upgrade).

### 11.5 Durability and recovery (summary)

- Session log is durable and outside the harness; the harness can be restarted with `wake(sessionId)` (blog).
- `rescheduling` status and `session.status_rescheduled` cover automatic retry of transient errors (MA:/session-operations).
- Hosted sandbox checkpoint at idle, kept 30 days from sandbox creation (MA:/events-and-streaming).
- Self-hosted: unacknowledged work items are reclaimed; leases expire without heartbeats; `user.interrupt` re-queues a session's work after a failure (MA:/self-hosted-sandboxes-operations).

### 11.6 Multi-agent model (MA:/multiagent-orchestration, MA:/session-threads, MA:/workflow-runs)

- Subagents run in persistent session threads (`sthr_`), share the session's sandbox, filesystem and vault credentials, have isolated context and their own event streams. One level of delegation; max 25 live child threads.
- Dynamic workflows: the agent writes a program the server runs in the background as a workflow run with phases; no API to start, stop or list runs; limits 64 concurrent threads per run, 1,000 agents per run, 24 h lifetime, 10 open runs per session.
- Advisor: the primary thread consults a stronger model mid-turn.
- The primary-thread stream is a condensed view; blocking events from children are cross-posted to it.

### 11.7 Other features in brief

- **Outcomes:** `user.define_outcome` with a rubric starts a grader loop in a separate context window; default 3 iterations, max 20 (MA:/define-outcomes).
- **Memory stores:** workspace-scoped text documents mounted as a directory; immutable versions; 100 kB per memory, 10,000 memories per store (MA:/memory).
- **Skills:** `SKILL.md` folders with progressive disclosure; max 500 per session (MA:/skills).
- **Scheduled deployments:** cron, timezone, jitter, pinned agent version, budget per run, runs recorded as `deployment_run` (MA:/scheduled-deployments).
- **Dreams** (research preview): an asynchronous job that consolidates a memory store plus past transcripts into a new store, run as a session (MA:/dreams).
- **Observability:** usage on session and thread, OpenTelemetry export, Console viewer (MA:/session-observability).

---

## 12. Limits, beta status, pricing

- **Beta.** All endpoints need `anthropic-beta: managed-agents-2026-04-01`; the docs examples send `anthropic-version: 2026-10-21`. Enabled by default for all API accounts. MCP tunnels and dreaming are research previews behind an access request (MA:/overview). Memory store endpoints use `agent-memory-2026-07-22` instead (MA:/memory).
- Available on the Claude API, Claude Platform on AWS and Claude Models on Google Cloud (Anthropic managed), with feature differences (MA:/overview).
- Not eligible for ZDR or HIPAA, except self-hosted Managed Agents for ZDR (MA:/overview).
- **Rate limits** per organization: create endpoints 300 requests/minute; read endpoints 1,200 requests/minute (MA:/reference).
- Other limits: 20 MCP servers per agent; 256 tool entries; 20 credentials per vault; 500 files, 500 skills, 8 memory stores per session; 50 `initial_events`; 32 MB request body; 25 live child threads; 1,000 scheduled deployments per organization (pages cited above).
- **Pricing** (https://platform.claude.com/docs/en/about-claude/pricing#claude-managed-agents-pricing): tokens at standard model rates (caching multipliers apply; batch discount does not), web search $10 per 1,000, and **session runtime $0.08 per session-hour**, metered to the millisecond only while status is `running` (idle, rescheduling and terminated time is free). Session runtime replaces container-hour billing. Worked example: 1-hour Opus 5.5 session with 50k input and 15k output tokens costs $0.58. Self-hosted pricing: contact the account team.

---

## 13. Design takeaways for Bob OS

### 13.1 Product decisions a faithful emulation must copy

1. **Four nouns, one verb set.** Agent, environment, session, events. Every resource has create, retrieve, list (cursor pagination), update, archive, and delete, with typed IDs (`agent_`, `env_`, `sesn_`, `sevt_`). Archive is the soft, audit-preserving delete.
2. **Agent = versioned manifest, no secrets.** Integer versions created only on real change; optimistic concurrency via `version`; field-level update rules (scalars replace, arrays replace, metadata merges). Sessions pin a version or take the latest, and can carry per-session overrides that never create a version.
3. **Markdown-with-frontmatter manifest.** Frontmatter is the API create body; the prose is the system prompt. The same convention extends to deployments (prose = first message). For Bob this maps naturally onto Bob's own mode/rules files (inference).
4. **`ant apply` with a lockfile.** Directory conventions (`agents/`, `environments/`, `skills/`, `memory_stores/`, `deployments/`, `vaults/`), kind inference, references by relative path resolved in dependency order and version-pinned, an interactive plan with diff, `--dry-run`/`--yes`/`--prune`/`--force`, drift detection by local and remote hashes, and a lockfile that records `base_url`/org/workspace and refuses mismatched credentials. This is what makes "agents in Git" feel like Terraform.
5. **Generic CLI derived from the API.** `ant <resource>[:<sub>] <action>`, YAML-ish flags, stdin bodies, `@file` inlining, `--transform`, `--format`, an explorer TUI, and auto-pagination. Every API resource is a CLI command, so docs show curl and CLI side by side.
6. **`sessions connect`.** Attach and detach from a running session in a TUI (send, interrupt, approve), and `--web` for a local browser viewer that never exposes credentials.
7. **Event log as the source of truth.** Append-only typed events in both directions, `{domain}.{action}` names, `processed_at`, SSE live tail with no replay plus a paginated history for catch-up, batch send, and a single control channel for messages, interrupts, approvals and custom tool results.
8. **Idle is not done-and-dead.** `idle` with a `stop_reason` (`end_turn`, `requires_action` + `event_ids`, `budget_reached`) is the normal resting state; `terminated` only for errors or archive. Resume by sending another message.
9. **Permission policies per tool with three values**, and safer defaults for third-party tools (built-ins `always_allow`, MCP `always_ask`). Every tool-use event records `evaluated_permission` and the evaluation for audit.
10. **Credentials outside the sandbox.** Vaults bound per session, MCP auth injected by a proxy, Git tokens wired at clone time or proxied, env-var secrets as placeholders swapped at an egress proxy.
11. **Environment = template; session = isolated sandbox.** Networking `limited` with allowlist plus package-manager presets; packages declared, not scripted. Sandboxes provisioned eagerly in the background but never on the inference critical path.
12. **Brain/hands/session separation.** Stateless harness processes that can be restarted from the log; sandboxes reached only through a tool-execution interface; sandbox failure becomes a tool error. Workers pull work (outbound only) with claim, ack, heartbeat lease and stop.

### 13.2 Things tied to Anthropic's hosted cloud that need a different answer self-hosted

Anthropic's own self-hosted product answers most of these, so it is a direct template.

| Hosted assumption | Self-hosted answer (Anthropic's, from docs) | Bob OS note (inference) |
|---|---|---|
| Anthropic runs the agent loop | `cma-server` runs it, stateless, scaling by replicas over Postgres | Bob Shell would need a headless, event-emitting mode for the harness role, or the platform drives Bob Shell inside the sandbox. This is the biggest design fork: CMA's loop runs **outside** the sandbox; Bob Shell today runs where the files are. |
| Anthropic-managed cloud containers | Workers poll a work queue; Docker per session (Compose) or gVisor pods via Agent Sandbox (Kubernetes) | Copy the work-queue protocol and the two packaged topologies (Compose for laptops, Helm for clusters). |
| Console at platform.claude.com, API keys, org/workspace | One server API key (admin) + OIDC SSO with three roles; console served by the server | Copy. Note CMA's own limit: one deployment is one trust level. |
| Vault OAuth refresh by Anthropic | `mcp_oauth` not supported; `static_bearer` only; external secret managers | Decide whether to implement OAuth refresh. |
| Egress-time secret substitution | Optional `cma-egress` MITM proxy, header-only, explicit host allowlist | Expensive to build (CA distribution, TLS interception); could defer. |
| Web search and fetch on Anthropic's side | Off by default; depends on inference provider | Bob OS must provide these as MCP or custom tools. |
| Files API, scheduled deployments, dreams, webhooks | Not available on the self-hosted server | Webhooks and cron are cheap to add and are useful; the Files API can be replaced by workspace volumes. |
| Inference to Claude API | Pluggable providers and gateways with per-user tokens | Bob's model routing would sit here. |
| Dynamic workflows, advisor | Not available self-hosted; only `coordinator` with up to 20 listed agents | Start with the `coordinator` subset. |
| Sandbox checkpoint at idle, 30-day retention | Kubernetes: PVC per session for `/workspace`, retention setting | Copy the PVC-per-session approach. |
| `auto` permission classifier | Same API; how the self-hosted server evaluates `auto` is not documented (unverified) | Needs an equivalent risk classifier, or ship `always_allow`/`always_ask` only at first. |

### 13.3 Open questions I could not verify

- How `auto` permission evaluation is implemented, and whether it runs on the self-hosted server.
- The exact semantics of the Work API `update` endpoint (listed, not read in detail).
- Whether agents can be hard-deleted through the API (the `agent.deleted` webhook exists; the guide shows only archive).
- The exact internal harness used by CMA (the post calls it a "meta-harness" and names Claude Code as one possible harness, but does not say CMA runs Claude Code).
