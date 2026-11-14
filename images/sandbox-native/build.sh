#!/bin/sh
# Build the native sandbox image bobos-sandbox-native:<tag> on top of bobos-sandbox:<tag>.
#
#   images/sandbox-native/build.sh [tag]        # default tag: 0.1.0
#
# BASE_IMAGE overrides the base (default bobos-sandbox:<tag>, built by images/sandbox/build.sh).
# BOBOS_ENGINE picks the engine CLI (default: podman, else docker).
set -eu
TAG="${1:-0.1.0}"
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
ENGINE="${BOBOS_ENGINE:-$(command -v podman >/dev/null 2>&1 && echo podman || echo docker)}"
BASE_IMAGE="${BASE_IMAGE:-bobos-sandbox:$TAG}"

if ! "$ENGINE" image inspect "$BASE_IMAGE" >/dev/null 2>&1; then
    echo "Base image $BASE_IMAGE not found. Build it with images/sandbox/build.sh $TAG, or set BASE_IMAGE." >&2
    exit 1
fi

"$ENGINE" build \
    --build-arg "BASE_IMAGE=$BASE_IMAGE" \
    --build-context "runtime=$ROOT/runtime" \
    --build-context "sandbox=$ROOT/sandbox" \
    --label "io.bobos.image=sandbox-native" \
    --label "io.bobos.base=$BASE_IMAGE" \
    -t "bobos-sandbox-native:$TAG" \
    -f "$HERE/Containerfile" "$HERE"
echo "Built bobos-sandbox-native:$TAG on $BASE_IMAGE"
