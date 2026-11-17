# Bob OS MVP: contracts between the parts

> Owner: the orchestrator. Implementers do not change this file. If a contract is wrong or cannot be built, tell the orchestrator, who changes it and informs the other implementers.

The MVP has three parts with one writer each.

| Part | Folder | Language | Writer |
|---|---|---|---|
| Runtime | `runtime/`, `images/sandbox/` | Python | `runtime-dev` |
| Server | `server/`, `images/server/`, `e2e/` | Python | `server-dev` |
| CLI | `cli/`, `examples/` | TypeScript | `cli-dev` |

Shared rules: Agno is pinned to `agno==3.2.0`. Changes to Agno are patch files in `runtime/agno-patches/`, applied by `runtime/agno-patches/apply.sh <site-packages>`, which must fail loudly if a patch does not apply. Both images and every dev environment apply the same patches.

---

## 1. Topology (the deployment bundle)

Since 0.2 the topology is the deployment bundle of `docs/DISTRIBUTION.md` section 3: `deploy/compose.yaml`, started with `podman compose` or `docker compose` by an operator, or by `bobos local up` on a user's machine. The compose project name is the stack name (`COMPOSE_PROJECT_NAME`, default `bobos`), written `<stack>` below.

| Resource | Name | Notes |
|---|---|---|
| Network | `<stack>` | Server, Postgres and the migrate service. |
| Volumes | `<stack>-pgdata`, `<stack>-checkpoints` | Database, session checkpoints. The names are the ones `bobos up` used before 0.2, so a stack of 0.1 keeps its data. |
| Container | `<stack>-postgres` | `docker.io/library/postgres:17`, user and database `bobos`, not published to the host. Health check `pg_isready`. |
| One-shot | `migrate` | The server image, `bobos-admin migrate`. Runs after Postgres is healthy and exits. |
| Container | `<stack>-server` | Image `ghcr.io/bob-sandbox/bobos-server:<version>`. Starts after `migrate` succeeded. Published on `${BOBOS_BIND:-127.0.0.1}:${BOBOS_PORT:-7700}`. Mounts the engine socket (`BOBOS_ENGINE_SOCKET`) at `/var/run/docker.sock` with `label=disable`, and starts sandbox containers through it. Health check on `/v1/health`. |
| Image | `ghcr.io/bob-sandbox/bobos-sandbox:<version>` | The base image for sandboxes (the native sandbox). `deploy/compose.sandboxes.yaml` pulls it ahead of the first session. |
| Containers, volumes | `<stack>-sbx-*` | Sandboxes, created by the server (section 5). |
| Images | `<stack>-env-<name>:<hash>` | Environment images, built by the server on the sandbox image. |

The server's version and the sandbox image's label `org.opencontainers.image.version` must be equal. The server refuses another version, at start for the default image and before each turn for every image, unless `BOBOS_ALLOW_VERSION_MISMATCH=1`. An image without the label (an operator's own environment image) is allowed.

The server never creates or changes tables. At start it checks that the schema version in `bobos.schema_version` is the one it needs, and otherwise exits with a message that names `bobos-admin migrate`.

Server environment variables:

| Variable | Meaning |
|---|---|
| `BOBOS_DATABASE_URL` | Postgres URL. Or, as the bundle does: `BOBOS_DB_HOST` with `POSTGRES_PASSWORD` (or `POSTGRES_PASSWORD_FILE`), `POSTGRES_USER` and `POSTGRES_DB` (default `bobos`), `BOBOS_DB_PORT` (default 5432). |
| `BOBOS_API_TOKEN` or `BOBOS_API_TOKEN_FILE` | Bearer token that every API call must carry. Required. |
| `BOBOS_VAULT_KEY` or `BOBOS_VAULT_KEY_FILE` | Fernet key that encrypts secret values. Required. |
| `BOBOS_SANDBOX_IMAGE` | Default sandbox image. Default `ghcr.io/bob-sandbox/bobos-sandbox:<server version>` (`bobos-sandbox:<version>-agno` for the agno backend). |
| `BOBOS_SANDBOX_BACKEND` | `native` (default) or `agno`. |
| `BOBOS_PROJECT` | The stack name; else `COMPOSE_PROJECT_NAME`; else `bobos`. |
| `BOBOS_BIND`, `BOBOS_PORT` | Listen address of the server process (default `127.0.0.1:7700`; the image sets `0.0.0.0`). In `.env` of the bundle they choose the address on the host. |
| `BOBOS_ENGINE` | Engine CLI: `podman`, `podman-remote` or `docker`. Empty: the first that answers. |
| `BOBOS_FAKE_BOB` | `1`: sandboxes run fake Bob. |
| `BOBOS_ALLOW_VERSION_MISMATCH` | `1`: allow a sandbox image of another version. |
| `BOBOS_CHECKPOINT_DIR` | Where checkpoints are stored (`/var/lib/bobos/checkpoints`). |
| `DOCKER_HOST` / `CONTAINER_HOST` | The engine socket inside the server container. |

A missing or wrong setting stops the server at start with one message that lists every problem.

`bobos-admin` (section 4 of `docs/DISTRIBUTION.md`) is in the server image. The client's configuration (`~/.bobos/config.json`) is in section 5 of `docs/DISTRIBUTION.md`; it holds no vault key.

---

## 2. Compiled agent definition (server ↔ runtime)

The server compiles a manifest into this JSON. It is stored as the Agno component config of a `BobAgent`, and it is what the sandbox runtime receives. Plain JSON only. It must stay under 700 KB.

```json
{
  "name": "pr-reviewer",
  "description": "Reviews pull requests.",
  "instructions": "You are a pull request reviewer...",
  "groups": ["read", "execute", "mcp", "skill", "subagent"],
  "mode": null,
  "skills": ["review-checklist"],
  "subagents": ["test-runner"],
  "mcp_servers": {"github": {"url": "https://mcp.example.com/github", "headers": {"Authorization": "Bearer ${GITHUB_TOKEN}"}}},
  "hooks": {"PreToolUse": [{"matcher": "execute_command", "command": "./hooks/check-command.sh"}]},
  "approval": "ask",
  "max_turns": 50,
  "max_cost": 20,
  "secrets": ["GITHUB_TOKEN"],
  "files": {
    "skills/review-checklist/SKILL.md": "...",
    "agents/test-runner.md": "...",
    "rules/style.md": "...",
    "hooks/check-command.sh": "...",
    "modes.yaml": "..."
  }
}
```

Rules:

- `instructions` + `groups` define the agent's own Bob mode. The agent starts in it. If `mode` is set (a built-in mode or a slug from `modes.yaml`), the agent starts in that mode instead and `instructions` may be empty.
- `files` holds the agent folder as text, keyed by path relative to the agent folder. The runtime writes these where Bob reads them, **without touching the session's repository** (prefer Bob's user-level folder under `$HOME/.bob`; if Bob only reads a kind from the workspace, write it there and add it to `.git/info/exclude`). bob-agent-sdk keeps its state under `$HOME/.bob-agent-sdk/` and its hook entries in Bob's global settings, so it writes nothing to the workspace. Today only subagent files (`.bob/agents/<name>.md`) and the empty `.bob/plugins/` that Bob creates itself are in the workspace; a runtime rule (`$HOME/.bob/rules/bobos-workspace.md`) tells Bob they are not part of the repository, and they never appear in `changed_files` or `patch`.
- `skills` and `subagents` name entries in `files` (`skills/<name>/`, `agents/<name>.md`). `modes.yaml` uses Bob's `custom_modes.yaml` format. `rules/*.md` are always active.
- `hooks[*][*].command` paths starting with `./` are relative to the agent folder.
- `${NAME}` in `mcp_servers` values is replaced in the sandbox from the environment variable `NAME`.
- `secrets` lists the vault secret names that the agent needs as environment variables.
- `approval`: `ask` sends Bob's approval requests to a person through Agno's human-in-the-loop path. `auto` lets Bob decide by its own safety rules.

