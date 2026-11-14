#!/bin/sh
# Build the sandbox images into the local Docker engine, for the integration tests in ci.yml.
# It does not push anything. See images/README.md for the Containerfile and its targets.
#
#   .github/scripts/build-local-images.sh <tag>
#
# Produces localhost/bobos-sandbox:<tag> (target agno, Agno patched) and
# localhost/bobos-sandbox-native:<tag> (target native, the published sandbox image).
set -eu
tag="$1"
root="$(cd "$(dirname "$0")/../.." && pwd)"
version="$("$root/.github/scripts/version.sh")"
cd "$root"
docker build --file images/sandbox/Containerfile --target agno \
    --build-arg "BOBOS_VERSION=$version" --tag "localhost/bobos-sandbox:$tag" .
docker build --file images/sandbox/Containerfile --target native \
    --build-arg "BOBOS_VERSION=$version" --tag "localhost/bobos-sandbox-native:$tag" .
