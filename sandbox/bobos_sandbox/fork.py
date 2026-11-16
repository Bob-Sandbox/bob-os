"""Copy one session's volumes to a new session: a fork. Runs in a short-lived helper container.

    python -I -m bobos_sandbox.fork <conversation: 1 or 0>

The manager (`SandboxManager.fork`) mounts the source session's workspace volume at `/src/work`
and its home volume at `/src/home`, both read-only, and the new session's volumes at `/workspace`
and the home folder. The helper has no network, no secrets and no capabilities.

- **Workspace.** Copied whole with `cp -a`: the repository with every change and every
  uncommitted file. With a repository, Bob works in `/workspace/repository`, and the dot entries
  beside it (a `.repository.partial` left by a failed clone, or a file that a command put there)
  are not part of the session's work and are left out. Without a repository, `/workspace` is the
  checkout itself and is copied with everything in it.
- **Home folder.** Only an allow-list, never the whole folder. The home volume can hold secret
  values that a turn left there: Bob's own secret store (`.bob/settings/auth-secrets.json`, MCP
  OAuth tokens), its logs, and any file a command wrote. The next turn rebuilds everything that
  is left out (`bobos_agent.materialize`). What is copied:
  - `.bobos/native-session.json`, the session data that the runner falls back on when the host
    has none (a new session has none): the workspace record and Bob's conversation id. The
    usage totals are removed. Without the conversation, Bob's conversation id is removed too.
  - `.bobos/installed.json`, so the next turn still knows which subagent files Bob OS wrote.
  - With the conversation: Bob's conversation store (`BOB_STATE_KEPT` of materialize, without
    the logs) and the fake Bob's store (`.bobos/fake-bob.json`).

A path that is a symbolic link, or not a plain file or folder, is never copied from the home
folder. The new session's first turn moves the copied workspace to its own branch
(`Workspace.prepare`). The helper writes one JSON line with what it copied.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

from bobos_agent.materialize import BOB_STATE_KEPT

SRC_WORK = Path("/src/work")
SRC_HOME = Path("/src/home")
REPOSITORY_DIR = "repository"
STATE_FILE = ".bobos/native-session.json"
INSTALLED_FILE = ".bobos/installed.json"
FAKE_BOB_FILE = ".bobos/fake-bob.json"
# Bob's conversation store in `$HOME/.bob`; the logs are not needed to resume.
CONVERSATION = tuple(name for name in BOB_STATE_KEPT if name != "logs")
# Session data keys (bobos_agent.turn; not imported, so the helper does not load bob-agent-sdk).
SESSION_KEY, CWD_KEY, WORKSPACE_KEY, USAGE_KEY, LOST_KEY = (
    "bob_session_id", "bob_session_cwd", "bobos", "bobos_usage", "bob_session_lost")
CONVERSATION_KEYS = (SESSION_KEY, CWD_KEY, LOST_KEY)
STATE_LIMIT = 1024 * 1024


def _cp(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["cp", "-a", "--", str(source), str(target)], check=True)


def _plain(path: Path) -> str | None:
    """`file` or `dir` for a plain file or folder that is not a symbolic link, else None."""
    try:
        mode = os.lstat(path).st_mode
    except OSError:
        return None
    if stat.S_ISREG(mode):
        return "file"
    if stat.S_ISDIR(mode):
        return "dir"
    return None


def copy_workspace(source: Path, target: Path) -> List[str]:
    """Every entry of the workspace; with a repository, not the dot entries beside it."""
    with_repository = _plain(source / REPOSITORY_DIR) == "dir" and _plain(source / ".git") is None
    copied = []
    for entry in sorted(os.listdir(source)):
        if with_repository and entry.startswith("."):
            continue
        _cp(source / entry, target / entry)
        copied.append(entry)
    return copied


def session_data(raw: Any, conversation: bool) -> Dict[str, Any] | None:
    """The new session's data from the source's: its keys only, no usage, and without the
    conversation no conversation id."""
    if not isinstance(raw, dict):
        return None
    dropped = (USAGE_KEY,) + (() if conversation else CONVERSATION_KEYS)
    keep = (SESSION_KEY, CWD_KEY, WORKSPACE_KEY, USAGE_KEY, LOST_KEY)
    return {k: v for k, v in raw.items() if k in keep and k not in dropped}


def copy_home(source: Path, target: Path, conversation: bool) -> List[str]:
    copied = []
    if _plain(source / ".bobos") == "dir":
        state = source / STATE_FILE
        if _plain(state) == "file" and state.stat().st_size <= STATE_LIMIT:
            try:
                data = session_data(json.loads(state.read_text()), conversation)
            except (OSError, ValueError):
                data = None
            if data is not None:
                (target / ".bobos").mkdir(parents=True, exist_ok=True)
                (target / STATE_FILE).write_text(json.dumps(data))
                copied.append(STATE_FILE)
        names = [INSTALLED_FILE] + ([FAKE_BOB_FILE] if conversation else [])
        for name in names:
            if _plain(source / name) == "file":
                _cp(source / name, target / name)
                copied.append(name)
    if conversation and _plain(source / ".bob") == "dir":
        for name in CONVERSATION:
            path = source / ".bob" / name
            if _plain(path) is not None:
                _cp(path, target / ".bob" / name)
                copied.append(f".bob/{name}")
    return copied


def main(argv: List[str]) -> int:
    if len(argv) != 1 or argv[0] not in ("0", "1"):
        print("usage: python -m bobos_sandbox.fork <conversation: 1 or 0>", file=sys.stderr)
        return 2
    home = Path(os.environ.get("HOME") or "/home/bob")
    workspace = Path(os.environ.get("BOBOS_WORKSPACE") or "/workspace")
    try:
        work = copy_workspace(SRC_WORK, workspace)
        kept = copy_home(SRC_HOME, home, argv[0] == "1")
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"bobos fork: the copy failed: {error}", file=sys.stderr)
        return 1
    print(json.dumps({"workspace": work, "home": kept}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