### Per-session input

The server passes session data to the runtime on each run in run metadata, key `bobos`:

```json
{"repository": {"url": "https://github.com/acme/shop-api", "ref": "main", "push": "branches"}, "budget": {"max_turns": 12, "max_cost": 3.5}}
```

`budget` is what the session has left of the agent's limits (`null` for no limit). The server owns the totals: it adds up the usage that each turn reports, and it ends a turn at once with reason `limit` when nothing is left. With a `budget`, the runtime uses it and ignores the totals on the session volume. Without one (a `BobAgent` used without the Bob OS server), the runtime counts the totals itself.

On the first turn of a session, if `repository` is set, the runtime clones it into `/workspace/repository` (any HTTPS git URL; no other scheme), checks out `ref` (default: the remote default branch), and creates the branch `bobos/<session-id-prefix>`. Bob works there. Without `repository`, Bob works in `/workspace`, which the runtime makes a git repository so that changes can be reported.

The sandbox never holds the git token. In the native backend, a firewalled turn of a session with a repository has a git proxy (`bobos_sandbox.gitproxy`) in its own helper container on the turn's network namespace, at `http://127.0.0.1:7801`, given to the turn as `BOBOS_GIT_PROXY`. The proxy gets `GIT_TOKEN` (and `GIT_USERNAME`, default `x-access-token`) from the vault, adds them upstream for the session repository only, and applies `push`. The runtime rewrites the repository URL to the proxy (`url.<proxy>/<host>/<path>.insteadOf=https://<host>/<path>`) in its own git commands and in Bob's `~/.gitconfig`, so the remote stays the real URL and Bob's plain `git push` works. `push` is the session's push rule: `branches` (the default: branches only, no deletes, never the start branch, which is `ref` when it is a branch, else the remote default branch), `session` (only `bobos/<session-id-prefix>`, no delete), `all` (what the token permits) or `off` (no push). A refused push gets a receive-pack report whose message starts with `Bob OS:`. For GitHub and GitHub Enterprise the proxy also serves `GET /api/info`, `GET /api/pulls`, `GET /api/pulls/<n>` and `POST /api/pulls` (the head must be a branch the push rule allows; not with `off`), which `bobos-pr` in the sandbox image uses. Without a proxy (the agno backend, network `none` or a named network) git has no credentials.

A run input that starts with `/bobos:push` is a control message: the runtime does not call Bob. It commits pending changes on the session branch and pushes the branch to `origin`. The run's content says what was pushed.

### Per-run output

When a turn ends, the runtime commits Bob's changes on the session branch (author `Bob OS <bobos@localhost>`) and puts this in the run metadata, key `bobos`:

```json
{
  "stop_reason": "end_turn",
  "usage": {"cost": 0.4, "total_cost": 1.2, "num_turns": 3, "duration_ms": 8100, "num_tool_calls": 2},
  "workspace": {
    "branch": "bobos/1a2b3c4d", "base_commit": "<sha>", "head_commit": "<sha>",
    "changed_files": [{"path": "src/a.py", "status": "M"}],
    "patch": "<git diff base..head, at most 256 KB>", "patch_truncated": false
  }
}
```

`stop_reason` is Bob's (`end_turn`, `cancelled`, `max_tokens`, `refusal`) or `max_turns` / `max_cost`.

Notes from the implementation (accepted by the orchestrator):

- Read the output with `bobos_agent.run_result(run)`. On the Agno-sandbox backend, Agno keeps the caller's metadata at the top level, so the output is not at `run.metadata["bobos"]`.
- `changed_files` and `patch` are cumulative from the session's base commit, not for one turn.
- The output may also carry `warnings`, and a push turn carries `pushed: true`.
- The branch is `bobos/` plus the first 8 letters or digits of the session id after any `xxx_` prefix.
- Repository URLs must use `https`: the git proxy sends `GIT_TOKEN` to that host, and it must never travel over plain `http` or the `git` protocol. The server refuses another scheme with a 422, and the runtime refuses it too. Only tests that serve a repository on a local `http` or `git://` server set `BOBOS_TEST_INSECURE_GIT=1` in the runtime's environment. A URL that contains credentials is refused.
- A stored `bob_plan` event carries its data in `metadata = {"name": "bob_plan", "entries": [...]}`. A live event has `.name` and `.entries`.
- `max_turns` and `max_cost` are limits for the whole session. The running totals are in session data under `bobos_usage: {num_turns, cost}`. When nothing is left, Bob is not started and the turn completes with `stop_reason` `max_turns` or `max_cost`.
- `patch` is always text. When the diff is not valid UTF-8, the output also carries `patch_base64` with the exact bytes. A truncated patch ends at a line boundary.
- Fake Bob keywords in the input: `APPROVAL` asks for approval first, `SLOW` runs about 30 seconds, `FAIL` fails the turn, `MANY` needs 3 model requests. `SUBAGENT` starts the subagent `helper` and reports its work as bob-agent-sdk reports a real subagent's (with `APPROVAL`, its tool call asks for approval too). `BOBOS_FAKE_COST` sets the price of each fake request.

