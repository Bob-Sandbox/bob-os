#!/bin/sh
# Build the sandbox images into the local Docker engine, for the integration tests in ci.yml.
# It does not push anything.
#
#   .github/scripts/build-local-images.sh <tag>
#
# Produces localhost/bobos-sandbox:<tag> (the agno image, Agno patched) and
# localhost/bobos-sandbox-native:<tag> (the published sandbox image).
set -eu
tag="$1"
root="$(cd "$(dirname "$0")/../.." && pwd)"
version="$("$root/.github/scripts/version.sh")"
layout="$("$root/.github/scripts/sandbox-layout.sh")"
cd "$root"

case "$layout" in
    single)
        docker build --file images/sandbox/Containerfile --target agno \
            --build-arg "BOBOS_VERSION=$version" --tag "localhost/bobos-sandbox:$tag" .
        docker build --file images/sandbox/Containerfile --target native \
            --build-arg "BOBOS_VERSION=$version" --tag "localhost/bobos-sandbox-native:$tag" .
        ;;
    layered)
        docker build --file images/sandbox/Containerfile \
            --build-arg "BOBOS_VERSION=$version" --tag "localhost/bobos-sandbox:$tag" .
        docker build --file images/sandbox-native/Containerfile \
            --build-arg "BASE_IMAGE=localhost/bobos-sandbox:$tag" \
            --build-context runtime=runtime --build-context sandbox=sandbox \
            --tag "localhost/bobos-sandbox-native:$tag" images/sandbox-native
        ;;
esac
