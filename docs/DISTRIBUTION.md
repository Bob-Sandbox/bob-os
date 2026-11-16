# Bob OS: setup and distribution

> Status: plan from 2026-11-14, agreed in direction with Adam. Owner: the orchestrator. Implementers do not change sections 1 to 6. If a part cannot be built as written, they tell the orchestrator.

This document says how Bob OS is packaged, deployed and operated. It replaces section 1 of `CONTRACTS.md` ("Topology") where the two differ.

## 1. The three pieces

Deployment and use are separate, as in Claude Managed Agents.

| Piece | Who uses it | What it is |
|---|---|---|
| **Deployment bundle** | An operator, on a server such as RHEL | Container images in a registry, compose files and one environment file. Started with `podman compose` or `docker compose`. The `bobos` CLI is not needed on the host. |
| **`bobos-admin`** | An operator | A command inside the server image. It works on the database and the configuration directly, without the API, so it also works when the server does not start. |
| **`bobos` CLI** | A user, on any machine | An API client. It holds a server URL and a token and nothing else. One command group, `bobos local`, runs the deployment bundle on the user's own machine. |

## 2. Images

| Image | Content | Built from |
|---|---|---|
| `ghcr.io/bob-sandbox/bobos-server` | The server, the console, `bobos-admin`, the engine client | `images/server/` |
| `ghcr.io/bob-sandbox/bobos-sandbox` | The sandbox: Bob Shell, the runtime, the sandbox runner | `images/sandbox/Containerfile`, target `native` |

Rules:

- Platforms: `linux/amd64` and `linux/arm64`.
- Tags: the version (`0.2.0`), the minor line (`0.2`), `latest` for the newest release, `edge` for the `main` branch, and `sha-<short commit>` for every build.
- Packages are **private** until Adam says otherwise. The sandbox image contains Bob Shell and the server image contains the Bob logo.
- Each image carries the OCI labels `source`, `revision`, `version` and `created`.
- The server and the sandbox image of one release have the same version. The server refuses to start a sandbox image with another version unless `BOBOS_ALLOW_VERSION_MISMATCH=1`.
- One version source: the file `VERSION` at the repository root. The Python packages, the CLI and the console read it at build time.

## 3. The deployment bundle

The folder `deploy/` is the bundle. A release ships it as `bobos-deploy-<version>.tar.gz`.

| File | Content |
|---|---|
| `deploy/compose.yaml` | Postgres, a one-shot `migrate` service, and the server. |
| `deploy/compose.sandboxes.yaml` | Reserved for the sandbox runner (phase 2, section 7). In phase 1 it holds only a one-shot service that pulls the sandbox image, so that the first session does not wait for a download. |
| `deploy/.env.example` | Every setting, with a comment for each. Copied to `.env` by the operator. |
| `deploy/README.md` | What the files are and the five commands. The full guide is `docs/operate/deploy.md`. |

Services in `compose.yaml`:

| Service | Image | Notes |
|---|---|---|
| `postgres` | `docker.io/library/postgres:17` | Volume `pgdata`. Not published to the host. Health check. |
| `migrate` | the server image, command `bobos-admin migrate --wait 120` | Waits for Postgres itself, runs once, then exits. The server starts only after it succeeds. |
| `server` | the server image | Published on `${BOBOS_BIND:-127.0.0.1}:${BOBOS_PORT:-7700}`. Mounts the engine socket, and runs as root because rootless Podman gives the socket only to the container's root user. Health check on `/v1/health`. Restarts unless stopped. |

The compose project name is the stack name (`COMPOSE_PROJECT_NAME`, default `bobos`). Resource names keep the form the server uses today (`<stack>-sbx-*` for sandboxes), so the existing clean-up logic stays valid.

Settings in `.env`:

