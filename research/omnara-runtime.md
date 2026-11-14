# Omnara runtime architecture — research report

Repository: `/Users/adamshedivy/Documents/IBM/sandbox/ai/omnara` at commit `1fdd067c` (2026-11-05), Apache 2.0 (`LICENSE`).
All paths below are relative to that repo root unless absolute. "Verified" means read in code; "Inference" is marked explicitly.

## Summary in five sentences

1. Omnara's agent loop runs **server-side in the `worker` process**, not on the machine: the worker claims an agent from a Postgres queue, makes exactly one model call or runs one batch of tool calls, commits the result, and releases the agent (`internal/harness/worker/worker.go`, `internal/harness/kernel/`).
2. Durability is a **Postgres state machine with leases**, not a workflow engine: an immutable `agent_events` log, typed state tables (`model_call_contexts`, `tool_calls`, `agent_interactions`), an `agent_wakeups` ready-queue claimed with `FOR UPDATE SKIP LOCKED`, and 90-second `agent_runtime_locks` leases (`migrations/000004…`, `000005…`).
3. A machine is any host running **`omnarad`**, which dials **out** to the API over HTTPS + WebSocket with a bearer daemon token; the API pushes "process offers" (shell commands, file transfers) and the daemon reports state back. The daemon is a generic remote process supervisor, not an agent.
4. Machine pools provision **hosted sandbox vendors only** (Agent37, Arker, Blaxel, boxd, CreateOS, Daytona, E2B, Freestyle, Modal, Superserve, Tenki, Unikraft); there is **no Docker, Podman or Kubernetes provider** in the code. The provider interface is small and clean, so adding one is feasible.
5. There is **no support for an external agent harness** (Claude Code, Codex, ACP) as "the agent". The whole data model assumes Omnara itself calls the model API, so making Bob Shell the agent is a deep change, not a plug-in.

---

## 1. Process and service topology

### Binaries (`cmd/`)

| Binary | Entry | What it does |
|---|---|---|
| `api` | `cmd/api/main.go` (521 lines) | Public REST API (oapi-codegen strict server), SSE event streams, daemon WebSocket hub, daemon HTTP endpoints, install script (`/install/omnarad.sh`), Omnara's own MCP server endpoint (`/mcp`). Builds a machine-pool manager too (`cmd/api/main.go:164`) for launch-time provisioning. |
| `worker` | `cmd/worker/main.go` (517 lines) | Runs the agent kernel (model calls + tool dispatch), cron trigger firing, Slack/Discord/GitHub integration inboxes, event-webhook delivery (`cmd/worker/main.go:221-271`, `:272-470`). Stateless, horizontally scalable. |
| `maintenance` | `cmd/maintenance/main.go` | Periodic jobs: reap expired runtime locks, expire daemon runtimes and process tools, reconcile pool machines (provision, cleanup, idle delete), archive idle agents, clean memory files (`internal/maintenance/core_jobs.go:21-166`, `machine_jobs.go:16-175`). Default tick 1s (`compose.yaml` `OMNARA_MAINTENANCE_INTERVAL`). |
| `migrate` | `cmd/migrate/main.go` | One-shot goose migrations (`migrations/`, incl. Go migrations like `000026_*.go`). |
| `daemon` (`omnarad`) | `cmd/daemon/main.go` → `internal/omnarad.Run` | The machine daemon. |
| `sandbox`, `chroot-sandbox` | `cmd/sandbox/main.go`, `cmd/chroot-sandbox/main.go` → `internal/sandbox` | **Worker-side** helper, not a machine sandbox. It runs the `storage_search` / scripted-edit file tools over the memory filesystem under Landlock + seccomp (`internal/sandbox/sandbox_linux.go:12-106`, `internal/harness/tools/file_sandbox.go`). Copied into the worker image (`Dockerfile:36-37,72-82`). |

### Compose services (`compose.yaml`)

| Service | Image | Role |
|---|---|---|
| `postgres` | `postgres:18-alpine`, host port 55432 | All durable state. Uses PG18 features (`uuidv7()` defaults in migrations). |
| `redis` | `valkey/valkey:9-alpine` | Pub/sub notifications, presence, rate limits. Not durable state. |
| `rustfs` + `rustfs-init` | `rustfs/rustfs:1.0.0` | S3-compatible blob store for artifacts/tool outputs; init creates buckets `omnara`, `omnara-test`. |
| `migrate` (profile `app`) | `ghcr.io/omnara-ai/omnara-migrations` | One-shot. App services depend on its successful exit. |
| `api`, `worker`, `maintenance`, `web` (profile `app`) | `ghcr.io/omnara-ai/omnara-{api,worker,maintenance,web}` | As above. `api`, `worker`, `maintenance` share the `memory-data` volume at `/var/lib/omnara/memory`. |
| `gateway` (profile `app`) | `nginxinc/nginx-unprivileged:1.29.5-alpine`, host port 8000 | Single public origin. Routes `/api`, `/mcp`, `/install`, `/.well-known`, `/healthz` to `api:8080`, else to `web:8080`; disables buffering and sets 1h timeouts for SSE and daemon WebSockets (`gateway.nginx.conf:24-40`). |

`compose.override.yaml` swaps the ghcr images for local builds from the multi-stage `Dockerfile` (targets `migrations`, `api`, `worker`, `maintenance`, `web`).

**Podman-specific:** the gateway resolves service names per request with `resolver ${NGINX_LOCAL_RESOLVERS}` filled from `/etc/resolv.conf`, explicitly "because the embedded DNS address differs between Docker and Podman" (`gateway.nginx.conf:13-16`, `NGINX_ENTRYPOINT_LOCAL_RESOLVERS: "1"` in `compose.yaml`). Nothing else podman-specific.

**Observability:** `observability/` is a separate Go module (Prometheus metrics, "wide event" JSON logs). No Prometheus/Grafana service in compose; each process serves `/metrics` and readiness (`cmd/worker/main.go:153-160`).

### How they talk

