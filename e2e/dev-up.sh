#!/bin/sh
# Start the whole Bob OS stack of CONTRACTS section 1 with plain engine commands (no compose).
# `bobos up` does the same steps; keep the two in step.
#
# Usage: e2e/dev-up.sh [--fake-bob]
# Environment:
#   BOBOS_PROJECT  name prefix of every resource (default bobos)   e.g. bobos-dev
#   BOBOS_PORT     host port of the API on 127.0.0.1 (default 7700)
#   BOBOS_VERSION  image version (default: the VERSION file at the repository root)
#   BOBOS_ENGINE   podman or docker (default: podman if found)
#   BOBOS_STATE    folder for the generated token and keys (default ~/.bobos-dev)
#   BOBOS_DEPLOYMENT_POLL_SECONDS  passed to the server when set (e2e/run.sh waits for it)
#   BOBOS_SANDBOX_BACKEND  native (default: bobos_sandbox, unpatched Agno, image bobos-sandbox:<v>)
#                  or agno (Agno's sandbox: image bobos-sandbox:<v>-agno, server image
#                  bobos-server:<v>-agno built with the Agno patches)
# Prints the API URL; the token is in $BOBOS_STATE/<project>.env (mode 0600).
set -eu

root="$(cd "$(dirname "$0")/.." && pwd)"
project="${BOBOS_PROJECT:-bobos}"
port="${BOBOS_PORT:-7700}"
version="${BOBOS_VERSION:-$(tr -d ' \t\r\n' < "$root/VERSION")}"
state_dir="${BOBOS_STATE:-$HOME/.bobos-dev}"
fake_bob=0
[ "${1:-}" = "--fake-bob" ] && fake_bob=1

engine="${BOBOS_ENGINE:-}"
if [ -z "$engine" ]; then
    if command -v podman >/dev/null 2>&1; then engine=podman; else engine=docker; fi
fi
e() { "$engine" "$@"; }

backend="${BOBOS_SANDBOX_BACKEND:-native}"
case "$backend" in
    native) server_image="bobos-server:$version";      sandbox_image="bobos-sandbox:$version";      target=native; patches=0 ;;
    agno)   server_image="bobos-server:$version-agno"; sandbox_image="bobos-sandbox:$version-agno"; target=agno;   patches=1 ;;
    *) echo "error: BOBOS_SANDBOX_BACKEND must be native or agno" >&2; exit 1 ;;
esac

# 1. Images. Build what is missing (one sandbox Containerfile; the target picks native or agno).
e image inspect "$sandbox_image" >/dev/null 2>&1 || \
    BOBOS_ENGINE="$engine" BOBOS_SANDBOX_TARGET="$target" BOBOS_TAG="$version" sh "$root/images/sandbox/build.sh" "$sandbox_image"
e image inspect "$server_image" >/dev/null 2>&1 || \
    BOBOS_ENGINE="$engine" BOBOS_AGNO_PATCHES="$patches" BOBOS_TAG="$version" sh "$root/images/server/build.sh" "$server_image"
# Podman stores local builds as localhost/<name>; the server must name the image the engine knows.
sandbox_ref="$(e image inspect --format '{{index .RepoTags 0}}' "$sandbox_image")"

# 2. Secrets: the API token, the vault key and the database password, made once per project.
mkdir -p "$state_dir" && chmod 0700 "$state_dir"
state="$state_dir/$project.env"
if [ ! -f "$state" ]; then
    umask 077
    {
        echo "BOBOS_API_TOKEN=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')"
        # A Fernet key is 32 random bytes in URL-safe base64.
        echo "BOBOS_VAULT_KEY=$(head -c 32 /dev/urandom | base64 | tr '+/' '-_')"
        echo "BOBOS_PG_PASSWORD=$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')"
    } > "$state"
fi
# shellcheck source=/dev/null
. "$state"

