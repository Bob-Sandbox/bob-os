#!/bin/sh
# Apply the Bob OS patches to an installed agno 3.2.0.
#
# Usage: apply.sh <site-packages directory>
#
# Safe to run twice: a patch that is already applied is skipped. A patch that
# neither applies nor is already applied stops the script with exit code 1,
# before it changes any file of that patch.
set -eu

if [ "$#" -ne 1 ]; then
    echo "usage: $0 <site-packages directory>" >&2
    exit 2
fi
site="$1"
here="$(cd "$(dirname "$0")" && pwd)"

if [ ! -f "$site/agno/sandbox/runtime.py" ]; then
    echo "error: $site has no agno/sandbox/runtime.py; is agno installed there?" >&2
    exit 1
fi
version="$(ls -d "$site"/agno-*.dist-info 2>/dev/null | sed -n 's/.*agno-\(.*\)\.dist-info/\1/p' | head -1)"
if [ "$version" != "3.2.0" ]; then
    echo "error: these patches are for agno 3.2.0, found '${version:-unknown}' in $site" >&2
    exit 1
fi

for patch_file in "$here"/*.patch; do
    name="$(basename "$patch_file")"
    if patch -p1 -d "$site" --dry-run -R -f -s < "$patch_file" >/dev/null 2>&1; then
        echo "already applied: $name"
    elif patch -p1 -d "$site" --dry-run -f -s < "$patch_file" >/dev/null 2>&1; then
        patch -p1 -d "$site" -f -s < "$patch_file"
        echo "applied: $name"
    else
        echo "error: $name does not apply to $site/agno and is not already applied:" >&2
        patch -p1 -d "$site" --dry-run -f < "$patch_file" >&2 || true
        exit 1
    fi
done
# Compiled files of the old sources would hide nothing, but remove them so a reader is not misled.
find "$site/agno/sandbox" "$site/agno/agents" -name '*.pyc' -path '*__pycache__*' -delete 2>/dev/null || true