- Browser/SDK/CLI → gateway → `api` (HTTPS, SSE).
- `omnarad` → gateway → `api` (HTTPS for bootstrap/register/files, WebSocket for the control channel). Outbound from the machine only.
- `api` and `worker` never call each other directly. They coordinate through **Postgres** (work queue, state) and **Redis pub/sub** (wakeups, deltas, worker control, daemon inbox).
- `worker` → model providers (HTTPS), → MCP servers (HTTPS), → web search (Exa), → integrations.
- `maintenance` / `api` / `worker` → sandbox vendor APIs via the machine-pool manager.

### Minimum self-hosted deployment

Postgres 18, Redis (Valkey), an S3-compatible bucket, a **shared persistent filesystem** for memory files (RWX across api/worker/maintenance), plus `migrate` (one-shot), `api`, `worker`, `maintenance`, `web`, and a reverse proxy (`docs/self-hosting/deployment.mdx`, `docs/self-hosting/architecture.mdx`). Plus at least one machine running `omnarad` (BYO) or a pool backed by a hosted vendor account.

---

## 2. Where the agent loop runs

**Verified: in the `worker`.** `docs/self-hosting/architecture.mdx` states the worker "claims ready agent work, builds the model context, calls the model provider, and runs tools", and the code matches.

### Packages that own it

| Package | Role | Hand-written LOC (non-test) |
|---|---|---|
| `internal/harness/worker` | Claim loop, lease renewal, cancel control, drain | 745 |
| `internal/harness/kernel` | `AgentExecutor`: one model step or one tool batch | 2,393 |
| `internal/harness/tools` | Built-in tool implementations and dispatch | 9,689 |
| `internal/storage/internal/agentexecution` | The execution state machine: locking "units", pure `SelectNext` scheduler, publication of the execution head and wakeups | large part of `storage/internal` (50k incl. generated) |
| `internal/modelcontext`, `internal/compaction` | Build the prompt from the event log; compaction | 2.7k + 2.1k |
| `internal/model/*`, `internal/modelprovider` | Hand-written HTTP clients for three wire formats | ~9.8k + 1.4k |

### One turn, end to end (verified unless noted)

1. **Input.** Client `POST`s an agent input (`internal/httpapi/agent_runtime_routes.go:334 CreateAgentInput`). It is stored in `agent_inputs` (`migrations/000004_events_messages_turns.sql:91`) with `delivery_mode` `queued` | `steering` | `immediate` and `input_kind` `content` | `control` | `interaction_response` | `config_change` (`:113-145`).
2. **Publish.** Every execution mutation recomputes the agent's "execution head" (`agent_execution_state`) and upserts or deletes its row in `agent_wakeups` in the same transaction (`internal/storage/internal/agentexecution/queries/publication.sql:1-40`). A wakeup is only published when no runtime lock exists. The next action is computed by a pure function, `SelectNext` (`internal/storage/internal/agentexecution/selection.go:14-62`): run runnable tools → else model call → else admit steering/queued input → else idle.
3. **Claim.** Worker goroutines loop (`internal/harness/worker/worker.go:161 claimLoop`) calling `ClaimNextAgentWork` (`internal/storage/executionstore/agent_inputs_store.go:98`), which runs `ClaimNextAgentWakeup` (`internal/storage/queries/agent_inputs.sql:1-23`: `ORDER BY ready_at … FOR UPDATE OF agent SKIP LOCKED LIMIT 1`, excluding agents with a runtime lock) and creates an `agent_runtime_locks` row (`migrations/000004…:497-511`, `UNIQUE(agent_id)`, `lease_expires_at`). Idle backoff 50ms→1s (`worker.go:83-85`). Lease default 90s (`internal/executionpolicy/policy.go:12`), renewed at ~2/3 of the lease (`worker.go:608-617`).
4. **Model step.** `executeWork` (`worker.go:388`) dispatches `AgentWorkModel` to `AgentExecutor.ExecuteModelWork` (`internal/harness/kernel/agent_executor.go:39`). `executeModelStep` (`agent_executor_context.go:47`) creates or claims a `model_call_contexts` row (`migrations/000005…:3`, states `started|succeeded|failed|canceled`, `recovery_kind retry|compact`), snapshots the agent config at the input watermark, initializes MCP connections, resolves the model, builds context from the event log, then calls `client.Respond` (`agent_executor_context.go:282`). Text deltas stream through `harnessStreamSink` to Redis (`agent_executor_stream.go:20-320`), first attempt only.
5. **Record output.** `finishModelResponse` (`agent_executor_context.go:327`) stores a `model_outputs` row + `agent_events(model_output)`; if there are tool calls, `recordToolCallSourceEvent` (`agent_executor.go:84-96`, `agent_executor_response.go:16`) inserts `tool_calls` rows. Commit; the worker releases the runtime lock (`worker.go:344`); publication makes the agent claimable again.
6. **Tool step.** Next claim yields `AgentWorkTool`; `executeToolWork` (`agent_executor_tool_work.go:28-128`) loops `NextRunnableToolCall`, resolves permission (`awaiting_authorization` → `awaiting_permission` or `ready`), and calls `DispatchRecordedToolCall` for platform-managed types (`built_in`, `mcp`; `internal/toolcatalog/catalog.go:45`). Results are `DispatchCompleted` (in-transaction or synchronous tools) or `DispatchDeferred` (machine commands, custom tools).
7. **Deferred tool result.** For `run_command`, a `processes` row is created in the transaction (`internal/harness/tools/process_tools.go:84-166`); the daemon runs it and reports back; the API's report handler completes the process and writes `tool_call_results` + `agent_events(tool_result)` (`internal/storage/internal/agentexecution/commands_processes.go:51 CompleteProcess`, `:262 completeExternalTool`). This republishes the wakeup.
8. **Continue.** `SelectNext` now selects `ModelWorkContinue` with the source output (`kernel/agent_executor.go:136-141` validation). Loop to step 4 until the model returns no tool calls; the turn ends.

### Durability and crash behaviour

