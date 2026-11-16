# Bob OS server (`bobos-server`)

The server is an AgentOS (Agno 3.2.0) application. It serves the Bob OS API under `/v1`, as defined in `docs/CONTRACTS.md` section 3. Every route needs `Authorization: Bearer $BOBOS_API_TOKEN`, except `GET /v1/health`. Of the standard AgentOS routes, only a few read-only ones are served: `/health`, `/info`, `/config`, `GET /agents[/{id}]`, `GET /components...`, and the docs. Every other AgentOS route answers 404, because the session, run, approval, trace and memory routes would return Agno's own run records, and the write routes would go around the Bob OS API. WebSocket connections are refused. The CLI uses only `/v1`.

Each session turn runs in its own sandbox container, and Agno stores the sessions and runs in Postgres. `BOBOS_SANDBOX_BACKEND` selects how the sandbox works:

| Backend | Agent | Sandbox | Agno |
|---|---|---|---|
| `native` (default) | `NativeBobAgent` (`sandbox/`) | One container per turn, on one shared bridge network with a firewall in each container. Two volumes per session (`<project>-sbx-<session>-work` and `-home`) carry the session between turns. | Agno 3.2.0 exactly as released |
| `agno` | `BobAgent` (`runtime/`) | Agno's sandbox coordinator. A checkpoint archive carries the session, and each turn restores it in a new container. | Needs `runtime/agno-patches`; the server refuses to start without them |

In both backends the server builds the agent from the stored definition itself (`from_definition`). It does not use Agno's stored-adapter loader.

## Start a stack

You need Podman (or Docker), `curl` and `python3`.

```bash
BOBOS_PROJECT=bobos-dev BOBOS_PORT=7701 e2e/dev-up.sh --fake-bob   # leave out --fake-bob for real Bob
BOBOS_PROJECT=bobos-dev BOBOS_PORT=7701 e2e/api-smoke.sh           # curl checks against the stack
BOBOS_PROJECT=bobos-dev e2e/dev-down.sh --volumes                  # --volumes also deletes the data
```

`dev-up.sh` builds the images it needs if they are missing. See `images/README.md` for the images: `images/sandbox/build.sh` builds the native sandbox `bobos-sandbox:<version>` (`BOBOS_SANDBOX_TARGET=agno` the agno one, `bobos-sandbox:<version>-agno`), and `images/server/build.sh` the server (`BOBOS_AGNO_PATCHES=1` for agno, `bobos-server:<version>-agno`). The server needs `bobos-admin migrate` before it starts. The deployment bundle in `deploy/` is the way to run a stack; `dev-up.sh` is the developer path. It writes the API token, the vault key and the database password to `~/.bobos-dev/<project>.env` (mode 0600), and then starts these resources:

| Resource | Name |
|---|---|
| Network | `<project>` (server and Postgres) |
| Volumes | `<project>-pgdata`, `<project>-checkpoints` |
| Containers | `<project>-postgres`, `<project>-server` (published on `127.0.0.1:<port>`) |
| Sandboxes (native) | `<project>-sbx-<session>-<n>` per turn, on the shared bridge `<project>-sbx-net` with a firewall in each container; volumes `<project>-sbx-<session>-work` and `-home` per session, which archive removes |
| Sandboxes (agno) | `<project>-sbx-<hash>` per turn, with volumes `-workspace` and `-runtime`, on network `<project>-sbx-net` |

### How the server reaches the engine

The server container mounts the engine socket and starts sandboxes through it.

- **Podman:** `podman info --format '{{.Host.RemoteSocket.Path}}'` gives the socket. On macOS this is `/run/podman/podman.sock` inside the Podman machine, which is where containers run. The server mounts it at `/var/run/docker.sock` with `--security-opt label=disable` (the Podman machine uses SELinux). The server drives the engine with `podman-remote`, which reads `CONTAINER_HOST`. The entrypoint copies `DOCKER_HOST` to `CONTAINER_HOST` when only `DOCKER_HOST` is set.
- **Docker:** the server mounts `/var/run/docker.sock` and uses the `docker` CLI. This path is not tested.

