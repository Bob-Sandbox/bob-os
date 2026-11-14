# Omnara: product model and user experience (as implemented)

Source: local clone `/Users/adamshedivy/Documents/IBM/sandbox/ai/omnara` at commit `1fdd067c` (2026-11-05). All paths below are relative to that root unless absolute. Line numbers refer to that commit. Runtime internals (worker loop, omnarad, sandboxes, event storage) are covered by another agent and are touched here only where they explain user-visible behaviour.

**Headline finding.** Omnara is *not* a wrapper around a coding-agent CLI. It runs its own agent loop on the server (the `worker` process), calls model HTTP APIs directly (OpenAI Responses, OpenAI Chat Completions, Anthropic Messages), and uses machines only as remote "hands" for tool calls such as `run_command`. Its "coding agent" examples are a Codex-style system prompt plus Omnara's own tools, not the Codex or Claude Code binaries. This is the single biggest architectural difference from what Bob OS needs.

---

## 1. Repo map

| Path | What it is |
|---|---|
| `cmd/api` | Public REST API server (`omnara-api`). Also hosts the API-as-MCP server and admin subcommands such as `reconcile-defaults` (`docs/self-hosting/configuration.mdx:350-354`). |
| `cmd/worker` | Executes agent turns: claims work, builds model context, calls the model provider, runs tools (`docs/self-hosting/architecture.mdx:44`; `internal/harness/worker/worker.go:92-161`). |
| `cmd/maintenance` | Reaps locks, times out stuck work, reconciles machine pools, deletes memory files (`docs/self-hosting/architecture.mdx:46`). |
| `cmd/migrate` | One-shot goose migration runner. |
| `cmd/daemon` | `omnarad`, the machine daemon that executes tool calls on a machine (`architecture.mdx:50`). |
| `cmd/sandbox`, `cmd/chroot-sandbox` | Small launchers into `internal/sandbox` (Landlock/seccomp and a chroot helper with `cap_sys_chroot`; `cmd/chroot-sandbox/install.sh`). Used by the worker for file tools ("File search and scripted edits require a Linux worker", `CONTRIBUTING.md`). Runtime detail; not user-facing. |
| `internal/` | ~70 packages. User-model relevant: `agentconfig` (manifest schema + compiler), `agentconfigcompile`, `toolcatalog`, `toolpermission`, `httpapi` (routes), `authz`, `skills`, `modelprovider`, `modelprotocol`, `model/{openairesponses,openaichatcompletions,anthropicmessages}`, `machinepool/providers/*`, `integration*`, `cronschedule`, `eventwebhook`. Runtime: `harness/{kernel,tools,worker}`, `omnarad`, `machinedaemon`, `sandbox`. |
| `api/openapi/openapi.yaml` | Single hand-written OpenAPI 3 spec, 17,500 lines, 505 schemas, "Omnara API 0.1.0". Server code is generated from it (`oapi-codegen.yaml`). The agent config JSON Schema is a component of this spec (`internal/agentconfig/source_schema.go:20,339-341`). |
| `migrations/` | 73 goose migrations (SQL plus one Go migration `000026_migrate_agent_config_names.go`). |
| `frontend/apps/web` | React dashboard (TanStack Router; `src/router.tsx`). |
| `frontend/packages/cli` | The `omnara` npm CLI (`package.json` name `omnara`, bin `omnara`, Node >= 22). Commander + Ink. |
| `frontend/packages/sdk` | `@omnara/sdk`, generated with `@hey-api/openapi-ts` (`sdk/package.json:70,86`), plus hand-written SSE stream helper `agent-event-stream.ts`, device login, Zod schemas. |
| `frontend/packages/react` | `@omnara/react`: hooks such as `useAgentChat`, `useAgentInteractions`, used by both the web app and the CLI chat TUI. |
| `docs/` | Mintlify docs (`docs/docs.json`). |
| `examples/` | 15 examples; most are `agent.yaml` + `SKILL.md` "give this prompt to your coding agent" bundles; `cli-agent` is a full SDK chat client; `custom-tool-webhook` is a custom tool worker. |
| `skills/setup-omnara-agent/SKILL.md` | A Claude-Code-style skill that drives a coding agent through install, login, and first launch. |
| `tools/` | Repo tooling: `ci`, `cluster-release`, `config-schema` (generates the config JSON schema), `goose`, `mcp-registry-sync`, `omnarad-release`, `omnaralint`. |
| `compose.yaml`, `compose.override.yaml`, `gateway.nginx.conf`, `default-machine-pools-example.yaml` | Self-hosting. |

The CLI lives at `frontend/packages/cli/src` and the SDK at `frontend/packages/sdk/src`.

---

## 2. Concept model

### Entities (from migrations, confirmed against `docs/concepts.mdx`)