The runtime streams Agno run events as the proof does: content chunks, tool call started and completed. It also emits Bob's plan as an Agno `CustomEvent` named `bob_plan` with `entries: [{content, status}]`, and the work of Bob's subagents as a `CustomEvent` named `bob_subagent` with `metadata: {"name": "bob_subagent", "event": {...}}`, where `event` is a turn event of `bobos_agent.turn` (`tool_call` or `tool_result` with `subagent`, `message`, or `subagent`). A subagent's tool call is not an Agno tool call of the run. The approval request of a subagent's tool call carries `native.subagent: {"name", "call_id"}`.

---

## 3. HTTP API (server ↔ CLI)

Base URL `http://127.0.0.1:7700`. Every request carries `Authorization: Bearer <BOBOS_API_TOKEN>`. JSON in and out. Errors are `{"error": {"code": "...", "message": "..."}}` with a fitting HTTP status. The Bob OS API lives under `/v1`. Of the standard AgentOS routes, only read-only ones are served on the same server: health, info, config, the agent and component reads, and the API docs. All other AgentOS routes answer 404, because they would go around `/v1` and its redaction. WebSocket connections are refused. The CLI uses only `/v1`.

### Console

The server serves the web console (`console/`, built into the server image) at `/console/` as static files. `GET` and `HEAD` of `/console` and `/console/*` need no token; a path that is not a file gets `index.html`. The console calls only `/v1` and the read-only AgentOS routes, with the bearer token. `bobos console` opens `<api_url>/console/#token=<token>`: the token is in the URL fragment, never in a query string.

### Health

`GET /v1/health` → `{"status": "ok", "version": "...", "sandbox_image": "...", "engine": "ok|error", "database": "ok|error"}`. No auth.

### Platform

Same token. None of these return a secret value or event content.

| Call | Result |
|---|---|
| `GET /v1/status` | `{"version", "sandbox_image", "sandbox_backend", "stack", "engine": "ok\|error", "database": "ok\|error", "sessions": {"running", "idle", "awaiting_approval"}, "sandboxes": {"running"}}`. Ended sessions are not counted; `idle` does not include `awaiting_approval`. `sandboxes.running` is the number of sessions with a running turn container (native), or with a live turn (agno). |
| `GET /v1/usage?days=30&agent=` | `{"days", "agent", "totals": {"sessions", "turns", "cost"}, "by_agent": [{"agent", "sessions", "turns", "cost"}], "by_day": [{"date", "sessions", "turns", "cost"}]}`. `days` 1 to 366 (default 30), counted in UTC days back from today, and `by_day` has every day of them. `sessions` counts sessions started in the window, `turns` counts `turn.completed` events in it, and `cost` sums their `usage.cost`. `by_agent` is ordered by cost. Deleted sessions are counted too. |
| `GET /v1/sandboxes` | `{"sandboxes": [{"session_id", "agent", "state", "started_at", "containers": [{"name", "state", "role", "turn"}]}]}`. One entry for each session with a live turn and for each session that still has sandbox containers. `state`: `running`, `awaiting_approval`, `leftover` (containers of an ended turn) or `unknown` (containers of no known session). `role`: `turn`, `infra` or `helper`. |
| `POST /v1/sandboxes/{session_id}/stop` | The session object. Interrupts the live turn (as `interrupt`), waits up to 60 s for it to end, and removes containers of the session that are left. The session becomes `idle` with reason `interrupted`. On an idle session it also clears a stale in-flight run (see below); the session keeps its state. 404 for an unknown session, 409 `no_sandbox` when it has no live turn, no stale run and no containers. |

### Agents

| Call | Body | Result |
|---|---|---|
| `POST /v1/agents/apply?dry_run=bool` | `{"manifest": {<the YAML header as JSON>}, "instructions": "<body>", "files": {"<path>": "<text>"}}` | `{"id", "version", "action": "create\|update\|unchanged", "changes": ["instructions", "skills", ...], "warnings": []}` |
| `GET /v1/agents` | | `{"agents": [{"id", "name", "description", "version", "updated_at", "archived"}]}` |
| `GET /v1/agents/{id}?version=n` | | `{"id", "name", "version", "definition": {<section 2>}, "created_at", "updated_at"}` |
| `GET /v1/agents/{id}/versions` | | `{"versions": [{"version", "created_at"}]}` |
| `POST /v1/agents/{id}/archive` | | `{"id", "archived": true}` |

The agent id is the manifest `name` (lowercase letters, digits, dashes). `apply` validates the manifest strictly: an unknown key is a 422 that names the key. A new version is created only when the compiled definition changes.

Manifest header keys: `name` (required), `description`, `groups`, `mode`, `skills` (paths), `subagents` (paths), `modes` (path to a modes file), `mcp_servers`, `hooks`, `approval` (`ask` default, or `auto`), `limits` (`max_turns`, `max_cost`), `secrets` (names). The CLI resolves the paths and sends the file contents in `files`; the server derives `skills` and `subagents` names from the paths.

### Environments

| Call | Body | Result |
|---|---|---|
| `POST /v1/environments/apply?dry_run=bool` | `{"name", "description"?, "image"?, "packages"?: {"apt": [], "pip": [], "npm": []}, "env"?: {"K": "V"}, "secrets"?: ["NAME"], "network"?: {"mode": "open\|restricted", "allow": ["host"]}}` | `{"name", "action", "changes", "image", "status": "ready\|building\|failed"}` |
| `GET /v1/environments` | | `{"environments": [...]}` |
| `GET /v1/environments/{name}` | | the environment, with `status` and `build_log` when it failed |
| `POST /v1/environments/{name}/rebuild` | | the environment, `status: building`. Builds its image again without the build cache, so packages are fetched anew. 409 `nothing_to_build` for an environment without `packages`, 409 `environment_archived` |
| `POST /v1/environments/{name}/archive` | | |