The server talks to each sandbox through the same socket, so no sandbox port has to be reachable. The native backend uses `run -i` with stdin and stdout. The agno backend uses `exec` and streams its checkpoint archives through the engine API into the `<project>-checkpoints` volume.

### Fallback: the server on the host

The container setup above works on this machine, so the fallback is not needed. To run the server on the host instead, for example to debug it, run Postgres in a container and start the server with `uv run`:

```bash
cd server && uv sync     # unpatched Agno: the native backend
# for BOBOS_SANDBOX_BACKEND=agno: sh ../runtime/agno-patches/apply.sh .venv/lib/python3.12/site-packages
# (undo with: uv sync --reinstall-package agno)
export BOBOS_DATABASE_URL=postgresql+psycopg://bobos:bobos@127.0.0.1:25701/bobos BOBOS_API_TOKEN=... \
       BOBOS_VAULT_KEY=... BOBOS_SANDBOX_IMAGE=localhost/bobos-sandbox:<version> \
       BOBOS_CHECKPOINT_DIR=$HOME/.bobos-dev/checkpoints BOBOS_PROJECT=bobos-dev BOBOS_ENGINE=podman
uv run bobos-admin migrate && uv run bobos-server          # or: uv run uvicorn bobos_server.app:create_app --factory --port 7701
```

## Configuration

The full list is in `docs/CONTRACTS.md` section 1, and `deploy/.env.example` documents the bundle's settings. The server checks every setting at start and exits with one message that lists each problem.

| Variable | Meaning |
|---|---|
| `BOBOS_DATABASE_URL` | Postgres URL. Or `BOBOS_DB_HOST` with `POSTGRES_PASSWORD` (or `_FILE`), `POSTGRES_USER`, `POSTGRES_DB`, as the bundle does. |
| `BOBOS_API_TOKEN` / `BOBOS_API_TOKEN_FILE` | Bearer token for every route except health (required). |
| `BOBOS_VAULT_KEY` / `BOBOS_VAULT_KEY_FILE` | Fernet key that encrypts secrets (required). |
| `BOBOS_SANDBOX_BACKEND` | `native` (default) or `agno`. |
| `BOBOS_SANDBOX_IMAGE` | Image of the `default` environment, and the base of environments with `packages`. Default `ghcr.io/bob-sandbox/bobos-sandbox:<server version>` (`bobos-sandbox:<version>-agno` for agno). Use the name the engine reports, for example `localhost/bobos-sandbox:<version>` for a local build. |
| `BOBOS_ALLOW_VERSION_MISMATCH=1` | Allow a sandbox image whose version label differs from the server's. |
| `BOBOS_MAX_SANDBOXES` | Running turns (sandboxes) at most, default 8. A turn beyond it is refused with HTTP 429 `too_many_sandboxes`. |
| `BOBOS_DEPLOYMENT_POLL_SECONDS` | How often the server looks for scheduled deployments that are due, default 15. |
| `BOBOS_CHECKPOINT_DIR` | Checkpoint folder for the agno backend (default `/var/lib/bobos/checkpoints`). |
| `BOBOS_PROJECT` | The stack name, the prefix of everything the server creates (else `COMPOSE_PROJECT_NAME`, else `bobos`). Sandboxes are `<project>-sbx-*`. |
| `BOBOS_ENGINE` | Engine CLI: `podman`, `podman-remote` or `docker`. Empty: the first one that answers. |
| `DOCKER_HOST` / `CONTAINER_HOST` | The engine socket inside the server container. |
| `BOBOS_FAKE_BOB=1` | Every sandbox runs the runtime's scripted fake Bob. Costs no credits. |
| `BOBOS_RUNNER=fake` | Use an in-process fake runner with no containers (API tests only). |
| `BOBOS_BIND`, `BOBOS_PORT` | Listen address (default `127.0.0.1:7700`; the image sets `0.0.0.0`). `BOBOS_HOST` is the old name of `BOBOS_BIND`. |