# 3. Network and volumes.
e network inspect "$project" >/dev/null 2>&1 || e network create "$project" >/dev/null
e volume inspect "$project-pgdata" >/dev/null 2>&1 || e volume create "$project-pgdata" >/dev/null
e volume inspect "$project-checkpoints" >/dev/null 2>&1 || e volume create "$project-checkpoints" >/dev/null

# 4. Postgres, on the project network only (not published to the host).
if ! e container inspect "$project-postgres" >/dev/null 2>&1; then
    e run -d --name "$project-postgres" --network "$project" \
        -e POSTGRES_USER=bobos -e POSTGRES_PASSWORD="$BOBOS_PG_PASSWORD" -e POSTGRES_DB=bobos \
        -v "$project-pgdata:/var/lib/postgresql/data" \
        docker.io/library/postgres:17 >/dev/null
else
    e start "$project-postgres" >/dev/null
fi
for i in $(seq 1 60); do
    e exec "$project-postgres" pg_isready -U bobos -d bobos >/dev/null 2>&1 && break
    [ "$i" = 60 ] && { echo "error: Postgres did not start" >&2; exit 1; }
    sleep 1
done

# 5. The engine socket, as a path the server container can mount.
#    Podman on macOS/Windows: the socket inside the Podman machine (/run/podman/podman.sock for a
#    rootful machine), which is where containers run. Linux: the host's socket. Docker: docker.sock.
#    The server drives the engine with podman-remote (Podman) or the docker CLI (Docker).
if [ "$engine" = podman ] || e version 2>/dev/null | grep -qi podman; then
    socket="$(podman info --format '{{.Host.RemoteSocket.Path}}')"
    socket="${socket#unix://}"
    server_engine=podman-remote
else
    socket=/var/run/docker.sock
    server_engine=docker
fi

# 6. The server. Secrets go in through an env file, never on the command line.
env_file="$(mktemp)"
trap 'rm -f "$env_file"' EXIT
chmod 0600 "$env_file"
cat > "$env_file" <<ENV
BOBOS_DATABASE_URL=postgresql+psycopg://bobos:$BOBOS_PG_PASSWORD@$project-postgres:5432/bobos
BOBOS_API_TOKEN=$BOBOS_API_TOKEN
BOBOS_VAULT_KEY=$BOBOS_VAULT_KEY
BOBOS_SANDBOX_IMAGE=$sandbox_ref
BOBOS_CHECKPOINT_DIR=/var/lib/bobos/checkpoints
BOBOS_PROJECT=$project
BOBOS_SANDBOX_BACKEND=$backend
BOBOS_ENGINE=$server_engine
DOCKER_HOST=unix:///var/run/docker.sock
CONTAINER_HOST=unix:///var/run/docker.sock
ENV
[ "$fake_bob" = 1 ] && echo "BOBOS_FAKE_BOB=1" >> "$env_file"
[ -n "${BOBOS_DEPLOYMENT_POLL_SECONDS:-}" ] && echo "BOBOS_DEPLOYMENT_POLL_SECONDS=$BOBOS_DEPLOYMENT_POLL_SECONDS" >> "$env_file"
e rm -f "$project-server" >/dev/null 2>&1 || true
# The server does not create the schema itself: migrate first (safe to run again).
e run --rm --network "$project" --env-file "$env_file" "$server_image" bobos-admin migrate
e run -d --name "$project-server" --network "$project" \
    -p "127.0.0.1:$port:7700" \
    --env-file "$env_file" \
    -v "$socket:/var/run/docker.sock" \
    --security-opt label=disable \
    -v "$project-checkpoints:/var/lib/bobos/checkpoints" \
    "$server_image" >/dev/null

# 7. Wait for health.
for i in $(seq 1 60); do
    if curl -fsS "http://127.0.0.1:$port/v1/health" 2>/dev/null; then
        echo
        echo "Bob OS is up: http://127.0.0.1:$port  (token in $state)"
        exit 0
    fi
    sleep 1
done
echo "error: the server did not become healthy; see: $engine logs $project-server" >&2
exit 1