| Entity | Table(s) | Scope / owner | Mutability |
|---|---|---|---|
| Organization | `orgs` (`000001_identity.sql:22`) | top level | — |
| Project | `projects` (`000001:231`) | org | renamable |
| Org membership | `org_memberships` (`000001:299`), roles `owner/admin/member` (`000001:309`) | org | — |
| Project membership | `project_memberships` (`000001:332`), roles `admin/developer/operator/viewer` (`000001:339`) | project, hangs off org membership | — |
| Org API key / PAT | `org_api_keys` (`000001:205`), `personal_access_tokens` (`000001:179`) | org / user | API keys can never hold `owner` (`000001:298-310`) |
| Actor | `actors` (`000001:269`) | project | attribution record for external humans; not a permission |
| Secret | `secrets` + `secret_versions` (`000001:358,442`) | **org, project, or user** (`owner_kind`, `000001:379-385`); kinds `generic`, `oauth_token_set`, `slack_app_credentials`, `aws_credentials` (`000014`) | owner and kind immutable (trigger `000001:~420`); values versioned (rotation) |
| Secret grant | `secret_grants` (`000001:503`) | secret → project | — |
| Model provider config | `model_provider_configs` (`000002_agents.sql:5-34`) | org | `api_format`, `api_variant`, `management_kind` immutable (trigger `000002:36-54`); name unique per org |
| Configured model | `configured_models` + `configured_model_revisions` (`000002:61-137`) | provider config | each revision immutable (`000002:120-137`); model points at current revision |
| Model grant | `project_model_grants` (`000002:139`) | model → project, with per-project overrides of limits (`CreateProjectModelGrantRequest`) | editable |
| Machine pool | `machine_pools` (`000003:5`) | org (tenant- or cluster-managed) | editable |
| Machine (BYO or pooled) | `machines` (`000003:83`) | org | — |
| Pool / machine grants | `project_machine_pool_grants`, `project_machine_grants` (`000003:222,268`) | → project; pool grants carry overrides (CPU, memory, env overlays; `UpdateProjectMachinePoolGrantRequest`) | editable |
| Agent machine binding | `agent_machine_bindings` (`000003:305`) | agent | runtime |
| Skill | `skills` + `skill_revisions` (`000009_skills.sql:3-56`) | **org, project, or user** | revisions append-only; name fixed |
| Skill grant | `skill_grants` (`000009:173`) | skill → project | — |
| Agent config | `agent_configs` (`000002:175-197`) + `agent_config_definitions` (`000061`) | project | **immutable** (DB trigger `000002:199-215` raises on UPDATE/DELETE); dedup on `(project, effective_definition_hash, source_format, source_hash)` |
| Agent profile | `agent_profiles` + `agent_profile_versions` (`000002:217-296`) | project; name unique among non-deleted | profile is a mutable pointer; versions are append-only with a `generation` counter |
| Agent | `agents` (`000002:298-352`; `000017` adds `agent_profile_id`) | project | identity immutable (id, org, project, profile, idempotency key; trigger `000017`); `current_config_id` **mutable**; state `active`/`archived` |
| Events / inputs / turns | `agent_events`, `agent_inputs`, `agent_turns` (`000004`) | agent | append-only timeline |
| Tool calls / results / interactions | `tool_calls`, `tool_call_results`, `agent_interactions` (`000005:866,1064,1539`) | agent | state machine |
| Artifacts / content blocks / processes | `000006` | agent | — |
| MCP connections, MCP server catalog | `000008`, `000033` | agent / global | — |
| Integrations | `integration_installs`, `integration_targets` (`000002:354,409`), `integration_subscriptions/runtime/inbox/states` (`000048`) | project | name and kind immutable |
| Cron triggers | `cron_triggers` (`000020`, delivery mode `000029`) | project | editable |
| Event webhooks | `event_webhooks` (`000058`), deliveries (`000041`) | project / profile / agent scope | editable |
| Memory stores | `memory_stores` (`000047`) | project | files have no history (`docs/agents/configuration.mdx`, "Memory stores") |

### Ownership and grants

Shared resources live at org, project, or user scope. A project can use a resource only if it owns it or holds an explicit grant; org or user ownership alone does not make it visible (`docs/concepts.mdx` "Grants"). The dashboard calls a grant "sharing". Grants exist for models, pools, machines, secrets, and skills. Model and pool grants carry per-project overrides, so the grant doubles as a per-project policy layer.

### Roles and permissions (`internal/authz/authz.go:10-64`)

- Org: `owner` → `org.own` ⊃ `org.manage` ⊃ `org.read` + org secrets.
- Project: `admin` = access_manage + manage + agent.operate; `developer` = manage + agent.operate; `operator` = read + agent.operate; `viewer` = read + agent.read.
- `agent.operate` lets you launch from an existing profile/config and send input. Saving a new config (including `config_source` at launch) needs `project.manage` (`internal/httpapi/agent_routes.go:713-716`). Docs call operators "launch-only access" (`docs/agents/overview.mdx`).

### Config vs profile vs agent (verified)

- **Agent config** (`acfg_…`): an immutable compiled document. Same source returns the same ID (`200`); different formatting gives a new ID but shares one compiled definition (`docs/agents/configuration.mdx` "Create a config"; `000061`). Names (provider, model, machine, pool, profile, memory store, integration) resolve to immutable UUIDs at compile time (`internal/agentconfig/compiler.go:221-297`), so renames do not affect existing configs. Skills are referenced by ID; the skill's *latest revision* is read at every model call (`docs/tools/skills.mdx`; `compiler.go:415-450` pins only the skill ID). So a config is not fully hermetic.
- **Agent profile** (`apr_…`): a named, versioned pointer to a config. `generation` starts at 1 and increments; update with `expected_current_config_id` for optimistic concurrency (409 on conflict). Deleting a profile does not stop agents launched from it.
- **Agent** (`agt_…`): a running, stateful conversation launched from a profile and/or config. It owns one ordered event timeline, a queue of inputs, machine bindings, subagents, and subscriptions. Its config can be swapped mid-conversation (`POST /agents/{id}/config`, recorded as a `config_change` input; `agent_routes.go:766-831`). It is archived, never deleted, and there is no unarchive.

### Mapping to Claude Managed Agents (CMA) terms (inference)

| CMA | Omnara | Notes |
|---|---|---|
| Agent (versioned definition) | Profile + its config versions | Omnara splits identity (profile) from content (config). A config can also be used without any profile. |
| Agent version | Agent config (`acfg_`) | Immutable, content-addressed. |
| Session | **Agent** (`agt_`) | Omnara has no separate "session" object. The agent *is* the session. No "multiple sessions per agent". |
| Environment | No first-class resource. Closest is **machine pool** (org resource: provider, image, defaults, limits) + **machine source** inside the config (cwd, env overlays, secrets, size, startup script) + pool-grant overrides. | The environment is defined partly by an operator (pool) and partly inside the manifest. |
| Events | Event timeline (4 durable kinds) + ephemeral frames | — |

---

## 3. The agent config (manifest)

### Where it is defined and parsed