- **Mechanism:** DB state machine with leases. Tool-call states and transitions are enforced by triggers: `awaiting_authorization, awaiting_permission, ready, running, waiting, completed` (`migrations/000005…:882`, transitions `:988-991`). `agent_events` is append-only, enforced by trigger `agent_events_immutable` (`migrations/000004…:73-89`).
- **Worker crash:** lease expires (≤90s), `maintenance` reaps the lock (`internal/maintenance/core_jobs.go:21`), another worker claims. A worker that lost its lease cannot commit (lock id checked in every mutation). A cut-off model call is retried from saved state (`ModelWorkResume`, `agent_executor.go:53-74`); partial output is discarded.
- **Planned shutdown:** stops claiming, gives in-flight work `OMNARA_WORKER_DRAIN_TIMEOUT` (20s), then cancels (`cmd/worker/main.go:479-487`).
- **Tools:** commands are offered once and never re-run; MCP/web/integration calls interrupted mid-flight are reported as "outcome unknown"; custom tools wait in Postgres (`docs/agents/failure-handling.mdx`). Model retries: up to 8 with backoff (`internal/modelretry`).
- **Cancel:** API publishes a `WorkerControl` cancel to `worker:<process id>` on Redis; the worker cancels the matching runtime context (`worker.go:430-452`).

---

## 3. Machines and machine pools

**Abstraction:** a machine is a row in `machines` (`migrations/000003_execution_resources.sql:83`) with `source_kind` `byo` | `pool`, a `lifecycle_state` and a `connection_state` (`docs/machines/overview.mdx`). Agents hold machines via `agent_machine_bindings` (`migrations/000003…:305`) that carry per-agent `cwd` and env. Machines and pools are org-level; projects get them through `project_machine_grants` / `project_machine_pool_grants` (`:222`, `:268`). An agent config names granted machines/pools in `machine_sources`; tools address a machine by public id `mch_…`. Several agents can share one machine.

**BYO:** create a machine + daemon token via API/CLI; run the returned install command on the host; it installs `omnarad` under `~/.omnarad` as a launchd/systemd user service (`internal/omnarad/service_launchd.go`, `service_systemd.go`). Release of a BYO binding only detaches.

**Pools:** a `machine_pools` row (`migrations/000003…:5`) names a provider, a provider-credential secret, size defaults/limits, provider options (image/template/snapshot), `default_cwd`, env, and `delete_after_idle_minutes` (`default-machine-pools-example.yaml`). Machines are created at launch (`initial_num_machines`) or by the `create_machine` tool.

### Providers (verified)

`internal/machinepool/catalog.go:30-45` registers exactly: agent37, arker, blaxel, boxd, createos, daytona, e2b, freestyle, modal, superserve, tenki, unikraft (each 1.3k–3.8k lines under `internal/machinepool/providers/<name>/`). A search for docker/podman/kubernetes/k8s/firecracker/local providers returns nothing. `examples/unikraft-machine/` is just an Alpine image with `omnarad` at `/usr/local/bin/omnarad` (`Dockerfile`, `Kraftfile`).

### Provider interface (`internal/machinepool/providers/provider.go:71-131`)

```go
type Provider interface {
    MachineDeleter                               // DeleteMachine(ctx, installationID, machineID, cfg, resourceID)
    ProvisioningTimeout() time.Duration
    PrepareProvisioning(ctx, cfg) (MachineResourceFacts, error)
    ValidateMachineConfig(cfg, env map[string]string) error
    ProvisionMachine(ctx, installationID, machineID, cfg, machineToken string, machineEnv map[string]string, firstAttempt bool) (ProvisionMachineResult, error)
    InspectMachine(ctx, installationID, machineID, cfg, resourceID) (string, bool, error)
    CheckConnection(ctx, cfg) error
}
type Definition interface { ResourcePolicy(); NewProvider(json.RawMessage, RuntimeConfig) (Provider, error); ResolveMachineProviderOptions(...); ValidatePool(...); ValidateMachineProvisioning(...); BuildMachineProvisioningIntent(...) }
```

Optional capabilities: `MachineWaker` (`:54`) for suspend/resume, `RuntimeProviderDefinition` for runtime protection (`catalog.go:72-75`). Contract notes: provisioning must be idempotent by deterministic allocation name `omnara-mch-…` (`MachineAllocationName`, `provider.go:133`).

### Lifecycle (verified)

- **Provision:** `Manager.ProvisionMachine` (`internal/machinepool/manager.go:111-270`): claim row → `PrepareProvisioning` → admission (limits/credits) → resolve env (including secrets) → `BeginPoolMachineProviderProvisioning` mints a daemon token → `provider.ProvisionMachine(…, machineToken, machineEnv, …)`. Launch-time provisioning runs in a goroutine from the API (`manager.go:83-109`); `maintenance` reconciles the rest (`ReconcileProvisioning`, `:409`).
- **Boot:** the sandbox gets env `OMNARA_MACHINE_TOKEN`, `OMNARA_INSTALLER_URL=<public>/install/omnarad.sh` (`providers/managed_daemon_launcher.go:35-69`) and runs `managed_daemon_launcher.sh`, which curls the installer from the control plane, installs, and `exec omnarad start --no-service`. **The sandbox must be able to reach the control plane's public URL.**
- **Wake:** `Manager.WakeMachine` (`manager.go:348`) if the provider supports it; tools call it when a machine is asleep (`process_tools.go:229-242`).
- **Reuse:** a pool machine keeps files, packages and processes across turns (and across provider suspend/resume) for the binding's life (`docs/machines/pools.mdx:41`).
- **Teardown:** releasing a pool binding, `delete_machine`, archive, config change, pool delete, idle timeout, or out of credits → `ReconcileCleanup` / `ReconcileIdleDeletion` (`manager.go:426-470`). Replacements start from the image again.

### Isolation and network controls

- **Verified:** Omnara itself adds **no isolation on the machine**: `omnarad` runs commands as its own user with `Setpgid`/`Setsid` process groups (`internal/machinedaemon/process_control_unix.go:46`, `runner_detach_unix.go:11`). Isolation is whatever the vendor sandbox or BYO host gives.
- **Verified:** no Omnara egress policy. Network allowlists appear only as vendor-side options (e.g. boxd `EgressAllow` in its protobuf; allowlists of images/templates/regions in `providers/*/definition.go`).
- Control-plane-side hardening exists for outbound calls (SSRF guard `internal/ssrf`, `internal/outboundhttp`), not for machines.

