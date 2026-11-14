#!/bin/sh
# Build the Bob OS server image: images/server/build.sh [--push] [--platform <list>] [image-ref]
# Default ref bobos-server:<VERSION> (bobos-server:<VERSION>-agno with BOBOS_AGNO_PATCHES=1).
# All options and settings: images/build.sh and images/README.md.
exec sh "$(dirname "$0")/../build.sh" server "$@"
