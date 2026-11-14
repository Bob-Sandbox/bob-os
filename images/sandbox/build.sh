#!/bin/sh
# Build the Bob OS sandbox image: images/sandbox/build.sh [--push] [--platform <list>] [image-ref]
# Default ref bobos-sandbox:<VERSION>, target native (the published image).
# BOBOS_SANDBOX_TARGET=agno builds the image of the agno backend, bobos-sandbox:<VERSION>-agno.
# All options and settings: images/build.sh and images/README.md.
exec sh "$(dirname "$0")/../build.sh" sandbox "$@"