---

## 4. `omnarad`

Two layers:

- `internal/omnarad` (4.2k LOC): CLI (`install|start|stop|restart|status|uninstall`, plus hidden `__omnara_process_runner`, `__omnara_file_transfer`, `__omnara_git_credential`, `__omnara_supervise`, `run-service`; `internal/omnarad/command.go:30-63`), service install (launchd/systemd), a restart supervisor with an update hand-off exit code 75 (`command.go:24-27`, `supervisor.go:99-276`), and self-update.
- `internal/machinedaemon` (16.6k LOC): the actual runtime client.

### Connection (verified)

- Direction: **outbound only** from machine to control plane.
- Auth: `Authorization: Bearer <daemon token>` (`internal/machinedaemon/client_http.go:72`). Daemon tokens are `omnara_daemon_v1_<43 base62>_<6 checksum>` (`internal/bearertoken/token.go:23-31`), revocable via `/orgs/{org}/machines/{m}/daemon-tokens/{t}/revoke`.
- Sequence (`internal/machinedaemon/client.go:55-170`): `POST /api/v1/daemon/bootstrap` (identity check: installation id and machine id must match config, `:396-434`) → `POST /daemon/runtimes` (register a daemon runtime) → `GET /daemon/runtimes/{id}/socket` WebSocket (`internal/httpapi/daemon_socket_route.go:78-222`, library `github.com/coder/websocket`). On disconnect it reconciles and reconnects with backoff; on revoked auth or machine deletion it shuts down and tears down local state (`client.go:150-160`, `local_teardown.go`).
- Presence: each socket registers presence in Redis keyed by machine/runtime; the API replica that holds the socket subscribes to `daemon replica wakeup`/`inbox` channels (`internal/notifications/redis_bus.go:31-126`, `presence.go`). Other replicas reach a daemon by publishing to that replica's channel.

### Daemon WebSocket protocol (`internal/daemonprotocol/protocol.go:19-35`)

Message types: `heartbeat`/`heartbeat_ack`, `process_offer` → `process_accept` → `process_accept_ack`, `process_terminate`, `action_offer` → `action_accept` → `action_accept_ack`, `report`/`report_ack` (ack status `committed | cleanup_only | permanent_reject | transient_error`), `error`, `runtime_ended`, `skill_offer`/`skill_report`. Max message 1 MiB.

- `ProcessOffer` (`:359-370`): `execution_spec` (kind `shell` with command, shell selector, `io_mode` `pipe|pty`, or kind `file_transfer` to/from memory or artifact stores; `internal/processcmd/execution.go:16-34`, `processcmd.go:29`, `file_transfer.go:18-41`), `cwd`, `env` (secrets already resolved), `timeout_seconds`, `wait_ms`, `output_bytes`, output-wait patterns, `git_credentials` flag.
- `ActionOffer` (`:421-427`): on a running process, kinds `write` (stdin/PTY bytes), `read` (output from a cursor), `interrupt`, `terminate`, `watch` (regex on output) (`internal/processaction/processaction.go:46-50`).
- `ReportedEvent` (`:469-483`): process/action state, exit code/signal, result JSON, timestamps, sequence.
- Side HTTP endpoints for the daemon: `/daemon/processes/{id}/file` (file up/download, 10 MiB up, 48 MiB down, digest header, `protocol.go:42-45`), `/daemon/processes/{id}/git-credentials` (a per-process git credential helper served over a local socket, `internal/machinedaemon/git_credentials.go`), `/daemon/skills/{id}/archive` (skill sync), `/daemon/runtimes/{id}/sleep`, `/end`, `/daemon/failures` (from `api/openapi/openapi.yaml`).
- **Not present:** port forwarding, interactive terminal attach for humans, generic file read/write RPC (file edits go through `run_command` or storage transfer tools).

### Machine-side runtime

Each accepted command runs under its own detached runner subprocess (`omnarad __omnara_process_runner`, `Setsid`), so commands survive daemon restarts and updates (`internal/machinedaemon/runner_subprocess.go`, `runner_server.go` 1.9k LOC). Output goes to local files (`output_file.go`); local state is SQLite (`internal/machinedaemon/statedb`, `modernc.org/sqlite`, its own sqlc config), with a durable report outbox (`report_outbox.go`) and reconciliation on reconnect (`reconciliation.go`, 1.3k LOC).

### Install and update

- Installer: `internal/httpapi/omnarad.sh.tmpl` (470 lines) served at `/install/omnarad.sh` (`omnarad_install.go`). It fetches a per-platform manifest `<release_url>/<os>-<arch>.txt` (`:165-175`), parses `version`, artifact URL and `sha256` (`:264-…`), downloads and checks the hash.
- Releases: `tools/omnarad-release/main.go` builds artifacts, writes manifests, and promotes them to a mutable GitHub release tag `omnarad-stable` (`:293-380`). Default `OMNARA_DAEMON_RELEASE_URL=https://github.com/omnara-ai/omnara/releases/download/omnarad-stable` (`compose.yaml`).
- Self-update: daemon polls the manifest recorded at install (`internal/omnarad/update.go:310-392`), downloads, replaces its binary and restarts through the supervisor.
- **Inference / risk:** integrity is SHA-256 from a mutable manifest on the same origin; no signature verification was found. A self-hosted fork should host its own manifest URL.

---

## 5. Tool execution path

