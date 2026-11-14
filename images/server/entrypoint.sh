#!/bin/sh
# podman-remote reads CONTAINER_HOST; the contract names DOCKER_HOST. Accept either.
set -eu
if [ -z "${CONTAINER_HOST:-}" ] && [ -n "${DOCKER_HOST:-}" ]; then
    export CONTAINER_HOST="$DOCKER_HOST"
fi
exec bobos-server "$@"