An environment named `default` always exists and uses `BOBOS_SANDBOX_IMAGE`. With `packages`, the server builds an image on top of the base image and the environment is `ready` when the build ends. `network.mode: restricted` is enforced by the native backend's firewall: TCP only, to the `allow` hosts and CIDRs on ports 80 and 443 (or the port of a `host:port` entry) and to Bob's hosts on 443 (docs/reference/environment.md). The agno backend stores it but does not enforce it, and the response carries a warning that says so.

### Secrets

| Call | Body | Result |
|---|---|---|
| `PUT /v1/secrets/{name}` | `{"value": "..."}` | `{"name", "updated_at"}` |
| `GET /v1/secrets` | | `{"secrets": [{"name", "updated_at"}]}` |
| `DELETE /v1/secrets/{name}` | | 204 |

Names match `[A-Z][A-Z0-9_]*`. Values are encrypted at rest and never returned. A value must be at least 8 characters and at most 64 KB: a shorter one is a 422 `invalid_value`, because every stored value is replaced with `[secret:NAME]` wherever it appears. Identifiers that the server matches on (the approval id, and the runner's tool call id that it uses to deliver a decision) are never changed by redaction; only their copies in events and in `pending_approvals` are redacted. A sandbox gets `BOB_API_KEY`, the secrets that its agent names, and the secrets that its environment names. `GIT_TOKEN` and `GIT_USERNAME` go to the turn's git proxy only (section 2), for a session with a repository; the sandbox gets them only when its agent or environment names them. Starting a turn whose image has another version than the server is a 409 `sandbox_version_mismatch` (section 1). Starting a session without a `BOB_API_KEY` secret is a 409 with a message that tells the user to run `bobos secrets set BOB_API_KEY`. The server removes secret values from event payloads before it stores them.

### Deployments

A deployment is a saved session start plus a schedule (SPEC.md, "Deployments"). The CLI sends a `deployments/<name>.md` file as its YAML header plus `"message"`: the Markdown body.

| Call | Body | Result |
|---|---|---|
| `POST /v1/deployments/apply?dry_run=bool` | `{"name", "description"?, "agent", "agent_version"?, "environment"?, "repository"?: {"url", "ref"?, "push"?}, "schedule": {"cron", "timezone"?}, "message", "context"?: {...}}` | `{"name", "action": "create\|update\|unchanged", "changes": ["agent_version", "schedule", "owner", ...], "agent_version", "warnings": []}`. Pins `agent_version` (a positive integer; 404 `not_found` when the agent has no such version), or the agent's current version when it is left out; the caller becomes the owner. `context` is a JSON object of at most 16 KB as compact UTF-8 JSON, without NaN or Infinity (422 `invalid_request` otherwise); each run's first message is the message, a blank line, `Context for this run (from deployment <name>):` and the context as an indented JSON code block, fenced with more backticks than the context contains. On an update, a `message`, `description` or `context` equal to what get shows (secrets as `[secret:NAME]`) keeps the stored value and is not a change; any other value with a `[secret:NAME]` mark is refused with 422 `redacted_secret`. `cron` has five fields, at most 120 characters, and must fire at some time (`0 0 30 2 *` is refused); `timezone` is an IANA zone (default `UTC`). 422 `invalid_schedule`, `unknown_agent`, `unknown_environment`, `unknown_key`; 409 `agent_archived`, `environment_archived`, `deployment_archived`. A dry run reports a missing agent or environment as a warning, and adds `upcoming_runs_at`: the next 5 fire times. |
| `GET /v1/deployments` | | `{"deployments": [...]}` |
| `GET /v1/deployments/{name}` | | the deployment object, with `upcoming_runs_at`: the next 5 fire times (empty unless `active`) |
| `POST /v1/deployments/{name}/pause` | | the deployment, `state: paused`, `paused_reason: {"type": "manual"}` |
| `POST /v1/deployments/{name}/unpause` | | the deployment, `state: active`, `next_run_at` the next occurrence after now |
| `POST /v1/deployments/{name}/run` | | the run object, `trigger: manual`. Works while paused. A run that could not start a session is still a 200, with `error` set. |
| `POST /v1/deployments/{name}/archive` | | the deployment, `state: archived`. Final: later pause, unpause, run and apply are a 409 `deployment_archived`. |
| `GET /v1/deployments/{name}/runs?failed=bool&limit=` | | `{"runs": [...]}`, newest first; `failed=true` only the runs with an `error` |

Pause, unpause, run and archive need the owner or an admin (403 `forbidden`). The deployment object:

```json
{
  "name": "nightly-triage", "project": "default", "description": "", "agent": "hello", "agent_version": 3,
  "environment": "default", "repository": {"url": "...", "push": "branches"}, "message": "...",
  "context": null | {"team": "web"},
  "schedule": {"cron": "0 2 * * *", "timezone": "America/Chicago"},
  "state": "active|paused|archived",
  "paused_reason": null | {"type": "manual"} | {"type": "error", "error": {"code", "message"}, "run_id"},
  "owner": {"id": "key_...", "name": "dana"}, "next_run_at": "...", "created_at": "...", "updated_at": "..."
}
```

The run object: `{"id": "drun_...", "deployment", "trigger": "schedule|manual", "scheduled_at", "agent_version", "session_id", "error": null | {"code", "message"}, "created_at"}`. A firing writes its run before it starts the session, so a run with neither `session_id` nor `error` is still starting. A run that the server could not complete (it stopped during the start) gets the error `run_interrupted`. Error codes that pause the deployment: `agent_archived`, `environment_archived`, `not_found` (the agent, its version or the environment), `project_not_found`, `owner_revoked`. Every other error, for example `too_many_sandboxes`, `environment_not_ready` or `missing_bob_api_key`, fails the run only. An occurrence that fell due while the server was down (more than 60 seconds before it started) is skipped without a run; one that fell due while the server ran fires, however late. At most 10 scheduled firings start sessions at the same time; a deployment due beyond that fires at a later poll. A pause or archive after the claim stops the firing. On a spring-forward day a time that does not exist fires at the next valid time; on a fall-back day a time that occurs twice fires twice.

### Sessions

| Call | Body | Result |
|---|---|---|
| `POST /v1/sessions` | `{"agent", "agent_version"?, "environment"?, "repository"?: {"url", "ref"?, "push"?}, "message", "title"?}` | the session object. `push` is `branches` (default), `session`, `all` or `off`; another value is a 422. |
| `GET /v1/sessions?agent=&state=&limit=` | | `{"sessions": [...]}` |
| `GET /v1/sessions/{id}` | | the session object |
| `POST /v1/sessions/{id}/messages` | `{"message"}` | the session object. 409 `session_busy` while running. |
| `POST /v1/sessions/{id}/interrupt` | | the session object. On an idle session, clears a stale in-flight run (see below) and logs nothing. |
| `POST /v1/sessions/{id}/approvals/{approval_id}` | `{"decision": "allow\|deny"}` | the session object |
| `GET /v1/sessions/{id}/events?after=<seq>&limit=` | | `{"events": [...], "last_seq"}` |
| `GET /v1/sessions/{id}/events/stream?after=<seq>` | | Server-sent events. `id:` is the `seq`. Includes `agent.message_delta`, which is not stored. Stays open while the session is not `ended`. |
| `GET /v1/sessions/{id}/result` | | `{"session": {...}, "answer", "usage", "workspace": {...section 2...}}` (`?patch=false` leaves out the patch) |
| `POST /v1/sessions/{id}/push` | | starts the `/bobos:push` control turn, which pushes the session branch through the git proxy; the session object. 409 `no_repository` without a repository, 409 `push_not_allowed` with push rule `off`. |
| `POST /v1/sessions/{id}/fork` | `{"agent_version"?: <n> \| "latest", "environment"?, "title"?, "message"?, "empty"?: bool}` (no body is `{}`) | the new session object, started by the caller (any member of the project). Below. |
| `POST /v1/sessions/{id}/restart` | `{"agent_version"?: <n> \| "latest", "message"?}` (no body is `{}`) | the session object. Below. |
| `POST /v1/sessions/{id}/archive` | | the session object, `state: ended` |
| `DELETE /v1/sessions/{id}` | | 204. Removes the session for good: its sandbox resources, Agno's runs of it, its events and the session itself. A session that is not ended is archived first, so a stream sees it end. Afterwards every call on it is a 404. Its usage stays in `GET /v1/usage`: the delete keeps the counts and the cost by agent, member and day, without any content. 409 `session_busy` while an archived turn is still stopping. 500 `delete_failed` when the sandbox resources cannot be removed: the session stays archived, and the delete can be sent again. The agno backend does not remove its checkpoints. |

A fork is a new session from a copy of the source session (SPEC.md, "Forks"):

- **Settings.** The source's agent, environment, repository with its push rule, and memory stores. The stores are attached again, not copied (409 `store_archived` or 404 `store_not_found`, as for a new session). `agent_version` is the source's by default. `"latest"` is the agent's current version (409 `agent_archived` for an archived agent). A number is that version (404 `not_found`). `environment` replaces the source's. `title` defaults to the source's title plus ` (fork)`.
- **Who.** The caller starts the fork. Its turns use the caller's secrets, which are checked first, as for `POST /v1/sessions` (409 `missing_bob_api_key`).
- **Volumes.** The native backend copies the source's workspace volume whole. With a repository, the dot entries beside `/workspace/repository` are left out. From the home volume it copies an allow-list only: `.bobos/native-session.json` (without `bobos_usage`, and with `empty` also without Bob's conversation id), `.bobos/installed.json`, and without `empty` Bob's conversation store (`.bob/bob.db*`, `.bob/db/`, `.bob/tmp/`, `.bob/installation_id`) and `.bobos/fake-bob.json`. No link is followed. A helper container (`<prefix>-<new>-fork`, `bobos_sandbox.fork`) copies them under the new session's labels, with no network and no secrets. The first turn moves the workspace to the branch `bobos/<new id prefix>`, from the head it was copied at. `base_commit` stays the source's, so the fork's result covers the source's changes too.
- **When.** The source must have no live turn: 409 `session_busy` while it runs or waits for an approval. An archived source can be forked while its volumes exist, else 409 `no_volumes`. While the volumes are copied, a message, push, archive or delete of the source is a 409 `session_busy`. A copy that fails is a 500 `fork_failed`: the new volumes are removed and no session is made. The agno backend answers 422 `fork_unsupported`.
- **State.** The new session is `idle` with reason null, `turns: 0` and empty `usage`. Its first event (seq 1) is `session.forked`. With `message`, a turn starts at once, as with `POST /v1/sessions/{id}/messages` (429 `too_many_sandboxes`). The source gets `session.forked_to` after the copy, unless it is ended: `session.state ended` stays the last event of an ended session.
- **Redaction.** The session row keeps `forked_from: {"session", "seq", "members"}`. `members` lists every starter along the fork chain, without repeats. The fork's redaction covers their member secrets too, also after an earlier session of the chain is deleted. A fork that would need more than 64 members is a 409 `fork_chain_too_long`. The session object shows `forked_from` as `{"session", "seq"}`, or null when the session is not a fork.