- Go struct: `internal/agentconfig/source_schema.go:29-118` (`AgentConfigSource`).
- JSON Schema: OpenAPI component `AgentConfigDefinition` (`api/openapi/openapi.yaml`), exported as `internal/agentconfig/generated/agent_config.schema.json`. Generated by `tools/config-schema`.
- Parser: `ParseSource` (`source_schema.go:120-149`): YAML → JSON (single document only, string keys only, `source_schema.go:236-268`), canonicalise resource names, validate against the JSON Schema with YAML line/column mapping for errors, then decode.
- Semantic compiler: `internal/agentconfig/compiler.go` (`compile`, lines 221-297). It resolves names, validates cross-field rules, and adds implicit tools.
- Formats: `yaml` or `json` (`agent_configs.source_format` check, `000002:189`). Source is stored verbatim alongside the compiled definition.
- Top-level `additionalProperties: false`; required fields are `instruction` and `model` only.

### Field reference

**Top level**

| Field | Type / rule | Meaning |
|---|---|---|
| `version` | enum `v1`, optional | Forward compatibility. |
| `instruction` | string, must contain a non-space character; trimmed | System prompt. Required. |
| `model` | object, required | See below. |
| `tools` | map name → tool | Built-in or custom tools, plus integration tools `int__<integration>__<op>`. Keys match `^[A-Za-z_][A-Za-z0-9_]{0,63}$` or the `int__` pattern; `mcp__` prefix forbidden. |
| `mcp` | map server-name → server | Remote MCP servers. Server name `^[a-zA-Z][a-zA-Z0-9-]{0,31}$` (no underscores). |
| `machine_sources` | array | Where commands run (BYO machine or pool). |
| `skills` | array of `skl_…` IDs, unique | Attached skills. Skill *names* must be unique across the set (`compiler.go:433-447`). |
| `subagents` | map key → subagent | Helpers the agent can spawn. Key `^[A-Za-z_][A-Za-z0-9_]{0,63}$`. |
| `max_subagents` | int ≥ 1 | Cap on active subagents across all keys. |
| `max_depth` | int 1-8, default 1 | Nesting cap; inherited and cannot be raised by children. |
| `memory_stores` | array of `{name, access: read|read_write}` | Project memory stores mounted at `/memory/<name>/…`. Duplicates rejected (`compiler.go:253-270`). |
| `interaction_handlers` | map integration-name → `{}` | Route questions/approvals to an integration (Slack/Discord/GitHub). |
| `git_credentials` | `{integration, repository_ids?, read_only?}` | HTTPS git auth from a GitHub integration for processes on the machine. |

**`model`**: `provider_config` (provider name, required), `name` (configured model name, required), `context_window_tokens` (≥ 2; triggers compaction), `default_max_output_tokens` (≥ 1), `cache_retention` (`none|short|long`), `reasoning.effort` (non-empty string). The compiler fails if the model has `supports_tools: false` and any tool or MCP server is enabled (`compiler.go:288-294`). Project limits from the model grant cap the final values.

**Tool entry**: `type` (`built_in` default, or `custom`), `enabled` (bool/null), `permission` `{mode, parameters?}`, `deferred` (bool), and for `custom` only: `description` (required) and `input_schema` (required; `type: object`; every `required` field must be declared in `properties`, `compiler.go:753-767`). `description`/`input_schema` are rejected on non-custom tools (schema `if/then/else`).

**MCP server**: `url` (required), `auth` `{type: bearer|oauth|sigv4, secret_id: sec_…, service?, region?}`, `default_enabled`, `permission` (server-wide default), `deferred`, `tools: {remote_name: {enabled, permission, deferred}}`. Remote-only: there is no `command`/stdio form in the schema.

**Machine source** (`oneOf` `machine_name` or `machine_pool_name`): `cwd` (≤ 4096, no NUL), `env_overlay` (map, value or null), `secret_env_overlay` (map → `sec_…` or null), `description`. Pool-only fields: `max_machines` (default 1), `initial_num_machines` (default 1, ≤ max; forced to 0 when `max_machines: 0`), `delete_after_idle_minutes` (0 or ≥ 5), `machine_cpu`, `machine_memory_mb`, `machine_provider_options_overlay` (provider-specific; e.g. `startup_script`). Using pool-only fields on a BYO source is an error (`compiler.go:584-627`, `715-751`). Duplicate machine or pool IDs rejected (`compiler.go:543-570`). Env names starting `OMNARA_` are reserved (`docs/agents/configuration.mdx` "Machines").

**Subagent**: `type: profile|self` (`profile` requires `profile:` name; `self` forbids it), `description`, `model` (provider_config and name must appear together), `instruction.append`, `max_instances`, `archive_after_idle_minutes`. Subagents start with only the `task` text, share the parent's machines, never inherit integration tools or git credentials, and are archived with the parent (`docs/agents/configuration.mdx` "Subagents").

**Permission modes** (`internal/toolpermission/modes.go:15-19`): `always_allow`, `always_ask`, `always_deny`. The schema leaves `mode` as a free string; the compiler validates it against each tool's descriptors. `tool_search` only allows `always_allow` (`internal/toolcatalog/catalog.go:555`).

### Implicit tools (compiler adds them, source unchanged)

`missingDefaultToolNames` (`compiler.go:341-389`):
- any `machine_sources` → `run_command`, `write_process`, `read_process`, `stop_process`, `watch_process`, `list_processes`, `list_machines`, `inspect_machine`, `storage_upload`, `storage_download`;
- any pool source → also `create_machine`, `delete_machine`;
- `skills` → `skill`; `git_credentials` → `list_github_repositories`; `subagents` → the five subagent tools; a `read_write` memory store → `storage_write`; any deferred tool → `tool_search`;
- whenever any tool, MCP server, or memory store is present → `storage_list`, `storage_read`, `storage_search`.
Explicit entries (including `enabled: false`) win.

### Example configs

