#!/bin/sh
# Build a Bob OS image from this checkout. Called by images/server/build.sh and
# images/sandbox/build.sh; see images/README.md.
#
#   images/build.sh <server|sandbox> [--push] [--platform <list>] [image-ref]
#
# image-ref  default ${BOBOS_REGISTRY}bobos-<image>:${BOBOS_TAG:-<VERSION>}, where BOBOS_REGISTRY
#            is empty or ends with a slash (for example ghcr.io/bob-sandbox/).
# --platform for example linux/amd64,linux/arm64. --push pushes the result. Either one builds with
#            `docker buildx build`; without them the engine builds for this machine and keeps
#            the image locally.
# Environment: BOBOS_ENGINE=podman|docker (default: podman if found, else docker).
#              BOBOS_SANDBOX_TARGET=native|agno (sandbox only; default native, the published image).
#              BOBOS_AGNO_PATCHES=1 (server only): the server for the agno backend.
#              BOB_VERSION: the @ibm/bob version of the sandbox (default in the Containerfile).
#              VCS_REF, BUILD_DATE, SOURCE_URL: OCI labels (default: from git and the clock).
set -eu

image="${1:?usage: images/build.sh <server|sandbox> [--push] [--platform <list>] [image-ref]}"
shift
root="$(cd "$(dirname "$0")/.." && pwd)"
version="$(tr -d ' \n' < "$root/VERSION")"
push=""; platform=""; ref=""
while [ "$#" -gt 0 ]; do
    case "$1" in
        --push) push=1 ;;
        --platform) platform="${2:?--platform needs a value}"; shift ;;
        --platform=*) platform="${1#--platform=}" ;;
        -*) echo "error: unknown option $1" >&2; exit 2 ;;
        *) ref="$1" ;;
    esac
    shift
done

target=""; suffix=""
case "$image" in
    server) [ "${BOBOS_AGNO_PATCHES:-0}" = 1 ] && suffix="-agno" ;;
    sandbox)
        target="${BOBOS_SANDBOX_TARGET:-native}"
        case "$target" in native) ;; agno) suffix="-agno" ;; *) echo "error: BOBOS_SANDBOX_TARGET must be native or agno" >&2; exit 2 ;; esac ;;
    *) echo "error: the image is server or sandbox, not $image" >&2; exit 2 ;;
esac
ref="${ref:-${BOBOS_REGISTRY:-}bobos-$image:${BOBOS_TAG:-$version}$suffix}"

# A small context with the repository layout and only what the Containerfiles copy
# (no virtualenvs, node_modules, tests or caches).
context="$(mktemp -d)"
trap 'rm -rf "$context"' EXIT
mkdir -p "$context/runtime"
cp "$root/VERSION" "$context/"
cp -R "$root/runtime/agno-patches" "$root/runtime/vendor" "$root/runtime/bobos_agent" "$root/runtime/nodump" "$context/runtime/"
cp "$root/runtime/pyproject.toml" "$root/runtime/README.md" "$context/runtime/"
mkdir -p "$context/sandbox"
cp -R "$root/sandbox/bobos_sandbox" "$context/sandbox/"
cp "$root/sandbox/pyproject.toml" "$root/sandbox/README.md" "$context/sandbox/"
if [ "$image" = server ]; then
    mkdir -p "$context/server" "$context/images/server" "$context/console"
    cp -R "$root/server/src" "$context/server/"
    cp "$root/server/pyproject.toml" "$root/server/README.md" "$context/server/"
    cp "$root/images/server/entrypoint.sh" "$context/images/server/"
    for f in package.json package-lock.json tsconfig.json vite.config.ts index.html public src; do
        cp -R "$root/console/$f" "$context/console/"
    done
    cp -R "$root/examples" "$context/"
fi
find "$context" \( -name '__pycache__' -o -name '.venv' -o -name 'node_modules' \) -type d -prune -exec rm -rf {} +

file="$root/images/$image/Containerfile"
args="--tag $ref --build-arg BOBOS_VERSION=$version"
args="$args --build-arg VCS_REF=${VCS_REF:-$(git -C "$root" rev-parse --short HEAD 2>/dev/null || echo unknown)}"
args="$args --build-arg BUILD_DATE=${BUILD_DATE:-$(date -u +%Y-%m-%dT%H:%M:%SZ)}"
[ -n "${SOURCE_URL:-}" ] && args="$args --build-arg SOURCE_URL=$SOURCE_URL"
[ -n "${BOB_VERSION:-}" ] && args="$args --build-arg BOB_VERSION=$BOB_VERSION"
[ -n "$target" ] && args="$args --target $target"
[ "$image" = server ] && args="$args --build-arg AGNO_PATCHES=${BOBOS_AGNO_PATCHES:-0}"

if [ -n "$push$platform" ]; then
    [ -n "$platform" ] && args="$args --platform $platform"
    [ -n "$push" ] && args="$args --push"
    echo "building $ref with docker buildx (version $version)"
    # shellcheck disable=SC2086 # the arguments hold no spaces
    docker buildx build --file "$file" $args "$context"
else
    engine="${BOBOS_ENGINE:-}"
    if [ -z "$engine" ]; then
        if command -v podman >/dev/null 2>&1; then engine=podman
        elif command -v docker >/dev/null 2>&1; then engine=docker
        else echo "error: neither podman nor docker is installed; set BOBOS_ENGINE" >&2; exit 1
        fi
    fi
    echo "building $ref with $engine (version $version)"
    # shellcheck disable=SC2086
    "$engine" build --file "$file" $args "$context"
fi
echo "built $ref"
