#!/bin/sh
# Build the Bob OS server image with Podman or Docker.
#
# Usage: images/server/build.sh [tag]
#   tag defaults to bobos-server:<server version>, for example bobos-server:0.1.0.
# Environment: BOBOS_ENGINE=podman|docker picks the engine (default: podman if found, else docker).
#              BOBOS_AGNO_PATCHES=1 applies the Agno patches (needed only for BOBOS_SANDBOX_BACKEND=agno).
#              Without it the image has Agno 3.2.0 exactly as released.
set -eu

root="$(cd "$(dirname "$0")/../.." && pwd)"
version="$(sed -n 's/^version = "\(.*\)"/\1/p' "$root/server/pyproject.toml" | head -1)"
tag="${1:-bobos-server:$version}"

engine="${BOBOS_ENGINE:-}"
if [ -z "$engine" ]; then
    if command -v podman >/dev/null 2>&1; then engine=podman
    elif command -v docker >/dev/null 2>&1; then engine=docker
    else echo "error: neither podman nor docker is installed; set BOBOS_ENGINE" >&2; exit 1
    fi
fi

# A small build context: only what the image needs (no virtualenvs, tests or caches).
context="$(mktemp -d)"
trap 'rm -rf "$context"' EXIT
mkdir -p "$context/runtime" "$context/sandbox" "$context/server" "$context/images/server"
cp -R "$root/runtime/agno-patches" "$root/runtime/vendor" "$root/runtime/bobos_agent" "$context/runtime/"
cp "$root/runtime/pyproject.toml" "$root/runtime/README.md" "$context/runtime/"
cp -R "$root/sandbox/bobos_sandbox" "$context/sandbox/"
cp "$root/sandbox/pyproject.toml" "$root/sandbox/README.md" "$context/sandbox/"
cp -R "$root/server/src" "$context/server/"
cp "$root/server/pyproject.toml" "$context/server/"
cp "$root/server/README.md" "$context/server/" 2>/dev/null || echo "# Bob OS server" > "$context/server/README.md"
cp "$root/images/server/entrypoint.sh" "$context/images/server/"
# The console's sources; the image builds them (no node_modules or dist from this machine).
mkdir -p "$context/console"
for f in package.json package-lock.json tsconfig.json vite.config.ts index.html public src; do
    cp -R "$root/console/$f" "$context/console/"
done
find "$context" \( -name '__pycache__' -o -name '.venv' \) -type d -prune -exec rm -rf {} +

echo "building $tag with $engine"
"$engine" build --file "$root/images/server/Containerfile" --tag "$tag" \
    --build-arg "AGNO_PATCHES=${BOBOS_AGNO_PATCHES:-0}" "$context"