1. Minimal (README, `README.md` Quickstart):
```yaml
version: v1
instruction: |
  You are an engineering assistant. Use your machine to run commands.
model:
  provider_config: omnara-openrouter
  name: anthropic/claude-fable-5.1
machine_sources:
  - machine_pool_name: default-pool
```
2. Custom tool only, no machine (`examples/custom-tool-webhook/agent.yaml`): one `text_length` tool with `type: custom`, `description`, and a JSON Schema. Your worker polls `GET /tool-calls?state=ready&type=custom` and posts `POST /tool-calls/{id}/result`.
3. Coding agent with subagents (`examples/slack-coding-agent/agent.yaml`): a ~200-line Codex-style `instruction`; `model.reasoning.effort: high`; one pool source with `cwd: /workspace/repo`, `max_machines: 1`, `env_overlay`, `secret_env_overlay: {GH_TOKEN: sec_…}`, and `machine_provider_options_overlay.startup_script` that runs `gh repo clone`; tools `ask_question`, `web_search`, `web_fetch`; and `subagents.helper: {type: self, max_instances: 4}`. Replies go out through integration tools such as `int__engineering__post_message`.
4. (Range) `examples/sre-agent/agent.yaml:92-118`: AWS MCP with `auth.type: sigv4`, `default_enabled: false` plus an allowlist of tools, and `run_command` set to `always_allow`.
5. Full-featured reference: `docs/agents/configuration.mdx` top block (MCP with OAuth, custom tool, profile subagent, `max_depth: 2`).

---

## 4. CLI (`omnara`)

### How it is built

The CLI is generated from the SDK. `manifest.ts` declares command groups whose operations wrap SDK functions; flags are derived from the Zod schemas of each operation's path, query and body (`frontend/packages/cli/src/factory.ts:291-314`). Every generated command also accepts `--body <json>` and `--json` for raw output (`factory.ts:446-452`), and `--org`/`--project` default from saved config or `OMNARA_ORG_ID`/`OMNARA_PROJECT_ID`, with an interactive picker as fallback (`factory.ts:243-272`). So the CLI tracks the API almost one to one.

### Auth and config

- `omnara login [--no-browser] [--token-name]`: OAuth device flow against the issuer; saves a PAT (`login.ts:10-38`; `device-login.ts:149-162`). Any command run while logged out triggers the same flow if a TTY is present (`config.ts` `createTokenResolver`).
- `omnara logout`: deletes the saved token (does not revoke).
- `omnara config [--org] [--project] [--api-url] [--issuer-url]`: show or set defaults (`config.ts:172-200`). `omnara config select`: interactive org/project picker (`config.ts:203`).
- Config file `~/.config/omnara/config.json` (`config-file.ts:30`). Env overrides: `OMNARA_API_KEY`, `OMNARA_API_URL` (default `https://api.omnara.com/v1`, `config.ts:19`), `OMNARA_ISSUER_URL`, `OMNARA_ORG_ID`, `OMNARA_PROJECT_ID`.
- `omnara whoami` (`manifest.ts:1202`).

### Command tree (`manifest.ts`, `integration-setup.ts`, `agent-commands.ts`, `agent-wait.ts`)