The session object:

```json
{
  "id": "sesn_...", "title": "...", "agent": "pr-reviewer", "agent_version": 3,
  "environment": "default", "repository": {"url": "...", "ref": "main", "push": "branches"},
  "state": "running|idle|ended",
  "reason": "end_turn|awaiting_approval|limit|interrupted|error|restarted|archived|null",
  "pending_approvals": [{"id": "...", "tool": "execute_command", "input": {...}}],
  "turns": 2, "usage": {"total_cost": 1.2},
  "forked_from": null | {"session": "sesn_...", "seq": 40},
  "created_at": "...", "updated_at": "...", "last_seq": 41
}
```

A turn runs in the background on the server. The session keeps running when the client disconnects. If the server restarts during a turn, the session becomes `idle` with reason `error` or resumes the turn; it never stays `running` forever.

When a turn fails on the server (not in Bob), Bob OS cancels the turn's run in the runner and reads it to its end before the session becomes `idle (error)`. The runner then stores the run as cancelled and removes the turn's sandbox containers; the workspace volumes and Bob's conversation stay. A run that the runner still holds in flight while the session is idle is a stale run (an older server left it after a failed turn). A new message clears it and starts the turn; `interrupt` and `POST /v1/sandboxes/{id}/stop` on the idle session clear it too.

A restart continues the same session (SPEC.md, "Restart"):

