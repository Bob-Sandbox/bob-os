#!/bin/sh
# With no arguments the container runs the server. With arguments it runs them as a command, so
# `<engine> run --rm <image> bobos-admin token create` works without --entrypoint.
# podman-remote reads CONTAINER_HOST, docker reads DOCKER_HOST: one set alone sets the other.
set -eu
if [ -z "${CONTAINER_HOST:-}" ] && [ -n "${DOCKER_HOST:-}" ]; then
    export CONTAINER_HOST="$DOCKER_HOST"
fi
if [ -z "${DOCKER_HOST:-}" ] && [ -n "${CONTAINER_HOST:-}" ]; then
    export DOCKER_HOST="$CONTAINER_HOST"
fi
if [ "$#" -eq 0 ]; then
    exec bobos-server
fi
exec "$@"