| Variable | Required | Meaning |
|---|---|---|
| `BOBOS_VERSION` | yes | The image tag for both images. |
| `BOBOS_API_TOKEN` | yes | The bearer token of the API. Created with `bobos-admin token create`. |
| `BOBOS_VAULT_KEY` | yes | The key that encrypts secret values. Created with `bobos-admin vault create-key`. It lives on the server only. |
| `POSTGRES_PASSWORD` | yes | The database password. |
| `BOBOS_ENGINE_SOCKET` | yes | The path of the Podman or Docker socket on the host. |
| `BOBOS_BIND`, `BOBOS_PORT` | no | Where the API listens. Default `127.0.0.1:7700`. |
| `BOBOS_SERVER_IMAGE`, `BOBOS_SANDBOX_IMAGE` | yes | Full image references. `.env.example` sets both from `BOBOS_VERSION`. Change them to use another registry or a mirror. |
| `BOBOS_SANDBOX_BACKEND` | no | `native` (default) or `agno`. |
| `BOBOS_FAKE_BOB` | no | `1` runs sessions with fake Bob. For tests. |
| `BOBOS_EGRESS_BLOCK` | no | IPv4 addresses or CIDRs, comma separated, that no sandbox reaches in any network mode: the server's public and VPN addresses, internal networks. `bobos local up` adds the machine's own addresses on every run. |
| `BOBOS_SANDBOX_TMP_SIZE` | no | Size of `/tmp` in a sandbox. Default `1g`. |
| `BOBOS_ENV_REGISTRIES` | no | Registry hosts an environment's `image:` may come from. Empty: any. |
| `BOBOS_ENV_ALLOW_URL_PACKAGES` | no | `1` allows URL, repository and path packages in environments. |
| `BOBOS_SERVER_MEMORY`, `BOBOS_SERVER_PIDS`, `BOBOS_POSTGRES_MEMORY`, `BOBOS_POSTGRES_PIDS` | no | Container limits. Default `1g`, `512`, `512m`, `256`. |

A secret may also be given as a file: `BOBOS_API_TOKEN_FILE` and `BOBOS_VAULT_KEY_FILE`.

TLS is not part of the bundle. `docs/operate/deploy.md` shows a reverse proxy in front of the server.

## 4. `bobos-admin`

Run as `podman compose exec server bobos-admin <command>`, or with `compose run --rm` when the server is down.

| Command | Does |
|---|---|
| `migrate` | Creates or updates the database schema. Safe to run again. |
| `token create` | Prints a new API token. It does not change the running server: the operator puts it in `.env`. |
| `admin create --name <name>` | Creates an admin key of the installation, for example the first admin, and prints its token. |
| `vault create-key` | Prints a new vault key. |
| `vault rotate-key --new-key-file <f>` | Encrypts every secret again with a new key. |
| `doctor` | Checks the database, the engine socket, the sandbox image and its version, and the configuration. Exit code 0 only if all pass. A `WARN` line (a rootful engine) does not fail it. |
| `backup --out <file>` and `restore --in <file>` | The database content that Bob OS owns, as one file. |
| `version` | The server version and the schema version. |

A secret value is printed only by `token create`, `admin create` and `vault create-key`, once, to stdout.

## 5. The `bobos` CLI

The client keeps `~/.bobos/config.json` (mode 0600): a list of servers, each with `name`, `url` and `token`, and the name of the current one. It never holds a vault key.

| Group | Commands |
|---|---|
| Connection | `login <url> [--name <n>] [--token-stdin]`, `logout [name]`, `servers list`, `servers use <name>`, `servers remove <name>`. `--server <name>` (or `BOBOS_SERVER`) selects a server for one command. `BOBOS_API_URL` and `BOBOS_API_TOKEN` still override everything. |
| Platform | `status`, `usage [--days <n>] [--agent <a>]`, `sandboxes list`, `sandboxes stop <session-id>`, `environments rebuild <name>`, `console` |
| Work | `apply`, `agents`, `environments`, `secrets`, `sessions`: unchanged |
| Local stack | `local up`, `local down [--volumes]`, `local status`, `local logs [-f] [service]`, `local upgrade [--version <v>]`, `local path` |

`bobos local`:

