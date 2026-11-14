#!/usr/bin/env bash
# Deploy one released Bob OS version on a host with Podman (or Docker), from a release bundle.
# deploy.yml copies this script and the bundle to the host and runs it over SSH.
#
#   deploy-remote.sh --version <v> --bundle <bobos-deploy-<v>.tar.gz> [--path <dir>] [--registry-user <u>]
#
# stdin: an optional registry token for ghcr.io (used with `podman login --password-stdin` and
#        removed again at the end). Empty stdin: no login.
# Environment: BOBOS_COMPOSE  the compose command (default `podman compose`, e.g. `docker compose`)
#              BOBOS_ENGINE   the engine CLI for the registry login (default podman)
#
# The host keeps its own <dir>/.env (made by the operator, see deploy/README.md). This script
# changes only its BOBOS_VERSION line. Each version's bundle is kept in <dir>/releases/<v>/; the
# active compose files are copied to <dir>. On failure the previous version is restored.
# A restore brings back the previous images and compose files; it does not undo a schema change
# that `migrate` made.
set -euo pipefail

die() { echo "error: $*" >&2; exit 1; }
log() { echo "==> $*"; }

dir="$HOME/bobos"
version=""
bundle=""
registry_user="bobos-deploy"
while [ $# -gt 0 ]; do
    case "$1" in
        --path) dir="$2"; shift 2 ;;
        --version) version="$2"; shift 2 ;;
        --bundle) bundle="$2"; shift 2 ;;
        --registry-user) registry_user="$2"; shift 2 ;;
        *) die "unknown argument: $1" ;;
    esac
done
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.]+)?$ ]] || die "not a version: '$version'"
[ -f "$bundle" ] || die "bundle not found: $bundle"
[ -n "$dir" ] || die "empty --path"

read -r -a compose_cmd <<< "${BOBOS_COMPOSE:-podman compose}"
engine="${BOBOS_ENGINE:-podman}"
env_file="$dir/.env"
releases="$dir/releases"
[ -f "$env_file" ] || die "$env_file is missing. Install Bob OS on this host first (deploy/README.md); the workflow never writes .env"

env_get() { sed -n "s/^$1=//p" "$env_file" | tail -1 | sed 's/^"\(.*\)"$/\1/'; }
set_version() {
    if grep -q '^BOBOS_VERSION=' "$env_file"; then
        sed -i "s/^BOBOS_VERSION=.*/BOBOS_VERSION=$1/" "$env_file"
    else
        echo "BOBOS_VERSION=$1" >> "$env_file"
    fi
}
compose() {
    local files=(-f compose.yaml)
    [ -f "$dir/compose.sandboxes.yaml" ] && files+=(-f compose.sandboxes.yaml)
    (cd "$dir" && "${compose_cmd[@]}" "${files[@]}" "$@")
}

# The registry login lasts only for this run.
token="$(cat || true)"
if [ -n "$token" ]; then
    printf '%s' "$token" | "$engine" login ghcr.io --username "$registry_user" --password-stdin >/dev/null
    trap '"$engine" logout ghcr.io >/dev/null 2>&1 || true' EXIT
    log "logged in to ghcr.io"
fi
unset token

bind="$(env_get BOBOS_BIND)"; port="$(env_get BOBOS_PORT)"
case "${bind:-}" in ""|0.0.0.0|::) bind=127.0.0.1 ;; esac
health_url="http://$bind:${port:-7700}/v1/health"

# The image references must follow BOBOS_VERSION (as in .env.example), or changing it does nothing.
for var in BOBOS_SERVER_IMAGE BOBOS_SANDBOX_IMAGE; do
    value="$(env_get "$var")"
    # shellcheck disable=SC2016 # the pattern is the literal text ${BOBOS_VERSION}
    case "$value" in
        *'${BOBOS_VERSION}'*|"") ;;
        *) die "$var in $env_file is '$value'; it must end in :\${BOBOS_VERSION} (see .env.example) so the version can change" ;;
    esac
done

previous="$(env_get BOBOS_VERSION)"
log "deployed now: ${previous:-none}; deploying: $version"

# Keep the active compose files of the previous version, if they are not kept yet.
if [ -n "$previous" ] && [ ! -d "$releases/$previous" ] && [ -f "$dir/compose.yaml" ]; then
    mkdir -p "$releases/$previous"
    cp -p "$dir"/compose*.yaml "$releases/$previous/"
fi

# Unpack the bundle into releases/<version>/.
mkdir -p "$releases"
unpack="$(mktemp -d "$releases/.unpack.XXXXXX")"
tar -xzf "$bundle" -C "$unpack"
[ -f "$unpack/bobos-deploy-$version/compose.yaml" ] || die "the bundle has no bobos-deploy-$version/compose.yaml"
rm -rf "${releases:?}/$version"
mv "$unpack/bobos-deploy-$version" "$releases/$version"
rm -rf "$unpack"

activate() {
    cp -p "$releases/$1"/compose*.yaml "$dir/"
    [ -f "$releases/$1/.env.example" ] && cp -p "$releases/$1/.env.example" "$dir/.env.example"
    [ -f "$releases/$1/README.md" ] && cp -p "$releases/$1/README.md" "$dir/README.md"
    set_version "$1"
}

wait_healthy() {
    for _ in $(seq 1 90); do
        if curl -fsS "$health_url" >/dev/null 2>&1; then return 0; fi
        sleep 2
    done
    return 1
}

# Called in an `if`, where `set -e` does not apply: every step needs its own `|| return 1`.
deploy() {
    activate "$1" || return 1
    log "pull"; compose pull || return 1
    log "migrate"; compose run --rm -T migrate || return 1
    log "start"; compose up -d || return 1
    log "wait for $health_url"; wait_healthy || { echo "the server did not become healthy" >&2; return 1; }
    log "doctor"; compose exec -T server bobos-admin doctor || return 1
    log "version"; compose exec -T server bobos-admin version || return 1
}

if deploy "$version"; then
    echo "$version" > "$dir/deployed-version"
    echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $version" >> "$dir/deploy-history"
    log "Bob OS $version is deployed"
    exit 0
fi

echo "deploy of $version failed" >&2
compose ps -a >&2 || true
compose logs --tail 100 server >&2 || true
if [ -n "$previous" ] && [ "$previous" != "$version" ] && [ -d "$releases/$previous" ]; then
    log "rolling back to $previous"
    activate "$previous"
    compose up -d
    if wait_healthy; then
        echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $previous (rollback from $version)" >> "$dir/deploy-history"
        log "rolled back to $previous"
    else
        echo "rollback to $previous did not become healthy either" >&2
    fi
else
    echo "no previous version to roll back to" >&2
fi
exit 1