Agno's tables are in the Postgres schema `agno`, and the Bob OS tables are in the schema `bobos`. The server does not create tables. `bobos-admin migrate` creates and updates the `bobos` schema (`migrations.py`, versions in `bobos.schema_version`) and adopts a database made by a server before 0.2. Agno creates its own tables when it first needs them.

## bobos-admin

`bobos-admin` (`admin.py`) is the operator's tool: `migrate`, `token create`, `vault create-key`, `vault rotate-key --new-key-file <f|->`, `doctor`, `backup --out <f|->`, `restore --in <f|->`, `version`. It reads the same settings as the server and works without the API. `docs/DISTRIBUTION.md` section 4 and `deploy/README.md` show how to use it. `backup` and `restore` use `pg_dump`, `pg_restore` and `psql`, which are in the server image but need not be on a developer machine.

## Code

| File | Contents |
|---|---|
| `app.py` | The AgentOS app, the bearer-token middleware, and start and stop |
| `api.py` | The `/v1` routes |
| `manifest.py` | Manifest validation and compilation to the section 2 definition, and change detection |
| `agents.py` | Agents as versioned Agno component configs of a `BobAgent` (`sdk: bob-agent-sdk`) |
| `environments.py` | Environments and image builds through the engine |
| `vault.py` | The Fernet vault and the redactor |
| `sessions.py` | The state machine, the event log, the background turns, the live stream, and restart recovery |
| `memory.py` | Memory stores: stores, memories, versions, and the changes of a session's turns (CONTRACTS section 6) |
| `eventmap.py` | The mapping from Agno run events to Bob OS events |
| `runner.py` | `TurnRunner`: `NativeRunner` (native), `SandboxRunner` (agno) and `FakeRunner` (tests) |
| `config.py` | Settings from the environment |
| `migrations.py` | The versioned schema |
| `admin.py` | `bobos-admin` |
| `stack.py` | `/v1/status`, `/v1/usage`, `/v1/sandboxes` and sandbox stop |
| `versioncheck.py` | The guard that the sandbox image has the server's version |

## Behaviour that the contract does not spell out

