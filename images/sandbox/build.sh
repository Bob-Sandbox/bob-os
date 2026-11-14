#!/bin/sh
# Build the Bob OS sandbox image with Podman or Docker.
#
# Usage: images/sandbox/build.sh [tag]
#   tag defaults to bobos-sandbox:<runtime version>, for example bobos-sandbox:0.1.0.
# Environment: BOBOS_ENGINE=podman|docker picks the engine (default: podman if found, else docker).
#              BOB_VERSION picks the @ibm/bob version (default 2.1.0).
set -eu

root="$(cd "$(dirname "$0")/../.." && pwd)"
version="$(sed -n 's/^version = "\(.*\)"/\1/p' "$root/runtime/pyproject.toml" | head -1)"
tag="${1:-bobos-sandbox:$version}"

engine="${BOBOS_ENGINE:-}"
if [ -z "$engine" ]; then
    if command -v podman >/dev/null 2>&1; then
        engine=podman
    elif command -v docker >/dev/null 2>&1; then
        engine=docker  # may be a shim for podman; both accept the same build flags here
    else
        echo "error: neither podman nor docker is installed; set BOBOS_ENGINE" >&2
        exit 1
    fi
fi

# A small build context with only what the image needs (no virtualenvs, tests or proof files).
context="$(mktemp -d)"
trap 'rm -rf "$context"' EXIT
mkdir -p "$context/runtime"
cp -R "$root/runtime/agno-patches" "$root/runtime/vendor" "$root/runtime/bobos_agent" "$context/runtime/"
cp "$root/runtime/pyproject.toml" "$context/runtime/"
find "$context" -name '__pycache__' -type d -prune -exec rm -rf {} +

echo "building $tag with $engine"
"$engine" build \
    --file "$root/images/sandbox/Containerfile" \
    --tag "$tag" \
    --build-arg "BOBOS_VERSION=$version" \
    --build-arg "BOB_VERSION=${BOB_VERSION:-2.1.0}" \
    "$context"
echo "built $tag"