- `agents` (`agent`): `list`, `get`, `wait` (`--activity-state` repeatable, `--timeout` seconds, default 300), `launch` (`--profile`, one of `--config`/`--file`/`--source`, `--name`, `--message`), `update` (replace running agent's config: `--file`/`--source`, `--expected-current-config-id`), `cancel`, `archive`, `mcp-add` (OAuth secret + MCP server), `chat [agent-id]`, `input` (`--message` or `--content-blocks`, `--delivery-mode`, `--cancel-open-interactions`), `events list`, `events stream <agent-id> [--after-sequence] [--deltas]` (JSON lines), `interactions list`, `interactions resolve` (`--answers` JSON).
- `profiles`: `list`, `get`, `create` (`--name`, `--file`/`--config`), `update` (point at a new config; reads current config itself for the optimistic check, or `--expected-current-config-id`), `rename`, `delete`, `mcp-add`.
- `orgs`: `create`, `overview`, `delete`. `projects`: `list`, `create`, `get`, `update` (rename), `delete`.
- `members` (+ `invitations list/create/delete/pending/accept/decline`), `keys` (`org list/get`; `personal list/create/revoke`).
- `machines`: `list`, `get`, `create` (prints daemon token + install line), `create-local` (creates and installs `omnarad` on this host), `update`, `delete`. `pools`: CRUD.
- `model-providers`: CRUD + `catalog`. `models`: CRUD on configured models.
- `secrets`: CRUD + `mcp-oauth`. `skills`: `list`, `get`, `create` (directory or .zip/.tar.gz; re-running creates a new revision), `delete`.
- `memory-stores`: CRUD + `files list/upload/delete` (download via `memory-files.ts`).
- `crons`: CRUD. `grant`: `skills|secrets|machines|pools|models` × `list/get/add/delete` (+ `edit` for pools and models overrides).
- `integrations`: `definitions`, `list`, `get`, `create`, `update`, `configure`, `slack` (browser setup), `profiles` (which profiles a Slack/Discord launcher offers), `disconnect`, `delete`.

Not in the CLI: custom tool-call listing/result submission, event webhooks, project-skill listing, turns, artifacts download (verified by grep of `manifest.ts`).

### Flows

- **Login**: `npx omnara login` → browser approval page with a code → PAT saved → `omnara config select`.
- **Launch from a file**: `omnara agents launch --file agent.yaml --message "…"`. The CLI reads the file and sends it as `config_source` (YAML or JSON chosen by extension; `config-attachment.ts`), so the server compiles, saves, and launches in one transaction. Or create a profile first: `omnara profiles create --name x --file agent.yaml`, then `agents launch --profile apr_…`.
- **Chat**: `omnara agents chat [agent-id]` opens an Ink TUI (`chat.tsx`, `chat-ui.tsx`) built on `@omnara/react` `useAgentChat`. It shows the transcript, a live status line and timer, the input backlog, and when an interaction is open it replaces the composer with an interactive prompt (arrow/j/k + Enter) and resolves it (`chat-ui.tsx:364-430`). `/quit` or `/exit` leaves. Messages are sent as normal (queued) input.
- **Stream events**: `omnara agents events stream <id> --deltas` prints every SSE frame as JSON; the SDK reconnects automatically.
- **Approve/answer**: in `chat`, or `omnara agents interactions resolve <agent> <interaction> --answers '[{"option_indices":[0]}]'`.

**Docs vs code**: `docs/events/sending-input.mdx` says "The CLI has no command for sending input" and `docs/events/interactions.mdx` says "The CLI has no interactions commands". Both are stale: `agents input`, `agents chat` and `agents interactions list/resolve` exist (`manifest.ts:126-199`, `agent-commands.ts:10-28`; added in "feat: Add Agent CLI interactions (#405)", 2026-09-04). The README does document `agents chat`.

---

## 5. API surface

Base: `https://api.omnara.com/v1` or `/api/v1` self-hosted. Almost everything is under `/orgs/{orgID}/projects/{projectID}/…`. Public IDs are typed prefixes plus 26 base32 chars (`agt_`, `acfg_`, `apr_`, `sec_`, `skl_`, `mch_`, `mpo_`, `evt_`, `ain_`, `trn_`, `tcl_`…).

Resource groups (tag → count of operations): Agents 16, Configs and Profiles 20 (configs, profiles, cron triggers, `/tool-catalog`, `/mcp-servers`), Events 11 (events, stream, turns, artifacts, event webhooks), Interactions 2, Organizations and Projects 21, Users and API Keys 16, Models 16, Machine Pools 11, Machines 14, Machine Daemon 10 (daemon-only auth), Skills 10, Memory Stores 10, Secrets 13, Integrations 18, Actors 3.

Key agent endpoints:
- `POST /agents` launch (`openapi.yaml:4603`; schema `CreateAgentRequest` `:13064`). Body: at least one of `profile`, `config`, `config_source`; not both `config` and `config_source`. Optional `name`, `message` or `initial_input` (text blocks + external `actor`), `tools` (integration tools only), `interaction_handlers`, `subscriptions`. `Idempotency-Key` header: first success `201` with a launch envelope, replays `200`.
- `POST /agents/{id}/inputs` (`CreateAgentInputRequest` `:13763`): `content_blocks` (text, inline media ≤ 20 files, 10 MiB each, 24 MiB total), `delivery_mode` `queued|steering`, `cancel_open_interactions` (steering only), `actor`. Backlog cap 50 (`409 agent_backlog_full`). Backlog management: `GET inputs/backlog`, `inputs/{id}/cancel|move|promote_to_steering|demote_to_queued`.
- `POST /agents/{id}/config` swap config; `POST /agents/{id}/cancel` stop current turn; `POST /agents/{id}/archive`.
- `GET /agents/{id}/tool-calls`, `POST …/tool-calls/{id}/result` (custom tools).
- `GET /agents/{id}/interactions`, `POST …/interactions/{id}/resolve`.
- `GET /agents/{id}/events`, `/events/stream`, `/turns`, `/turns/{id}/events`, `/artifacts/{id}[/content]`, `/usage`.

**How a config becomes an agent** (`internal/httpapi/agent_routes.go:643-753`): check idempotency replay *before* compiling (so a retry does not recompile against changed resources) → if `config_source`, require `project.manage`, compile against the project's resources and grants → derive integration tools/handlers into a new config if requested → `LaunchAgent` commits agent, initial input, subscriptions and any derived config atomically → start pool machine provisioning asynchronously.

**Auth** (`docs/api/authentication.mdx`; `openapi.yaml:9154-9159`): Bearer tokens — personal access tokens `omnara_pat_v1_…` (act as the user) and org API keys `omnara_org_v1_…` (service principal with org + per-project roles). Browser session cookie + CSRF header for the dashboard. Daemon tokens only on `/daemon/*`. No OAuth scopes: a token has the principal's full roles. Key minting and role changes require a dashboard session, so a key can never mint another. Device flow (RFC 8628, `client_id=omnara-cli`) yields a PAT. The API is also exposed as an MCP server at `/mcp` with OAuth (`internal/httpapi/apimcp/manifest.go`: `whoami`, `agents_launch`, `agents_input`, `agents_interactions_resolve`, …).

**Streaming** (`openapi.yaml:5410`; `docs/events/streaming.mdx`): SSE. Query `after_sequence`, `stream_deltas`; header `Last-Event-ID`. Durable events carry `id: <sequence>`; reconnect with `Last-Event-ID` to replay every durable event after it. Heartbeat comments every 10 s. Ephemeral frames (`tool_call_update`, `model_output_delta`) are not replayed; clients must re-query `GET /tool-calls` and `GET /interactions` after reconnect. `error` frame closes the response; only `service_unavailable` is retryable. Paged history: `GET /events?after_sequence=&limit≤500` or `before_sequence=0` for newest first. The SDK's `openAgentEventStream` handles reconnection.

---

## 6. Events and interactions (client view)

**Durable event kinds** (`AgentEvent`, `openapi.yaml:14180`): `agent_input`, `model_output` (with `stop_reason` `end_turn|tool_use|max_tokens|refusal|content_filter|error`, usage, provider metadata), `tool_result` (`outcome` `succeeded|failed|denied|canceled`), `context_checkpoint` (a compaction summary). Every event has `sequence`, `turn_id`, `turn_sequence`, `is_opening_event`.

**Ephemeral stream frames** (`AgentEventStreamData`, `:14395`): `tool_call_update` (`tool_call_id`, `agent_id`, `state`, optional `interaction_update`), sent for the agent *and every subagent below it*; `model_output_delta` (text, reasoning, tool-call argument deltas with coalescing counters); `error`.

**Tool call states** (`:13800`): `awaiting_authorization → awaiting_permission → ready → running | waiting → completed`. Custom calls stay `ready` until your system posts a result.

**Agent activity** (`AgentActivity`): `running | waiting_on_interaction | idle | archived`, plus `open_interactions`, `running_processes`, `working_subagents`.

**Input kinds** (`AgentInputKind`, `:13342`): `content` (you send), `interaction_response` (created by resolving), `control` (`cancel_current`), `config_change`. Delivery modes: `queued` (default), `steering` (next model call, ahead of the queue, new turn), `immediate` (system-only, for non-content kinds).

**Interactions**: kinds `permission` (from an `always_ask` tool) and `question` (from the `ask_question` tool). States `open | resolved | canceled`. Each has a generic form: `title`, `context` (label/value evidence), `questions[]` each with `prompt`, `multiple`, `options[]` (`allows_text` on an option invites free text). Permission forms are fixed: one question, `Allow` at index 0, `Deny` at index 1 (`internal/toolpermission/interaction.go:15-16`); Deny text becomes the reason the model sees. `ask_question` options always get an extra "Other" text option appended (`catalog.go:479-530`). Resolve with `{answers: [{option_indices: [..], text?}], actor?}`; first writer wins, identical replays return `200`, different answers `409`. Interactions are canceled (not deleted) by steering with `cancel_open_interactions`, by cancel, or by archive. Integrations can present them (Slack/Discord/GitHub) via `interaction_handlers`, and the dashboard always can.

**Permission defaults** (`internal/toolcatalog/catalog.go:473`, `permissions.go:9-19`): built-in `always_allow`, custom `always_allow`, MCP `always_ask`. Permission is per tool (per MCP tool), static per config; there are no argument-level or pattern rules (the `parameters` field exists for future modes but all three current modes take an empty object, `modes.go:21-57`). Changing a permission means a new config.

**Event webhooks**: project/profile/agent scope, HTTPS URL, event types `agent_input|model_output|tool_result|context_checkpoint|tool_call_update`, optional signing secret (`CreateEventWebhookRequest`).

---

## 7. Tools

**Built-in catalog** (`internal/toolcatalog/names.go:10-38`; `docs/tools/built-in.mdx`):
- Web: `web_search` (default Exa keyless), `web_fetch`.
- Human: `ask_question`.
- Commands/processes: `run_command` (`command`, `machine_id`, `shell`, `cwd`, `wait_ms` 0-30000, `io_mode pipe|pty`), `read_process`, `write_process` (pty input), `watch_process` (RE2 pattern, wakes the agent), `stop_process`, `list_processes`. Background processes message the agent when they exit.
- Machines: `create_machine`, `delete_machine`, `list_machines`, `inspect_machine`.
- Files/storage: `storage_list`, `storage_read`, `storage_search`, `storage_write`, `storage_upload` (machine → Omnara artifact), `storage_download` (Omnara → machine). Paths under `/memory` and `/artifacts`.
- Others: `skill`, `list_github_repositories`, subagents (`spawn_agent`, `read_agent`, `send_agent_message`, `stop_agent`, `list_agents`), `tool_search`, `call_deferred_tool` (reserved, Chat Completions only).
- `GET /tool-catalog` returns names, schemas, default permission and supported modes for the deployment.

Note: there is no built-in file read/edit tool on the machine (no `read_file`/`edit`); the model edits files with shell commands via `run_command`. Storage tools operate on Omnara-side storage.

**Custom tools**: declared in the config; Omnara holds the call durably in `ready`; an external worker polls and posts one result (first result wins). Result blocks can be text, inline media or structured data (`SubmitToolResultContentBlock`). Default `always_allow`.

**MCP**: remote HTTP servers only, called by Omnara's worker (not from the machine). Auth bearer / OAuth (with `secrets mcp-oauth` and `agents mcp-add` helpers) / SigV4. Tools exposed as `mcp__{server}__{tool}` (≤ 64 chars). Supports stateless and session-based MCP protocol versions with caching (`docs/tools/mcp.mdx`). An MCP server registry/catalog is browsable via `GET /mcp-servers`.

**Integration tools**: `int__<integration-name>__<operation>`, e.g. `post_message`, `discussion_comment`, `start_review`. Integration kinds today: `slack_thread`, `discord_thread`, `github_pr` (`IntegrationKind`, `openapi.yaml:11608`).

**Deferred tools**: `deferred: true` hides definitions until `tool_search` loads them (preserves prompt cache).

**Skills**: archive (`.zip`/`.tar.gz`, one top dir, ≤ 25 MB, ≤ 1000 entries, no symlinks) with `SKILL.md` frontmatter `name` (kebab, ≤ 64, matches dir) and `description` (≤ 1024); `SKILL.md` ≤ 256 KB (`docs/tools/skills.mdx`). Owned by org/project/user; shared by grants; uploading the same owner+name creates a new revision. The format is the Anthropic/Claude Code skill format. Only name and description enter context; the model calls the `skill` tool to load the body, and supporting files are installed onto whatever machines are attached at that moment (`compiler.go:415-417`; daemon fetches via `GET /daemon/skills/{skillID}/archive`). Agents always see the latest revision.

---

## 8. Model providers — and whether Omnara wraps an agent harness

**Configuration.** A *model provider config* (org-level) has `name`, optional `preset` (`openai`, `openrouter`, `anthropic`), `api_format` (`openai-responses`, `openai-chat-completions`, `anthropic-messages`), `api_variant` (`default`, `openrouter`, `bedrock`), `base_url`, `endpoint_path`, timeouts, `auth_kind` (`bearer_token`, `api_key_header`, `sigv4`), `credential_secret_id`, extra `headers`/`secret_headers` (`CreateModelProviderConfigRequest`; `000002:5-34`; `000018` adds bedrock). Under it, *configured models* declare `provider_model_slug`, context window, max output, tool/reasoning support, reasoning efforts, modalities. Then grant each model to projects (optionally overriding limits). Operators can auto-provision a default provider into new orgs from a YAML template (`docs/self-hosting/configuration.mdx:300-366`). Any OpenAI-compatible endpoint (vLLM, LiteLLM, watsonx gateways) fits through `openai-chat-completions` + custom `base_url`.

**Own loop, no harness adapters (verified).**
- The worker builds context and calls the provider directly: `internal/harness/kernel/agent_executor.go:39` (`ExecuteModelWork`), wire clients in `internal/model/{openairesponses,openaichatcompletions,anthropicmessages}`, HTTP routing in `internal/model/route/route.go`. Protocol enum `internal/modelprotocol/modelprotocol.go`.
- Omnara owns compaction (`context_checkpoint` events, `internal/compaction`), prompt caching, retries, deferred tool loading, and tool dispatch.
- A repo-wide search for Claude Code / Codex / ACP / "external agent" found only: docs telling users to paste setup prompts into Claude Code/Codex/Cursor, the E2B provider page noting its templates ship those CLIs, the dashboard onboarding deep links (`frontend/apps/web/src/components/overview/PromptOnboarding.tsx:69-70`), and instructions to add Omnara's own MCP server to those clients. There is no adapter that runs a third-party agent binary as the agent.
- The "coding agent" examples are Omnara's loop with a Codex-like system prompt (`examples/slack-coding-agent/agent.yaml`, `examples/cli-agent/agent-profile.yaml`).

Inference: you *could* run Bob Shell under Omnara only as a tool the model invokes (`run_command "bob …"`), with an outer LLM driving it. That doubles the agent and loses Bob's own event stream, permissions and session. It does not meet "Bob Shell is the agent".

---

## 9. Dashboard (`frontend/apps/web/src/router.tsx`)

- Auth: `/login`, `/signup`, `/verify-email`, `/forgot-password`, `/reset-password`, `/onboarding` (create org), `/invitations`, `/device` (approve CLI device login), `/oauth/authorize` (approve MCP clients).
- Org level ("All projects"): Overview `/`, `/agents` (all agents), `/members`, `/machines` (`/machines/byo`, `/machines/pools/$poolId`), `/models` (`/models/providers/$providerId`), `/integrations`, `/usage`, `/secrets`, `/skills[/$skillId]`, `/memory`, `/api-tokens`, `/settings`; user `/user/api-tokens`, `/user/account`.
- Project level `/projects/$projectId/…`: overview, `agents` (tabs **Profiles** and **Instances**, `ProjectAgentsPage.tsx:53-54`), `agents/new` (create profile in **Builder** form or **YAML** editor, inline validation, "Create & launch agent"), `agents/$agentId` (tabs **Chat** and **Event log**, `AgentView.tsx:47-48`; composer, stop button, queue display, interaction cards), `agent-profiles/$profileId` (tabs **Configuration** "Save revision", **Schedules** (cron), **Webhooks**, **Agents**, **Usage**, `AgentProfileView.tsx:46-60`), `integrations[/new/$kind|/$id]`, `models`, `machines` (BYO, pools), `secrets`, `skills`, `memory[/$storeId]` (file browser), `usage`.
- Not in the dashboard: mid-conversation config change ("not available in the dashboard yet", `docs/events/sending-input.mdx`).

---

## 10. Self-hosting experience

- **Services** (`compose.yaml`): `postgres:18`, `valkey:9` (Redis), `rustfs` (S3-compatible blob store) + init job, and behind profile `app`: `migrate`, `api`, `worker`, `maintenance`, `web`, `gateway` (nginx on host port 8000). Shared `memory-data` volume at `/var/lib/omnara/memory`. Images `ghcr.io/omnara-ai/omnara-*:${OMNARA_RELEASE:-latest}`.
- `compose.override.yaml` auto-loads in a checkout and builds every app image from the `Dockerfile` targets with `:local` tags.
- **First run** (`docs/self-hosting/deployment.mdx`): `docker compose --profile app up -d --build` → open `http://localhost:8000` → sign up; email driver is `console`, so the verification link is in `docker compose logs api`. `OMNARA_ALLOW_INSECURE_DEV_DEFAULTS=1` by default. For public access set `OMNARA_PUBLIC_URL` (Cloudflare Tunnel suggested); the host header must match.
- **Then** the user must create a model provider + secret + configured model + grant, and a place to run commands. A self-hosted install has no default pool or model unless the operator sets `OMNARA_DEFAULT_MACHINE_POOL_TEMPLATES` and `OMNARA_DEFAULT_MODEL_PROVIDER_TEMPLATE`.
- **Machines when self-hosting**: pool providers are all third-party sandboxes — `agent37, arker, blaxel, boxd, createos, daytona, e2b, freestyle, modal, superserve, tenki, unikraft` (`internal/machinepool/providers/`). There is no Docker/Podman/Kubernetes pool provider. The local option is a BYO machine: `omnara machines create-local` installs `omnarad` on the current host; `examples/sharepoint-mount` and `examples/unikraft-machine` show container images running `omnarad`.
- **`default-machine-pools-example.yaml`**: a template list for new orgs (`name: default-pool`, `provider: unikraft`, auth from env `OMNARA_UNIKRAFT_DEFAULT_POOL_TOKEN`, CPU/memory defaults and min/max, image, `max_total_machines: 10`, quotas, `delete_after_idle_minutes: 60`).
- **`skills/setup-omnara-agent`**: an agent-facing install script for Claude Code/Codex: prefer Omnara MCP tools if attached; else `npx omnara whoami`/`login`; ask what to build and where to talk to it; list granted models/pools via `grant … list --json`; write `omnara-agent.yaml`; `profiles create --file` then `agents launch --profile --message`; return the dashboard link.
- **Local fork tweak**: the working tree has uncommitted edits to `compose.yaml` and `gateway.nginx.conf` that make nginx read its DNS resolver from `/etc/resolv.conf` (`NGINX_ENTRYPOINT_LOCAL_RESOLVERS`) so the gateway works under Podman as well as Docker.

---

## 11. License and fork status

- **License**: Apache-2.0 (`LICENSE`; CLI `package.json` `license: Apache-2.0`). No `NOTICE` file. `CONTRIBUTING.md` has no CLA requirement. Apache-2.0 permits forking, modification and commercial use; obligations are keeping the license and notices and marking modified files. The "Omnara" name and logos are not licensed under Apache-2.0 (trademark is excluded by section 6), so a fork must rebrand.
- **Remotes**: `origin` = `github.com/ajshedivy/omnara` (personal fork), `upstream` = `github.com/omnara-ai/omnara`.
- **Divergence**: local `main` equals `origin/main` (0/0). No `upstream/*` refs have been fetched, so divergence from upstream cannot be measured without a `git fetch` (not run, to stay read-only). Latest commit `1fdd067c docs: name Omnara Cloud in the introduction description (#784)`, 2026-11-05; the last five commits all carry upstream PR numbers, so the fork appears to be an untouched mirror. A local branch `worktree-ignore-local-agents` exists (also pushed to origin). Only local changes: the two uncommitted Podman edits above.

---

## Docs vs code discrepancies found

1. CLI input and interactions: docs say none exist; the CLI has `agents input`, `agents chat`, `agents interactions list|resolve` (section 4).
2. `docs/self-hosting/configuration.mdx` gives the `OMNARA_DAEMON_RELEASE_URL` default as `https://releases.omnara.com/omnarad/latest`; `compose.yaml` sets `https://github.com/omnara-ai/omnara/releases/download/omnarad-stable`. Minor.
3. Skills: concept page says skills are "reusable instructions and tools"; in code a skill is instructions + files, and tools are not declared by skills.
4. `docs/agents/configuration.mdx` lists the schema well; it omits that `storage_list/read/search` are added whenever any tool exists (`compiler.go:370-386`).

---

## Design takeaways

### Product decisions that define the Omnara experience

1. **One manifest, compiled and immutable.** YAML/JSON source → validated, name-resolved, content-addressed config. Names in the file, immutable IDs in the compiled form. Excellent error locations (YAML line/column).
2. **Profile = stable name over config versions,** with generation numbers and optimistic concurrency. Launch from the profile; agents keep the config they started with until explicitly swapped.
3. **The agent is the session.** One durable, sequenced, replayable timeline per agent. Inputs are queued or steering; config can change mid-conversation as an event.
4. **Human-in-the-loop as data.** All approvals and questions are one generic form attached to a tool call; any client (dashboard, CLI TUI, Slack, your app) can render and resolve it; first writer wins.
5. **Grants as the sharing and policy layer.** Resources are owned at org/project/user scope and shared to projects with optional per-project overrides.
6. **Machines are pluggable "hands".** BYO via a daemon or sandbox pools from many vendors; the agent brain stays on the server.
7. **Implicit tooling.** Add a machine source and you get shell/process tools; add skills and you get the `skill` tool. The source stays minimal.
8. **API first, generated clients.** CLI and SDK are generated from one OpenAPI spec; the API is also an MCP server, and onboarding is a skill for other coding agents.

### Where it deliberately differs from Claude Managed Agents

- Any model and any provider wire format; CMA is Claude-only with Anthropic's harness.
- No separate Environment or Session resources; environment is pool + machine source; session is the agent.
- Machines can be your own computers (BYO daemon), and tool execution can span several machines per agent; subagents share machines.
- Integrations (Slack/Discord/GitHub), cron triggers, event webhooks and external actor attribution are built in.
- Custom tools are pull-based (poll `ready` calls) rather than client-side tool results in a session stream.
- Self-hostable with your own Postgres; Apache-2.0.

### What carries over to Bob OS (Bob Shell is the only agent)

Carries over well:
- The control-plane model: orgs, projects, roles (`admin/developer/operator/viewer`), grants, secrets with org/project/user scope, API keys and device login.
- Immutable, content-addressed config + named profile with generations. Bob OS needs the same split.
- The agent-as-session timeline with durable sequenced events, SSE with `Last-Event-ID` resume, and ephemeral delta frames.
- Input queue semantics (queued vs steering, backlog cap, cancel current turn).
- The generic interaction form and `always_allow/always_ask/always_deny` per tool, if Bob Shell can surface its approval prompts in a structured way.
- Machine pools + BYO daemon as the sandbox story; the per-source `env_overlay`, `secret_env_overlay`, `startup_script`, `cwd`, idle deletion.
- Skills packaged as `SKILL.md` archives, granted to projects and installed onto the machine at use time (Bob also uses file-based rules/modes, so installing onto the machine fits).
- CLI generated from OpenAPI; chat TUI over the same React hooks as the web app; a setup skill for other coding agents.

Does not carry over, or needs redesign:
- **The agent loop.** Omnara's worker *is* the agent. For Bob OS the loop must run inside the sandbox as the Bob Shell process. The worker becomes a session supervisor that starts Bob Shell, feeds it input, and translates its output into events. This moves state, compaction and the timeline source of truth partly onto the machine. Event fidelity depends on what Bob Shell emits (a structured stream mode or an ACP-style protocol would be needed).
- **`model:` section and model providers.** Bob Shell chooses and calls its own model. Model providers, configured models, model grants, context windows, reasoning effort, prompt caching, deferred tools and compaction largely disappear or become pass-through Bob settings.
- **Tool catalog and permissions.** Omnara's built-in tools (run_command, process tools, storage tools) are replaced by Bob Shell's own tools. Per-tool permission modes only work if Bob Shell exposes a hook or approval callback that Bob OS can intercept; otherwise permissions collapse to Bob's own allow/ask settings written into its config file.
- **MCP from the server.** Omnara calls MCP from the control plane; Bob Shell would call MCP from inside the sandbox, so MCP credentials must be injected into the machine (Omnara's `secret_env_overlay` model helps).
- **Custom tools as durable pull calls.** These need Bob Shell to call out to an Omnara-side broker (e.g. an MCP server hosted by Bob OS that implements the "ready → result" pattern).
- **Subagents.** Omnara's subagents are new agents sharing machines. Bob Shell's own subagent behaviour, if any, would be internal; cross-agent orchestration would need Bob OS-level spawning of more Bob Shell processes.
- **Sandbox providers.** Omnara has no Docker/Podman/Kubernetes pool provider; a self-hosted Bob OS (IBM context, OpenShift) needs that as a first-class provider.