1. A live turn (running, or waiting for an approval) is interrupted, and the server waits up to 60 s for it to end. A run that no turn of this server holds is ended as an error.
2. A stale run is cleared as for `interrupt` (above): the runner settles the runs it holds in flight and removes the session's leftover containers. The volumes stay.
3. With `agent_version` (a positive integer, or `"latest"` for the agent's current version), the session's `agent_version` changes for the next turns, and `session.agent_version` is logged. The same version logs nothing. 404 `not_found` for a version the agent does not have, 409 `agent_archived` for `"latest"` of an archived agent.
4. `session.state` `{"state": "idle", "reason": "restarted"}`, with `pending_approvals` empty. With `message`, a turn starts at once, as for `POST /v1/sessions/{id}/messages`.

The starter or an admin can restart (403 `forbidden` for another member). With `message`, only the starter can, as for messages. 409 `session_ended` for an archived session (fork it instead, while its volumes exist). 409 `session_busy` while another restart of the session runs, or when the turn did not stop in time. While a restart runs, a new turn of the session is a 409 `session_busy`. The workspace, Bob's conversation, the event log, `turns` and `usage` stay.

### Events

Each event: `{"seq": 12, "session_id": "...", "type": "...", "created_at": "...", "data": {...}}`. `seq` starts at 1 and has no gaps for stored events.

| Type | `data` |
|---|---|
| `user.message` | `{"text"}` |
| `user.interrupt` | `{}` |
| `user.approval` | `{"approval_id", "decision"}` |
| `agent.message` | `{"text"}` (the full message of a turn or a part of it) |
| `agent.message_delta` | `{"text"}` (stream only) |
| `stream.joined` | `{"mid_message"}` (stream only): sent once per stream, after the stored events. `mid_message` is true when Bob was writing a message at that moment, so the stream misses the start of its text. |
| `agent.plan` | `{"entries": [{"content", "status"}]}` |
| `agent.tool_call` | `{"tool_call_id", "tool", "input"}` |
| `agent.tool_result` | `{"tool_call_id", "tool", "output", "is_error"}` (output cut to 16 KB) |
| `approval.requested` | `{"approval_id", "tool_call_id", "tool", "input", "subagent"?}`. `subagent` (`{"name", "call_id"}`) when a subagent's tool call asks; `call_id` is null when several subagents run at once, and `name` is null when they also have different names. The session object's `pending_approvals` entries carry the same `subagent`. |
| `session.state` | `{"state", "reason"}` |
| `turn.completed` | `{"stop_reason", "usage": {...}, "workspace": {"branch", "changed_files"}, "warnings"?}`. `warnings` (a list of strings, only when there are any) says, for example, why the sandbox stopped the turn, how Bob OS resumed Bob's conversation, or which message from the sandbox Bob OS shortened or left out because it broke a protocol limit, or which event of the turn the database refused, so that Bob OS left it out (`Bob OS could not store an event of this turn and left it out (<type>: <error>)`). |
| `session.error` | `{"message", "subagent"?}` |
| `subagent.completed` | `{"subagent": {"name", "call_id"}, "subagent_id", "stop_reason", "is_error", "duration_ms", "num_turns", "num_tool_calls", "cost"}`: how a subagent of the turn ended, at the end of the turn. `subagent_id` is Bob's id of the subagent, `stop_reason` Bob's (`stop`, `loop_condition`, `cancelled`, `error`), `num_turns` its model requests. A failed subagent also gets a `session.error` with `subagent`. |
| `session.forked` | `{"from_session", "from_seq"}`: the first event of a fork. `from_seq` is the source's last event at the fork. |
| `session.forked_to` | `{"to_session", "from_seq"}`: in the source, after a fork was made from it. Not in an ended source. |
| `session.agent_version` | `{"from", "to"}`: a restart moved the session to another agent version, from the next turn. |
| `repository.pushed` | `{"refs": [{"ref", "old", "new", "created"}], "repository", "turn"}`: the git proxy forwarded a push and the git host reported each ref as updated. `new` is all zeros for a deleted ref (push rule `all`). |
| `repository.push_refused` | `{"refs": [{"ref", "old", "new", "created"}], "reason", "repository", "turn"}`: the push rule refused a push; nothing went to the git host. `refs` is empty when the push was refused before git sent its ref list (push rule `off`). `reason` starts with `Bob OS:`. |
| `repository.pull_request` | `{"number", "url", "title", "head", "base", "repository", "turn"}`: the git host created a pull request (`bobos-pr create`). |

**Subagents.** The work of Bob's subagents is in the same log, with the same types: `agent.message`, `agent.tool_call`, `agent.tool_result` and `session.error` carry `"subagent": {"name", "call_id", "at"}`. `call_id` is the `tool_call_id` of the `spawn_subagent` call that started the subagent, `name` the subagent's name, and `at` (ISO 8601 UTC) when Bob recorded it. They go through the same redaction and the same event writer as every other event. Bob does not stream a subagent's work (it sends ACP updates only for the session's own task), so bob-agent-sdk reads it from two other sources:

- While the subagent runs, from Bob's hook events: its tool calls and their successful results, when only one subagent runs, or once only one of several is still running.
- When the turn ends, from Bob's task export: everything else (its messages, failed tool results, calls that could not be tied to a subagent), each once, then `subagent.completed`.

Events from the end of the turn are stored after later events of the agent, with their own `at`. Clients show each subagent's events under its `spawn_subagent` call, ordered by `at`. A subagent `agent.message` is never the session's `answer`. When the turn ends before Bob reports a subagent (Bob stopped), `turn.completed` has the warning `Bob OS could not read the full work of <n> subagent(s) of this turn from Bob; only what Bob reported while they ran is in the log`. `turn.completed.usage.num_turns` counts the subagents' model requests; `cost` already included theirs.

Text that Postgres cannot store never reaches an event: Bob OS replaces each NUL character (U+0000) and each lone UTF-16 surrogate with U+FFFD (`�`), in every string of `data`, keys included. It does this in its one event writer, so every event type is covered, and the stream carries the same text as the stored event (also in `agent.message_delta`). The session object's `answer` and `pending_approvals` get the same replacement.

A turn does not end because the database refuses one of its events. Bob OS leaves that event out and adds a `turn.completed` warning. An approval request is the exception: nobody could answer it, so the turn fails. When the database refuses the end of the turn, the session becomes `idle (error)` with a `session.error`; the turn still counts in `turns` and `usage`.