| Tool kind | Where it executes | Path |
|---|---|---|
| `run_command`, `read_process`, `write_process`, `watch_process`, `stop_process`, `list_processes` | **On the machine** via `omnarad` | Worker tx inserts `processes`/`process_actions` → post-commit Redis wakeup to the API replica holding the daemon socket (`internal/httpapi/daemon_socket_hub.go:226-256`) → `drainWork` lists offers (`daemon_socket_reports.go:178-260`; offers built in `internal/storage/executionstore/process_actions_store.go:219-289`) → WebSocket `process_offer` → daemon accepts, runs → `report` → `handleReport` (`daemon_socket_reports.go:99`) → `CompleteProcess` writes the tool result. `run_command` waits up to `wait_ms` (default 5s, max 30s); longer commands keep running and a later message wakes the agent (`internal/toolcatalog/catalog.go:50-55`). |
| `storage_upload`, `storage_download` | Machine ↔ control plane | `file_transfer` process kind executed by `omnarad __omnara_file_transfer` (`internal/omnarad/command.go:236-252`, `file_transfer.go`). |
| `storage_read/write/list/search` | **Worker** | Memory filesystem + blob store; search/scripted edits run in the Landlock/seccomp `omnara-sandbox` helper. |
| `web_search`, `web_fetch` | Worker | Exa API; HTML fetch with SSRF guard (`internal/webaccess`). |
| MCP tools | **Worker (server side)** | `internal/mcp` client, HTTP (JSON or SSE responses; `internal/mcp/client.go:27-28,443,614`). No stdio MCP on the machine. Initialization per model step (`kernel/agent_executor_mcp.go`). OAuth tokens stored as secrets. |
| Custom tools (`type: custom`) | **Your system** | Not webhooks: the call sits in `tool_calls` in `ready`; your worker polls `GET /tool-calls?state=ready` and posts `POST /tool-calls/{id}/result`; first result wins (`docs/tools/custom.mdx`). Event webhooks (`internal/eventwebhook`, `migrations/000041_event_webhooks.sql`) can notify you instead of polling. |
| Subagents, `ask_question`, machine tools, integration tools | Worker, in-transaction | `subagent_tools.go`, `interaction_tools.go`, `machine_tools.go`, `slack_tools.go` etc. |
| Browser | **No built-in tool.** Pool images ship Playwright; agents drive it through `run_command` (`docs/machines/pools.mdx:30`, `examples/browser-agent`). |
| Skills | Prompt-side `skill` tool plus `skill_offer` sync of skill archives to the machine (`internal/machinedaemon/skillsync`). |

**Secrets:** stored encrypted (envelope keys `OMNARA_SECRET_ENCRYPTION_KEYS`, `internal/secrets`, `internal/storage/secretstore`). Machines/pools/bindings reference `secret_env` by `sec_…` id (`docs/machines/connect.mdx:51`). The API decrypts them **when it builds each process offer** (`process_actions_store.go:277`) and sends plaintext env over the WebSocket; for pool machines they are also passed to the vendor at creation (`manager.go:178-200`). Git credentials are served per process by a local credential helper instead of env (`git_credentials.go`).
**Verified gap:** the model never sees the secret value in its prompt, but **nothing redacts secrets from command output**; a command that prints `$TOKEN` puts it into the event log and the model context (no redaction code in `internal/processresult` or `output_file.go`).

---

## 6. Events

### Storage

- `agent_events` (`migrations/000004…:4-70`): `id uuidv7`, `agent_id`, `turn_id`, `sequence bigint` with `UNIQUE(agent_id, sequence)`, `event_kind` in `agent_input | model_output | tool_result | context_checkpoint`, exactly one FK to the payload row (`agent_input_id`, `model_output_id`, `tool_call_result_id`, `context_checkpoint_id`), idempotency key, `is_opening_event`. Immutable by trigger (`:73-89`). Payloads live in typed tables (`model_outputs`, `tool_call_results`, `content_blocks`, `artifacts`).
- Ordering: a per-agent monotonic `sequence`. Turns in `agent_turns` (`:416`).
- Queries: `internal/storage/queries/events.sql`, read path `ListAgentEventsForRead`.

### Streaming

- SSE endpoint `StreamEvents` (`internal/httpapi/agent_runtime_routes.go:615-694`). Resume with `after_sequence` query or the standard `Last-Event-ID` header; `stream_deltas=true` opts into live token deltas.
- Implementation (`streamAgentEvents`, `:696-928`): subscribe to Redis channels for (a) agent event wakeups, (b) tool-call updates, (c) stream deltas; then loop: read up to 100 events after the cursor from **Postgres**, write each as an SSE frame named by `event_kind` with `id: <sequence>`, advance the cursor; when caught up, wait for a wakeup, writing non-durable `tool_call_update` and `model_output_delta` frames as they arrive, plus heartbeats.
- Fan-out: **Redis pub/sub as a doorbell, Postgres as the source of truth.** Wakeups are published post-commit (`storage.WithPostCommitPublisher`, `internal/storage/store.go:39-52`; `internal/notifications/routed_publisher.go`). A reconciler re-checks every 10s in case a notification was lost (`internal/httpapi/agent_event_reconciler.go:17`).
- Replay semantics: durable events replay exactly from any sequence. Deltas and tool-call lifecycle updates are **not** replayed; after reconnect clients re-read `GET /tool-calls` (`docs/agents/failure-handling.mdx`). Webhooks deliver the same events with `Webhook-Id` for dedup.

---

## 7. Human-in-the-loop

- Permission modes per tool (`always_allow`, `always_ask`, …; `internal/toolpermission`, `internal/harness/tools/permission_modes.go`, `approvals.go`). Questions via the `ask_question` tool.
- Both are rows in `agent_interactions` (`migrations/000005…:1539-1560`, `interaction_kind permission|question`, `state open|resolved|canceled`), always attached to a `tool_calls` row. The tool call sits in `awaiting_permission` (or `waiting` for questions); `SelectNext` finds no runnable work, so **no wakeup is published and no worker is held**.
- Resolution is an `agent_inputs` row with `input_kind='interaction_response'`, `delivery_mode='immediate'`, `target_interaction_id` (`migrations/000004…:136-142`). It moves the tool call to `ready` (approve) or `completed` (deny), republishes the wakeup, and a worker continues. First writer wins; duplicates are idempotent, conflicting answers get 409 (`docs/events/interactions.mdx:75`).
- Cancelation: new input with `cancel_open_interactions`, stop, or archive cancels open interactions.

---

## 8. State and persistence