- It runs the same `deploy/compose.yaml` as an operator, with `podman compose` or `docker compose`. The CLI package carries a copy of the bundle for its own version. It also carries the skills of `skills/` for `bobos skills install`.
- State lives in `~/.bobos/local/<stack>/`: the compose files and a `.env` (mode 0600) with a generated token, vault key and database password.
- `local up` pulls the images for the CLI's version, starts the stack, waits for health, and adds the stack as the server `local` (or `local-<stack>`), and makes it current if no server is current.
- `--stack <name>` (or `BOBOS_STACK`) names a second local stack. `--port`, `--fake-bob`, `--backend` and `--version` stay.
- `local up --build` builds the images from a source checkout (`BOBOS_SOURCE`) and tags them locally. This is the developer path. Without it nothing is built.
- `local upgrade` pulls a newer version, runs `migrate`, and restarts the server. Data is kept.
- `bobos up` and `bobos down` stay as aliases of `local up` and `local down`. `--project` selects a project (see `docs/PROJECTS.md`); it is no longer an alias of `--stack`.
- An existing stack that `bobos up` made before this change (plain containers, the vault key in `config.json`) is taken over on the next `local up`: the same volumes, the same token and the same vault key, moved into the new `.env`. Its secrets stay readable.

New API for the platform commands, under `/v1`, with the same token and redaction:

| Call | Result |
|---|---|
| `GET /v1/status` | `{"version", "sandbox_image", "sandbox_backend", "stack", "engine", "database", "sessions": {"running", "idle", "awaiting_approval"}, "sandboxes": {"running"}}` |
| `GET /v1/usage?days=&agent=` | `{"totals": {"sessions", "turns", "cost"}, "by_agent": [...], "by_day": [...]}` |
| `GET /v1/sandboxes` | `{"sandboxes": [{"session_id", "agent", "state", "started_at", "containers": [...]}]}` |
| `POST /v1/sandboxes/{session_id}/stop` | Stops the sandbox of a session. The session becomes `idle` with reason `interrupted`. |
| `POST /v1/environments/{name}/rebuild` | Builds the environment image again. |

## 6. The pipeline (GitHub Actions)

| Workflow | Trigger | Does |
|---|---|---|
| `ci.yml` | every pull request, and pushes to `main` | Lint and tests for `cli`, `console`, `server`, `runtime` and `sandbox`. Server tests run against a Postgres service. |
| `images.yml` | pushes to `main`, tags `v*`, and manually | Builds both images for both platforms and pushes them to GHCR with the tags from section 2. Scans them for known vulnerabilities and attaches provenance. On a pull request it builds without pushing. |
| `e2e.yml` | after `images.yml`, and manually | Starts the deployment bundle from `deploy/` on the runner with the images just built and fake Bob, then runs `e2e/api-smoke.sh` and the acceptance script. This is also the first test on Docker. |
| `release.yml` | tags `v*` | Checks that the tag equals `VERSION`. Publishes a GitHub release with `bobos-deploy-<version>.tar.gz`, the CLI package (`bobos-<version>.tgz`) and notes. Moves `latest`. |
| `deploy.yml` | manually, with a version and a target | Deploys a released version to a host over SSH: copies the bundle, pulls the images, runs `migrate`, restarts, and runs `bobos-admin doctor`. The host, the user and the key are repository secrets of a GitHub environment that requires approval. |

Rules: no workflow prints a secret. Third-party actions are pinned to a commit. The registry login uses the workflow's own token with `packages: write`, and only in the jobs that push.

## 7. Phases

**Phase 1 (this work).** Everything above. The server still starts sandbox containers through the engine socket.

**Phase 2 (planned, not in this work).** The sandbox runner: a service that polls the server for turns and owns the engine socket, as the worker of Claude Managed Agents does. The server then needs no socket, and sandboxes can run on other hosts. `deploy/compose.sandboxes.yaml` becomes its bundle, and runners get a key of their own in place of the API token.

## 8. Writers

| Part | Paths | Writer |
|---|---|---|
| Server and bundle | `server/`, `images/`, `deploy/`, `VERSION`, `docs/CONTRACTS.md` | `dist-server` |
| CLI | `cli/` | `dist-cli` |
| Pipeline | `.github/`, `e2e/` | `dist-ci` |

Each writer works in its own checkout on its own branch, cut from `distribution`. The orchestrator merges.
