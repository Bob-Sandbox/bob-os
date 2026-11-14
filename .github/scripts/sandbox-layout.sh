#!/bin/sh
# Print how the sandbox image is built. This is the one place the pipeline decides it.
#
#   single   images/sandbox/Containerfile has the stages `agno` and `native`; the published
#            image is `--target native`. Build context: the repository root.
#   layered  the older layout: images/sandbox/Containerfile is the base, and
#            images/sandbox-native/Containerfile builds FROM it (build contexts runtime/ and sandbox/).
set -eu
root="$(cd "$(dirname "$0")/../.." && pwd)"
if [ -f "$root/images/sandbox-native/Containerfile" ]; then
    echo layered
elif grep -Eqi '^FROM .* AS native\b' "$root/images/sandbox/Containerfile"; then
    echo single
else
    echo "error: images/sandbox/Containerfile has no 'native' stage and images/sandbox-native/ is missing" >&2
    exit 1
fi