| What | Where |
|---|---|
| Orgs, users, projects, agents, configs (compiled + hash), models, machines, pools, grants, secrets (encrypted), events, turns, model contexts/outputs, tool calls/results, processes, interactions, integrations, cron triggers, webhooks | **Postgres** (50 migrations, ~7.8k lines SQL) |
| Artifacts, attachments, large tool outputs | S3-compatible blob store (`internal/blobstore`, `internal/storage/artifactstore`) |
| Memory stores ("files the agent remembers") | Shared POSIX filesystem `OMNARA_MEMORY_DIR` (`internal/storage/memorystore`) |
| Notifications, presence, rate limits | Redis (ephemeral) |
| Agent workspace (repo checkout, installed packages, running processes) | **The machine's own disk**, persisting for the life of the machine/binding; lost when a pool machine is deleted |
| Daemon local state | SQLite under `~/.omnarad` |

- **"Stop current work"** = a `control` input `cancel_current` (`migrations/000004…:115`), which cancels the running claim via worker control and cancels open interactions; the agent stays `active` and accepts new input.
- **Archive** = `agents.state='archived'`, releases all machine bindings (pool machines get deleted).
- **Resume** = there is no separate resume: an agent is an event log; the next input simply creates a new turn. Idle agents can be auto-archived (`maintenance/machine_jobs.go:175`).
- Context across turns is rebuilt from the event log each model call, with automatic compaction checkpoints (`internal/compaction`, `context_checkpoints` table).

---

## 9. Model access

- No vendor SDKs. Hand-written clients for three API shapes: `anthropic-messages`, `openai-chat-completions`, `openai-responses` (`internal/modelprotocol`), with variants `default`, `openrouter`, `bedrock` (SigV4, `internal/sigv4`). Code in `internal/model/{anthropicmessages,openaichatcompletions,openairesponses}`; streaming over SSE (`internal/model/route/sse.go:82-99`).
- Interface (`internal/model/model.go:41-48`): `Client{ Prepare(ctx, PrepareInput) (PreparedRequest, error); Respond(ctx, Request) (Response, error); Capabilities(); APIFormat(); … }` and `Resolver.Resolve(ctx, Selection)` (`:156`). Provider configs + configured models + revisions + project grants in Postgres (`migrations/000002_agents.sql:5-175`).
- Any OpenAI-compatible endpoint works (headers configurable, `000046_model_provider_headers.sql`), so a watsonx / LiteLLM gateway could be wired as a provider.
- **External harness support: none (verified).** A repo-wide search for `acp`, "agent client protocol", `claude code`, `codex`, `external agent`, `agent runner` finds only README marketing comparisons and docs saying vendor sandboxes have Claude Code preinstalled. The README positions Omnara's own loop as the product ("Agent loop: Omnara's, works with any model", `README.md:292`).

---

## 10. Multi-tenancy and auth at runtime

- Principals: `user`, `org_api_key`, `machine_daemon` (`internal/authz`). Org roles owner/admin/member; project roles admin/developer/operator/viewer mapped to actions like `agent.operate`, `machine.manage` (`internal/authz/*.go`).
- Tokens: personal access, organization API key, daemon, OAuth access, all prefixed `omnara_<kind>_v1_…` (`internal/bearertoken/token.go:26-29`). OIDC SSO (`000044_oidc.sql`), device OAuth for the CLI.
- Scoping is enforced in SQL: nearly every query is keyed by `project_id`/`org_id`; sqlc vet rules force `deleted_at` filters (`sqlc.yaml` rules). Daemon calls are scoped to `(org, machine, daemon runtime, token)` and checked on every socket (`daemon_socket_route.go:38-52`, `DaemonRuntimeAuthority`).
- Machine credentials: one daemon token per machine; pool machines get a token minted at provisioning time ("machine lifecycle bootstrap", `manager.go:197-200`) and passed via env.
- Resource limits and credits ("managed work admission") per org (`000019_org_resource_limit_overrides.sql`, `ErrManagedWorkAdmissionDenied`). API rate limits in Redis (`internal/httpapi/api_rate_limit.go`).

---

## 11. Extensibility seams, size, coupling, tests, codegen

### Seams a fork would use

| To add | Implement | Register |
|---|---|---|
| A new machine backend (e.g. Podman, Kubernetes, IBM Cloud VPC/Code Engine) | `providers.Definition` + `providers.Provider` (+ optional `MachineWaker`) | `internal/machinepool/catalog.go:30-45` and constant in `providers/provider.go:17-30`; frontend pool dialog; OpenAPI enum. The image must contain `omnarad` (seed `/usr/local/bin/omnarad`) and reach the public URL. |
| A new model API | `model.Client` + resolver mapping | `internal/modelprovider`, `internal/modelprotocol` |
| A new built-in tool | Tool implementation + registry entry | `internal/harness/tools/registry.go`, `internal/toolcatalog` (`ValidateToolImplementationRegistry` at worker start, `cmd/worker/main.go:63`) |
| **A new agent runner (external CLI)** | **No seam exists.** `AgentWorkExecutor` (`internal/harness/worker`) has only `ExecuteModelWork` / `ExecuteToolWork`, and the storage layer's state machine is model-call shaped. |

### Size (non-test Go, `wc -l`)

- Total Go non-test ≈ **312k** lines, of which ≈ **106k generated** (oapi-codegen `internal/httpapi/openapi/api.gen.go` 60k; sqlc `dbsqlc`/`executiondb` ≈ 40k; protobuf). Hand-written ≈ **206k**. Tests ≈ **360k** lines in 953 test files (358 are `*integration_test.go`).
- Biggest hand-written areas: `internal/storage` (106k incl. ~40k generated; `executionstore` 33k, `agentexecution` + queries), `internal/httpapi` (90k incl. 60k generated), `internal/machinepool` (17.9k; providers 15.8k), `internal/machinedaemon` (16.6k), `internal/integration` (15k), `internal/harness` (12.8k), `internal/model` (9.8k).
- SQL: ~13k lines of sqlc queries across `internal/storage/queries`, `internal/storage/internal/agentexecution/queries`, `internal/machinedaemon/statedb/queries`; 7.8k lines of migrations.
- Frontend: ~140k lines TS/TSX (`frontend/apps/web`, `frontend/packages/{cli,react,sdk}`).

### Coupling (inference from reading)

