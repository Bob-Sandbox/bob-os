#!/bin/sh
# Stop the Bob OS stack that e2e/dev-up.sh started. Removes only resources named after the project.
#
# Usage: e2e/dev-down.sh [--volumes]
#   --volumes also removes the database, the checkpoints, the sandbox volumes (native: the
#   session volumes <project>-sbx-<session>-work/-home) and the saved token.
# Environment: BOBOS_PROJECT (default bobos), BOBOS_ENGINE, BOBOS_STATE (as for dev-up.sh).
set -eu

project="${BOBOS_PROJECT:-bobos}"
state_dir="${BOBOS_STATE:-$HOME/.bobos-dev}"
engine="${BOBOS_ENGINE:-}"
if [ -z "$engine" ]; then
    if command -v podman >/dev/null 2>&1; then engine=podman; else engine=docker; fi
fi
e() { "$engine" "$@"; }

# The server first, so no new sandboxes start; then the sandboxes it made and Postgres.
e rm -f "$project-server" >/dev/null 2>&1 || true
sandboxes="$(e ps -aq --filter "name=^$project-sbx-")"
[ -n "$sandboxes" ] && e rm -f $sandboxes >/dev/null
e rm -f "$project-postgres" >/dev/null 2>&1 || true
# Sandbox networks: agno's shared <project>-sbx-net, native's per-turn <project>-sbx-<session>-<n>-net.
networks="$(e network ls --format '{{.Name}}' | grep "^$project-sbx-" || true)"
[ -n "$networks" ] && e network rm -f $networks >/dev/null
e network rm "$project" >/dev/null 2>&1 || true

if [ "${1:-}" = "--volumes" ]; then
    volumes="$(e volume ls -q --filter "name=^$project-sbx-")"
    [ -n "$volumes" ] && e volume rm -f $volumes >/dev/null
    e volume rm -f "$project-pgdata" "$project-checkpoints" >/dev/null 2>&1 || true
    rm -f "$state_dir/$project.env"
fi
echo "Bob OS ($project) is down"