---

## 4. The MVP path (the acceptance test)

```bash
bobos up
bobos secrets set BOB_API_KEY
bobos apply examples/pr-reviewer
bobos sessions start pr-reviewer --repo <url> --message "..."
bobos sessions connect <id>     # detach, come back
bobos sessions events <id>
bobos sessions result <id> --patch
bobos down
```

`e2e/run.sh` runs this path against a small public repository and checks each step.

---

## 5. Native sandbox (parallel track)

Goal: run the same turns with **no patches to Agno**. Bob OS owns the sandbox code; Agno's `agno.sandbox` package is not used. This track runs beside the Agno-sandbox track and does not block it. The server selects the backend with `BOBOS_SANDBOX_BACKEND=agno|native`. The default stays `agno` until the native backend passes the same integration tests; then the orchestrator switches the default.

| Part | Folder | Writer |
|---|---|---|
| Native sandbox | `sandbox/`, `images/sandbox/` (target `native`) | `sandbox-dev` |

Design:

- **Reuse, not copy.** The package `bobos-sandbox` (import `bobos_sandbox`) imports the turn logic of `bobos_agent` (file materialization, workspace and repository handling, the Bob run, the fake Bob mode, the run output of section 2). It does not import `agno.sandbox`.
- **Storage.** Each session has two named volumes: `<prefix>-<session>-work` mounted at `/workspace`, and `<prefix>-<session>-home` mounted as the home folder, which holds Bob's own state. There are no checkpoint archives. Archiving a session removes its volumes.
- **Compute.** One container for each turn, named `<prefix>-<session>-<n>`, removed when the turn ends. The volumes carry the session to the next turn.
- **Runner.** The container runs `python -m bobos_sandbox.runner`. It reads one turn request (the compiled definition, the input, the session data) and control messages (approval decisions, interrupt) as JSON lines on stdin, and writes events and the final result as JSON lines on stdout.
- **Host side.** `NativeBobAgent(BaseExternalAgent)` takes the section 2 definition, drives the container, relays events as Agno run events, routes approval requests through Agno's human-in-the-loop path, and returns the same run metadata under the key `bobos`. Agno still stores the session and the runs.
- **Image.** The target `native` of `images/sandbox/Containerfile` (`images/sandbox/build.sh`), published as `ghcr.io/bob-sandbox/bobos-sandbox:<version>` (`images/README.md`).

---

## 6. Memory stores

Spec: SPEC.md, "Memory". Plan: `research/memory-stores-plan.packed.html`. Three writers: `memory-server` (`server/`, `e2e/`), `memory-sandbox` (`sandbox/`, `runtime/`), `memory-cli` (`cli/`, `examples/`).

### Limits and names

| Item | Limit |
|---|---|
| A memory | UTF-8 text, at most 100 KB (102,400 bytes) |
| A store | at most 2,000 memories and 20 MB (20,971,520 bytes) of content |
| A session | at most 8 stores |
| `instructions` | at most 4,096 characters |
| A store name | `^[a-z0-9][a-z0-9-]{0,62}$`, unique in the project. It is also the folder name. |
| A memory path | starts with `/`, segments of `[A-Za-z0-9._-]+`, no segment `.` or `..`, no segment that starts with `.bobos`, at most 512 characters, at most 16 segments |
| Versions | kept 30 days; the last 10 versions of each memory are always kept |

### Definition file

`memory/<name>.yaml` in a definitions folder, beside `agents/`, `environments/` and `deployments/`. Keys: `name` (required), `description` (optional, at most 2,000 characters). Unknown keys are an error. `bobos apply` sends it to `POST /v1/memory_stores/apply`.

### HTTP API

Every call needs a project key or the installation key. `{name}` is the store name; `{path}` is the memory path without its leading `/` (the server adds it).

| Call | Body | Result |
|---|---|---|
| `POST /v1/memory_stores/apply?dry_run=` | `{"name", "description"?}` | `{"store", "action": "create\|update\|unchanged"}` (the same words as the other apply calls). 409 `store_archived` for an archived name. |
| `GET /v1/memory_stores?include_archived=` | | `{"memory_stores": [store...]}` |
| `GET /v1/memory_stores/{name}` | | the store |
| `POST /v1/memory_stores/{name}/archive` | | the store. Creator or admin, else 403. Archived: read only, cannot attach. |
| `DELETE /v1/memory_stores/{name}` | | 204. Admin only. 409 `store_in_use` while a session that is not ended has it attached. Removes memories and versions. |
| `GET /v1/memory_stores/{name}/memories?path_prefix=/&depth=` | | `{"memories": [{"path", "size", "sha256", "version", "updated_at"}]}`, by path. `path_prefix` ends with `/`; `depth` is `0` (all, default) or `1` (children; a folder is `{"path": "/a/", "type": "prefix"}`). |
| `GET /v1/memory_stores/{name}/memories/{path}` | | `{"path", "content", "size", "sha256", "version", "updated_at"}` |
| `PUT /v1/memory_stores/{name}/memories/{path}` | `{"content", "precondition_sha256"?}` | the memory; 201 when new. 409 `precondition_failed`, 409 `store_archived`, 413 `memory_too_large`, 409 `store_full`. |
| `DELETE /v1/memory_stores/{name}/memories/{path}` | | 204 |
| `GET /v1/memory_stores/{name}/versions?path=&limit=` | | `{"versions": [version...]}`, newest first |
| `GET /v1/memory_stores/{name}/versions/{id}` | | the version with `content` (null when redacted or deleted) |
| `POST /v1/memory_stores/{name}/versions/{id}/restore` | | the memory, as a new version. 409 `version_redacted`. |
| `POST /v1/memory_stores/{name}/versions/{id}/redact` | | the version. Admin only. 409 `version_is_head` for the current version of a live memory. |

Objects:

```json
{"id": "memstore_...", "name": "team-notes", "description": "...", "memories": 12, "bytes": 20480,
 "created_by": "adam", "created_at": "...", "updated_at": "...", "archived_at": null}

{"id": "memver_...", "memory_id": "mem_...", "path": "/a.md", "operation": "create|update|delete",
 "sha256": "...", "size": 120, "session_id": "sesn_...|null", "member": "adam|null",
 "created_at": "...", "redacted_at": null}
```

