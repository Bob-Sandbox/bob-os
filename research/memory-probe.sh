#!/bin/sh
# Probe: can real Bob Shell use a memory store folder at <workspace>/.bobos/memory/<store>/
# when git excludes it? (SPEC "Memory", open point "Bob's search"; plan claim 2.3.)
#
# Usage: BOB_API_KEY=... research/memory-probe.sh
# Costs a few cents of Bob credits. Needs `bob` (the version in images/sandbox, 2.1.0).
# Prints PASS or FAIL for each check, and keeps Bob's answer in $out/answer.txt.
set -eu

[ -n "${BOB_API_KEY:-}" ] || { echo "error: set BOB_API_KEY" >&2; exit 2; }
out="$(mktemp -d)"
repo="$out/repo"
mkdir -p "$repo" && cd "$repo"
git init -q
printf 'Project readme. Marker ZEBRA-42.\n' > README.md
git add README.md
git -c user.email=probe@example.com -c user.name=probe commit -qm init
mkdir -p .bobos/memory/notes
printf 'Conventions: use tabs. Marker ZEBRA-42.\n' > .bobos/memory/notes/conventions.md
echo ".bobos/memory/" >> .git/info/exclude

bob run --trust --max-cost 1 --max-turns 20 --disable-mcp --workspace "$repo" \
  "Do these steps with your file tools only. Do not run shell commands.
1) List the files in the folder .bobos/memory/notes/ with your list files tool.
2) Search the whole workspace for the text ZEBRA-42 with your search tool. Name every file that contains it.
3) Read .bobos/memory/notes/conventions.md.
4) Create .bobos/memory/notes/lessons/probe.md with the text 'probe ok'.
5) Edit .bobos/memory/notes/conventions.md: add a line 'edited by probe'.
Then report each step in one line, starting with the step number." \
  > "$out/answer.txt" 2> "$out/stderr.txt" || echo "warning: bob exited with $?"

check() { if eval "$2"; then echo "PASS $1"; else echo "FAIL $1"; fi; }
check "write: lessons/probe.md exists"  '[ "$(cat .bobos/memory/notes/lessons/probe.md 2>/dev/null)" = "probe ok" ]'
check "edit: conventions.md changed"    'grep -q "edited by probe" .bobos/memory/notes/conventions.md'
check "list: Bob named conventions.md"  'grep -q "conventions.md" "$out/answer.txt"'
check "search: Bob found the memory file" 'grep -iE "^ *\**2" "$out/answer.txt" | grep -q "conventions"'
check "git: memory is not in git status" '! git status --porcelain | grep -q ".bobos"'
echo "Bob's answer: $out/answer.txt (stderr: $out/stderr.txt)"