The storage layer is the center of gravity. Business rules live partly in SQL triggers and CHECK constraints, partly in `agentexecution` (locking units, `SelectNext`, publication). `harness/kernel` depends directly on `*storage.Store`. The daemon protocol and machine-pool code are comparatively well isolated.

### Tests

Heavy integration testing against real Postgres and Redis (`internal/testutil/integrationdb`, `integrationredis`), end-to-end service tests including Docker-run daemons and crash scenarios (`internal/e2e/service_e2e_*`), race tests for the daemon, live-provider tests behind tags (`Makefile:85-150`). A custom linter `tools/omnaralint`.

### Code generation

`make sqlc-generate` (`sqlc.yaml`, with vet rules), `make openapi-generate` (oapi-codegen from `api/openapi/openapi.yaml`, 17.5k lines; also generates the agent-config JSON Schema, `tools/config-schema`), web client generation, goose migrations with compatibility checks (`Makefile:152-260`).

---

## 12. Local deployment state (observed 2026-11-13, read-only)

- Podman machine `podman-machine-default` (applehv, 6 CPU, 3.7 GiB) is running.
- Compose project `omnara` (network `omnara-control-plane`): `omnara-api-1`, `omnara-worker-1`, `omnara-maintenance-1`, `omnara-web-1`, `omnara-gateway-1` are **Up 7 days** (created 2026-11-06); `omnara-migrate-1` exited 0. Images are the **published `ghcr.io/omnara-ai/*:latest`**, not local builds (so it was started with `-f compose.yaml`, not the override). Gateway publishes `0.0.0.0:8000->8080`.
- **`postgres`, `redis` and `rustfs` containers do not exist.** Volumes `omnara_postgres18-data`, `omnara_rustfs-data`, `omnara_memory-data` still exist. Worker logs show continuous `pgconn.ConnectError`; API logs show `POST /api/v1/daemon/bootstrap` returning **503**. `GET http://localhost:8000/healthz` returns 200 (liveness only) and `/` returns 200 (static SPA).
  - Inference: the infra services were removed by a `podman compose down` run without `--profile app` (which removes only the non-profiled services). Data is probably intact in the volumes; `podman compose -f compose.yaml --profile app up -d` would likely recreate them. I did not change anything.
- A BYO **`omnarad` is running on the Mac host** (`/Users/adamshedivy/.omnarad/bin/omnarad run-service`, since Nov 6), with state in `~/.omnarad/` and CLI config in `~/.config/omnara/config.json` (not read). It is the client hitting `/daemon/bootstrap`.

---

## Diagram: components and one agent turn

```
                       +-------------------- control plane (compose) --------------------+
 Browser/SDK/CLI       |                                                                  |
   | HTTPS + SSE       |   gateway (nginx :8000)                                          |
   +------------------>|     |-- /api,/mcp,/install --> api ----+---------+               |
                       |     '-- /*  ---------------> web       |         |               |
                       |                                        v         v               |
                       |   worker xN  <---- Postgres (events, state, wakeups, locks)      |
                       |     |  ^     <---- Redis pub/sub (wakeups, deltas, control)      |
                       |     |  |           S3 (rustfs)  +  shared memory FS            |
                       |   maintenance (lease reaper, pool reconcile, idle delete)        |
                       +-----|--|--------------------------------------^------------------+
             model API  <----'  '--> MCP servers, web search            | WSS + HTTPS (dial-out,
             (Anthropic/OpenAI/                                        | Bearer daemon token)
              OpenRouter/Bedrock)                                      |
                                       machine: omnarad --> runner --> sh -c "<command>"
                                       (BYO host, or vendor sandbox provisioned by pool manager)

 One turn:
  1 client POST input ----------> api: INSERT agent_inputs; publish head + agent_wakeups (1 tx)
  2 worker: ClaimNextAgentWakeup (SKIP LOCKED) + INSERT agent_runtime_locks (lease 90s)
  3 worker: build context from agent_events -> model.Respond() --(deltas)--> Redis --> SSE
  4 worker: INSERT model_outputs, tool_calls, agent_events(model_output); release lock (1 tx)
  5 worker: claim again -> tool work -> INSERT processes(queued) -> post-commit Redis wakeup
  6 api (replica holding daemon socket): process_offer --WSS--> omnarad; accept; run
  7 omnarad: report(exit, output) --WSS--> api: CompleteProcess -> tool_call_results,
             agent_events(tool_result), publish wakeup (1 tx)
  8 worker: claim -> "continue" model work -> step 3 ... until no tool calls -> turn ends
  * SSE: api reads agent_events after cursor from Postgres; Redis only rings the doorbell.
  * Approval: tool_call awaiting_permission -> no wakeup -> interaction_response input -> ready.
```

---

## Assessment

### (a) Ideas worth copying

1. **Agent = durable event log in the control plane; machine = disposable executor.** Disconnecting or deleting a machine does not kill the agent (`docs/machines/overview.mdx`). For Bob OS this means the session history, approvals and outputs survive sandbox loss.
2. **Postgres as queue + state machine with leases.** `agent_wakeups` + `FOR UPDATE SKIP LOCKED` + `agent_runtime_locks` with fencing by lock id, a pure `SelectNext` scheduler, and "one step per claim" give crash safety without Temporal or a broker. Small infrastructure footprint (Postgres + Redis + S3).
3. **Immutable, sequenced event log with typed payload tables**, and SSE that reads from Postgres with Redis only as a doorbell, plus a periodic reconciler. Resume by `Last-Event-ID` is trivially correct.
4. **Outbound-only daemon with offer/accept/report and acks.** No inbound ports, works for BYO and every vendor sandbox, survives reconnects (daemon-side SQLite outbox, reconciliation), commands survive daemon restarts (detached runners). This is the strongest reusable piece for Bob OS.
5. **Small provider interface for sandboxes** with idempotent, deterministic naming and a reconciler in a separate maintenance process.
6. **HITL as data**: interactions are rows tied to tool calls, resolved by an input; nothing holds a worker while waiting; first-writer-wins.
7. **Secrets by reference** (`sec_…`), resolved late, plus a per-process git credential helper instead of tokens in env.
8. **Custom tools as client-executed, poll-and-post calls** — durable, no inbound access.