A write through the API is stored as given; it is not redacted. A write from a session is redacted (below).

Details: `version` in a memory is the id of its newest version. A PUT or restore with the current content makes no new version. Every store route answers 404 `store_not_found` for a missing store; a missing memory or version is 404 `not_found`. Other errors: 422 `invalid_path` (a bad path or `path_prefix`), 422 `invalid_content` (not a string, or with a NUL or a lone surrogate), 409 `version_deleted` (restore of a delete). A dry run that creates a store returns it with `"id": null` and `"dry_run": true`. In the session object, `instructions` is null when none.

### Sessions and deployments

`POST /v1/sessions` takes `"memory_stores": [{"store", "access"?: "read_write|read_only", "instructions"?}]`. The default access is `read_write`. Errors: 422 `invalid_memory_stores` (shape, more than 8, a store twice), 404 `store_not_found`, 409 `store_archived`, 422 `memory_unsupported` on the `agno` backend. The session object gets `"memory_stores": [{"store", "access", "instructions"}]` (always a list). The list is fixed for the life of the session.

A deployment file takes the same `memory_stores` key, with the same checks at apply time, and passes it to each session that it starts. An archived or deleted store fails the run and pauses the deployment, as an archived agent does.

### Placement in the sandbox

The folder of a store is `<workspace>/.bobos/memory/<name>/`, where `<workspace>` is Bob's working folder (`/workspace/repository` with a repository, else `/workspace`). The runtime adds `.bobos/memory/` to `.git/info/exclude`. Each store folder has a marker file `.bobos-memory-store` (JSON: `{"store_id", "access", "given": {path: sha256}}`), written by the runtime. The runtime writes the rule `$HOME/.bob/rules/bobos-memory.md`, which names each store, its folder, its access, its description and its instructions. `workspace_rule()` never names the memory folder. A built-in PreToolUse hook refuses Bob's edit tools (`write_file`, `insert_content`, `search_and_replace`, `apply_diff`) on a path in a read-only store folder or on a marker file, so Bob gets the refusal at once; a shell command can still change the copy, and the server refuses that change at turn end.

### Runner protocol (`sandbox/PROTOCOL.md`)

Host to runner: the `turn` message gets `"memory": [{"store_id", "name", "access", "description", "instructions", "files": <count>}]` (absent or `[]` without stores). Right after `turn`, the host sends one `memory_file` message for each memory of each store, in order: `{"type": "memory_file", "store_id", "path", "content"}`. The runner waits for all of them before Bob starts.

At turn start the runtime makes each store folder equal to the files it got, except for changes that an earlier turn left (the turn failed before it reported them). A left change is a file that differs from the `given` of the old marker. If the new content of that path is the same as the old `given`, the runtime keeps the left change; else the store wins: the runtime writes the store content and records a conflict. The runtime then writes the marker with the new `given`. A left change whose content equals the new store content is not a conflict.

Runner to host, after Bob stops and before `result`: one `memory_change` message for each changed path of a `read_write` store: `{"type": "memory_change", "store_id", "path", "content"}`, with `content: null` for a deleted file. A changed path is one whose content differs from `given`, or that is new, or that is gone. The runner reads only regular files and opens them with `O_NOFOLLOW`. It does not send changes of a `read_only` store, and it skips a store whose folder or marker is missing (Bob deleted it). The `result` message gets `"memory": {"conflicts": [{"store_id", "path"}], "refused": [{"store_id", "path", "reason"}], "skipped": [{"store_id", "reason"}]}`. Reasons: `not a regular file`, `larger than 100 KB`, `not UTF-8 text`, `invalid path`, `read_only` (a changed file in a read-only store), `store_full` (more than 2,000 new or changed files in one store, or more than 20,000 entries in a store folder; then the path is `/`). `skipped` reasons: `the store folder is missing`, `the marker file is missing`. The server adds `store_full` (a write that breaks a store limit) and `the server could not save the changes`. A read-only store is reset to the store's files at every turn start; a change left in it is dropped.

After it sends a store's `memory_change` messages, the runtime updates that store's marker: `given` takes the sha256 of each content as sent, and deleted paths leave it. The next turn start then writes the store content with no conflict, also when the server redacted or refused a change. A turn that dies before it reports keeps the old marker, so its changes are left changes.

Host side: `NativeBobAgent.from_definition(..., memory=[...])` takes the attachments with their files (`[{"store_id", "name", "access", "description", "instructions", "files": {path: content}}]`). It collects the `memory_change` messages and returns them in the run metadata as `bobos.memory.changes` (`[{"store_id", "path", "content"}]`) beside `conflicts`, `refused` and `skipped`. The server reads `result["memory"]` where it reads `result["workspace"]`.

### What the server does with a turn's memory

At turn start (`_request`), for each attached store that is not archived: read every memory, record `given` (path to sha256) for the session and store, and pass the files in `TurnRequest.memory`. An archived store is passed read only.

At turn end (`_finish`), for each change: the store must be attached `read_write` and not archived, else `memory.refused` (`read_only`). The server checks the path and the size again, and redacts the content with the session's redactor. If the store's current sha256 of the path differs from `given` (another writer changed it), the store wins: `memory.conflict`, and nothing is written. Else it writes one version, with the session id, and sets `given` to the new sha256. A write that would break a store limit is `memory.refused` (`store_full`). Afterwards it appends one `memory.updated` event for each store with changes.

### Events

| Type | `data` |
|---|---|
| `memory.updated` | `{"store", "created": [paths], "updated": [paths], "deleted": [paths]}` |
| `memory.refused` | `{"store", "path"?, "reason"}` |
| `memory.conflict` | `{"store", "path"}`: the store changed first; the store wins |

### CLI

`bobos memory list | get <store> | ls <store> [prefix] [--depth 1] | cat <store> <path> | put <store> <path> [--file f] (stdin without --file) [--if-sha <sha>] | rm <store> <path> | import <store> <folder> | export <store> <folder> | versions <store> [path] | restore <store> <version> | redact <store> <version> | archive <store> | delete <store>`. Every command takes `--json`. `bobos sessions start --memory <store>[:read_only|:read_write]` (repeatable). `bobos apply` finds `memory/*.yaml` and applies stores before agents and deployments. `import` puts every text file of the folder (skipping dot files) and reports the count; `export` writes each memory to `<folder>/<path>`.
