#!/bin/sh
# Print the Bob OS version: the content of the VERSION file at the repository root
# (docs/DISTRIBUTION.md section 2: the one version source).
#
#   .github/scripts/version.sh
set -eu
root="$(cd "$(dirname "$0")/../.." && pwd)"
if [ ! -f "$root/VERSION" ]; then
    echo "error: $root/VERSION is missing" >&2
    exit 1
fi
version="$(tr -d ' \t\r\n' < "$root/VERSION")"
case "$version" in
    [0-9]*.[0-9]*.[0-9]*) ;;
    *) echo "error: VERSION is not a version: '$version'" >&2; exit 1 ;;
esac
printf '%s\n' "$version"