### (b) What changes if "the agent" is Bob Shell (ACP) inside the sandbox

In Omnara the model call is the unit of work, owned by the worker. With Bob Shell, the loop (model calls, tool calls, file edits) happens inside the sandbox process, and the control plane only sees ACP session updates. Concretely:

1. **New work kind / runner.** `internal/harness/worker/worker.go:388-428` dispatches only `AgentWorkModel` and `AgentWorkTool`; `kernel.AgentExecutor` (`internal/harness/kernel/agent_executor.go:22-100`) is model-specific. You need an "agent session" work kind whose step is "deliver input to the Bob process and wait for the turn to end" — but that wait can be minutes to hours, so it cannot hold a 90s-lease claim per step the way a model call does. It must become a deferred, daemon-driven step like `run_command` (`DispatchDeferred`).
2. **Execution state machine.** `SelectNext` (`internal/storage/internal/agentexecution/selection.go:14-62`), `agent_execution_state`/publication (`queries/publication.sql`), `model_call_contexts` (`migrations/000005…:3-60`), and `model_outputs` all assume Omnara built the prompt and received a provider response (configured model revision, token accounting, compaction, provider replay policy). An ACP-driven agent has no Omnara-side context, no compaction, and different turn boundaries (`session/prompt` → `stopReason`).
3. **Event schema.** `agent_events.event_kind` is constrained to four kinds with exactly one payload FK (`migrations/000004…:17-55`, immutable). ACP `session/update` notifications (agent message chunks, tool_call / tool_call_update, plan, mode changes) need a new event kind and payload table, or a lossy mapping onto `model_output`/`tool_result` rows that were designed for provider responses.
4. **Daemon protocol.** `daemonprotocol` is process-oriented (`protocol.go:19-35`). You need a long-lived "session" process type with a bidirectional JSON-RPC stream: either (i) run Bob Shell as a `pty`/`pipe` process and relay ACP over `write_process`/`read_process` actions (works in principle, but polling-based, 1 MiB message cap, and every frame becomes a DB round trip), or (ii) add new message types (`session_open`, `session_frame`, `session_close`) plus a daemon-side ACP client. Affected: `internal/daemonprotocol/protocol.go`, `internal/machinedaemon/client_socket.go` (1.7k), `runner_server.go`, `internal/httpapi/daemon_socket*.go`, `internal/storage/executionstore/process_actions_store.go`.
5. **HITL mapping.** ACP `session/request_permission` must become an `agent_interactions` row, and the answer must flow back down the socket to the Bob process. Today interactions are created only by the worker for tool calls (`internal/harness/tools/approvals.go`, `interaction_tools.go`), and `agent_interactions.tool_call_id` is NOT NULL with an FK to `tool_calls`.
6. **Tools.** Bob Shell has its own tools (shell, file edit, MCP). Omnara's built-ins (`run_command`, storage, subagents, Slack, etc.) would only be reachable if exposed to Bob as an MCP server — Omnara already serves an MCP endpoint at `/mcp`, which could be the bridge. MCP configs would need to be passed to Bob on the machine instead of being called by the worker (`internal/harness/kernel/agent_executor_mcp.go`).
7. **Secrets and model credentials.** Bob needs IBM model credentials inside the sandbox; today model keys never leave the worker (`internal/modelprovider`). You would inject them via `secret_env` (already supported) and accept that they are visible to the agent's process.
8. **Unused parts.** Context building, compaction, model retry, provider clients, token cost accounting (`internal/modelcontext`, `internal/compaction`, `internal/model*`, ~17k LOC) become dead weight for Bob agents.
9. **Machine backend.** Add a Podman/Kubernetes (or IBM Cloud) provider for self-hosting (`internal/machinepool/catalog.go`, `providers/provider.go`). This part is straightforward.

### (c) Fork-and-adapt versus build-new-inspired-by

**Frank view: build new, inspired by Omnara, and consider lifting the daemon and machine-pool pieces.** Omnara is high-quality, heavily tested, and its runtime ideas map well to Bob OS. But its core value — a model-agnostic, server-side agent loop with exact durability guarantees — is the part Bob OS replaces. The parts Bob OS needs most (outbound daemon, session relay, sandbox provisioning, event log, approvals, SSE) are either reusable in isolation or simple enough to re-implement in a much smaller system.

**Fork-and-adapt — risks**
- The change cuts through the most complex and most constrained code: the `agentexecution` state machine, SQL triggers/CHECKs, and 360k lines of tests that encode model-loop invariants. Expect to fight the schema rather than extend it.
- Size: ~206k hand-written Go + 140k TS frontend. You would carry integrations (Slack, Discord, GitHub), credits/billing admission, 12 vendor providers and model clients you do not need.
- Upstream velocity: 50 migrations and an active changelog; a deep fork diverges immediately, so you lose upstream fixes.
- Go stack, Postgres 18 and a shared RWX filesystem are fixed choices; IBM-internal deployment (OpenShift) needs RWX storage and PG18.
- Upside: you get auth, orgs/projects, secrets, dashboard, CLI/SDK, webhooks, cron and HITL UI for free, and Apache 2.0 allows it.

**Build new, inspired by — risks**
- Re-deriving the hard parts (lease fencing, exactly-once tool offers, reconnect reconciliation, report outbox, SSE resume) is where most of Omnara's 16k-line daemon and 33k-line execution store came from. Underestimating this is the main risk.
- More work on the product shell (auth, tenancy, UI).
- Mitigation: copy the design, not the code — Postgres queue with `SKIP LOCKED` + leases, immutable sequenced events, SSE-from-DB with a pub/sub doorbell, interactions as rows, outbound daemon with offer/accept/report/ack. Optionally reuse `internal/daemonprotocol`, `internal/machinedaemon`, `internal/omnarad`, and the `machinepool/providers` interface as a starting point (Apache 2.0, comparatively loosely coupled to the rest), extending the protocol with an ACP session channel.

**Middle path worth evaluating (inference):** run Bob OS as its own control plane, and treat Omnara-style `omnarad` as the sandbox agent with an added "ACP session" process type. That keeps the best-engineered Omnara component while avoiding the model-loop core.