- **Event log.** Each append takes the next `seq` while it holds a lock on the session row, so there are no gaps. Text chunks are streamed as `agent.message_delta`. They are stored as one `agent.message` when a tool call, a plan, an approval request or the end of the turn arrives.
- **Approval ids.** Every approval request gets an id that the server makes: `apr_` plus 16 hex characters, derived from the run id and the model's tool call id, so it stays the same after a reattach. That id is used in `pending_approvals[].id`, in the events and in the URL. The model's own tool call id can be long base64 with `/`, `+` and `=`, so it appears only as `tool_call_id` in the event data and in `pending_approvals`.
- **Approvals.** Bob's request pauses the turn, and the session becomes `idle`/`awaiting_approval`. The turn and its container stay alive, and Agno's native human-in-the-loop path waits for a decision. A decision is logged (`user.approval`, and then `session.state running`) and then delivered to the same run. While an approval is pending, a new message is a 409 `session_busy`.
- **Interrupt** cancels the Agno run (`acancel_run`), and the session becomes `idle`/`interrupted`. On the agno backend the workspace goes back to the last completed turn. On native, the work done so far is committed and kept.
- **Restart, native.** A turn cannot be reattached: when the server stops, its container ends. On start, the server sweeps leftover turn containers and networks, cancels the stored runs that are still open, and moves each such session to `idle`/`error` at once with a `session.error` event. The next message resumes Bob's conversation from the session volumes.
- **Restart, agno.** On shutdown, the server detaches from live turns, and the sandboxes keep working. On start, it reattaches to each turn with the same run id and skips the events it already logged. If the server was killed, Agno's lease on the turn stays alive for a while. The server retries for 90 seconds, then cancels the turn and moves the session to `idle`/`error` with a `session.error` event.
- **Archive, native** also removes the session's two volumes.
- **Redaction.** Every vault value of 4 characters or more is replaced with `[secret:NAME]` in stored events, the session title, the answer and the workspace patch. It is also replaced in the message passed to Bob, which is also what Agno stores as the run input, and in tool output before it is cut to 16 KB. Live `agent.message_delta` text goes through a stream redactor. That redactor holds back only a tail that could be the start of a secret, so a value that is split across chunks never leaves the server. On the native backend the agent also redacts what it hands to Agno's run records, when the installed `bobos_sandbox` supports `redact`. The agno backend does not.
- **`GIT_TOKEN`.** When the vault holds `GIT_TOKEN` (and optionally `GIT_USERNAME`), the git proxy of each turn of a session with a repository gets it, so that clone, push and pull requests work. The sandbox never gets it (unless the agent or environment names it). Its value is redacted like any other secret.
- **Archive during a turn.** The server stops the turn first and waits for it (at most 60 s). Then it writes `session.state ended`, which is always the last event of a session.
- **Archiving an agent** sets `archived: true` in the component metadata. It does not use Agno's soft delete, because Agno cannot read the versions of a soft-deleted component. Applying the agent again un-archives it. Sessions with an explicit `agent_version` can still use an archived agent.
- **Network, native.** `open` (the default) means `isolated`: the sandbox reaches the public internet, but not private addresses, the host, the server, Postgres or other sandboxes. `restricted` reaches only the `allow` hosts. To that list the server adds the session repository's host and the hosts Bob Shell needs (`BOB_HOSTS` in `environments.py`, plus the hosts of `BOB_GATEWAY_URL` and `BOB_WEB_LOGIN_URL` when they are set). The limits, which apply also returns as a warning: each allowed host is resolved to IP addresses once, when the turn starts, so a host whose addresses change during the turn can become unreachable, and another host that shares an address is reachable. DNS queries stay open.
- **Network, agno.** `restricted` is stored but not enforced, and apply returns a warning that says so.

## Tests

| Level | Command (in `server/`) | Needs |
|---|---|---|
| Unit and API (fake runner) | `uv run pytest` | Postgres at `BOBOS_TEST_DATABASE_URL` (default `postgresql+psycopg://bobos:bobos@127.0.0.1:25701/bobos`) |
| Integration (fake Bob, real sandboxes) | `uv run pytest -m integration` | Also the engine and the images. It runs every test on both backends: native with `localhost/bobos-sandbox:<version>`, and agno with `localhost/bobos-sandbox:<version>-agno`, which is skipped unless the venv is patched. `BOBOS_TEST_BACKENDS=native` limits the run |
| Paid (real Bob, one turn) | `uv run --env-file ../../bob-agent-sdk/.env pytest -m paid` | Also `BOB_API_KEY`. Costs credits |
| API smoke against a stack | `e2e/api-smoke.sh` | A stack from `dev-up.sh --fake-bob` |
| Acceptance (CONTRACTS section 4) | `e2e/run.sh` | The built `bobos` CLI. `BOBOS_SANDBOX_BACKEND=agno` tests the other backend |
| Memory stores end to end (fake Bob) | `e2e/memory.sh` | The built `bobos` CLI; a native stack with fake Bob (it starts one, or uses `BOBOS_API_URL`) |

Start the test Postgres with:

```bash
podman run -d --name bobos-dev-pgtest -e POSTGRES_USER=bobos -e POSTGRES_PASSWORD=bobos -e POSTGRES_DB=bobos \
    -p 127.0.0.1:25701:5432 docker.io/library/postgres:17
```

Each test makes its own database and drops it afterwards. The integration tests name their sandboxes `bobos-dev-it-sbx-*` and check that none are left.
