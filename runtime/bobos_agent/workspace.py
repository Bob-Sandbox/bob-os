"""The session's git workspace: clone, session branch, commit, patch and push.

All git commands run with a fixed author (`Bob OS <bobos@localhost>`). A token
for HTTPS remotes comes only from the `GIT_TOKEN` environment variable, through
a credential helper given on the command line. The helper prints the variable
when git asks for it, so the token is never in a URL, in a command line or in
git config on disk.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

AUTHOR_NAME = "Bob OS"
AUTHOR_EMAIL = "bobos@localhost"
REPOSITORY_DIR = "repository"
PATCH_LIMIT = 256 * 1024
_ALLOWED_SCHEMES = ("https", "http", "git")

# Reads the token from the environment when git asks; nothing is stored.
_CREDENTIAL_HELPER = (
    '!f() { test "$1" = get || exit 0; echo "username=${GIT_USERNAME:-x-access-token}"; '
    'echo "password=$GIT_TOKEN"; }; f'
)


class WorkspaceError(RuntimeError):
    """A git step failed. The message never carries the token."""


def branch_name(session_id: str) -> str:
    """`bobos/<prefix>`: the first 8 letters or digits of the session id after its type prefix.

    `sesn_1a2b3c4d...` gives `bobos/1a2b3c4d`; a plain UUID gives its first 8 characters.
    """
    tail = session_id.split("_", 1)[1] if "_" in session_id else session_id
    prefix = re.sub(r"[^A-Za-z0-9]", "", tail)[:8] or "session"
    return f"bobos/{prefix.lower()}"


def validate_repository(repository: Any) -> dict[str, Optional[str]]:
    if not isinstance(repository, dict) or not isinstance(repository.get("url"), str):
        raise WorkspaceError("bobos.repository must be an object with a url")
    url = repository["url"].strip()
    parts = urlsplit(url)
    if parts.scheme not in _ALLOWED_SCHEMES or not parts.netloc:
        raise WorkspaceError("bobos.repository.url must be an https:// (or http://, git://) git URL")
    if parts.username or parts.password:
        raise WorkspaceError("bobos.repository.url must not contain credentials; use the GIT_TOKEN secret")
    ref = repository.get("ref")
    if ref is not None and (not isinstance(ref, str) or not ref or ref.startswith("-")):
        raise WorkspaceError("bobos.repository.ref must be a branch, tag or commit")
    return {"url": url, "ref": ref}


SDK_SETTINGS = ".bob/settings.json"


def strip_hook_bridge(settings: Any) -> Any:
    """Settings without bob-agent-sdk's hook bridge entries, in the shape the SDK leaves behind."""
    from bob_agent_sdk._hooks import bridge_group

    if not isinstance(settings, dict) or not isinstance(settings.get("hooks"), dict):
        return settings
    bridge = bridge_group()
    hooks = {}
    for event, groups in settings["hooks"].items():
        kept = [g for g in groups if g != bridge] if isinstance(groups, list) else groups
        if kept:
            hooks[event] = kept
    result = {k: v for k, v in settings.items() if k != "hooks"}
    if hooks:
        result["hooks"] = hooks
    return result


def encode_patch(raw: bytes, limit: int = PATCH_LIMIT) -> dict[str, Any]:
    """The patch fields of the run output.

    `patch` is always text. When the diff is not valid UTF-8 (for example Latin-1 or
    EBCDIC-converted source), `patch` shows the bad bytes as U+FFFD and `patch_base64`
    carries the exact bytes. A truncated patch ends at a line boundary.
    """
    truncated = len(raw) > limit
    if truncated:
        cut = raw.rfind(b"\n", 0, limit) + 1
        raw = raw[: cut or limit]
    try:
        return {"patch": raw.decode("utf-8"), "patch_truncated": truncated}
    except UnicodeDecodeError:
        return {
            "patch": raw.decode("utf-8", errors="replace"),
            "patch_truncated": truncated,
            "patch_base64": base64.b64encode(raw).decode("ascii"),
        }


@dataclass
class Workspace:
    """Git state of one session.

    `root` is the agent's working directory (`/workspace` in a sandbox). With a
    repository, Bob works in `root/repository`; without one, in `root`.
    `state` is the session's own record (`session_data["bobos"]`), which this
    class reads and updates: `repository`, `branch`, `base_commit`, `path`.
    """

    root: Path
    session_id: str
    state: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    # ------------------------------------------------------------------ git

    @property
    def path(self) -> Path:
        stored = self.state.get("path")
        return Path(stored) if stored else self.root

    def _git(self, *args: str, cwd: Optional[Path] = None, check: bool = True, remote: bool = False) -> str:
        command = [
            "git",
            "-c", f"user.name={AUTHOR_NAME}",
            "-c", f"user.email={AUTHOR_EMAIL}",
            "-c", "commit.gpgsign=false",
            "-c", "init.defaultBranch=main",
            "-c", "advice.detachedHead=false",
        ]
        if remote:
            # Reset any configured helper, then use ours. Without GIT_TOKEN no helper is set.
            command += ["-c", "credential.helper="]
            if os.environ.get("GIT_TOKEN"):
                command += ["-c", f"credential.helper={_CREDENTIAL_HELPER}"]
        env = {
            **os.environ,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_AUTHOR_NAME": AUTHOR_NAME,
            "GIT_AUTHOR_EMAIL": AUTHOR_EMAIL,
            "GIT_COMMITTER_NAME": AUTHOR_NAME,
            "GIT_COMMITTER_EMAIL": AUTHOR_EMAIL,
        }
        result = subprocess.run(
            [*command, *args], cwd=str(cwd or self.path), env=env, capture_output=True, text=True, timeout=600
        )
        if check and result.returncode != 0:
            message = (result.stderr or result.stdout).strip()
            token = os.environ.get("GIT_TOKEN")
            if token:
                message = message.replace(token, "[redacted]")
            raise WorkspaceError(f"git {args[0]} failed: {message[:1500]}")
        return result.stdout.strip()

    def _head(self) -> Optional[str]:
        out = self._git("rev-parse", "--verify", "-q", "HEAD", check=False)
        return out or None

    # -------------------------------------------------------------- prepare

    def prepare(self, repository: Any = None) -> None:
        """Make the workspace ready for a turn. Idempotent; the first turn clones or initializes."""
        if self.state.get("base_commit"):
            if repository is not None:
                wanted = validate_repository(repository)
                if wanted["url"] != (self.state.get("repository") or {}).get("url"):
                    raise WorkspaceError("This session already has another repository; start a new session")
            if not (self.path / ".git").exists():
                raise WorkspaceError("The session's git workspace is missing; its checkpoint was not restored")
            return
        self.root.mkdir(parents=True, exist_ok=True)
        branch = branch_name(self.session_id)
        if repository is not None:
            repo = validate_repository(repository)
            target = self.root / REPOSITORY_DIR
            partial = self.root / f".{REPOSITORY_DIR}.partial"
            # No base commit yet means no turn ever ran here: whatever a failed or killed
            # first turn left behind is incomplete and is replaced.
            for leftover in (target, partial):
                if leftover.exists() or leftover.is_symlink():
                    if leftover.is_dir() and not leftover.is_symlink():
                        shutil.rmtree(leftover)
                    else:
                        leftover.unlink()
            self._git("clone", "--quiet", "--no-tags", repo["url"], str(partial), cwd=self.root, remote=True)
            if repo["ref"]:
                self._checkout_ref(partial, repo["ref"])
            self._git("checkout", "--quiet", "-B", branch, cwd=partial)
            # Only a complete clone on the session branch becomes the repository.
            os.replace(partial, target)
            self.state.update(repository=repo, path=str(target))
        else:
            if not (self.root / ".git").exists():
                self._git("init", "--quiet", cwd=self.root)
            self._git("checkout", "--quiet", "-B", branch, cwd=self.root)
            # Files already in the workspace (for example restored or staged media) are the base.
            self._git("add", "-A", cwd=self.root)
            self._git("commit", "--quiet", "--allow-empty", "-m", "Bob OS: session start", cwd=self.root)
            self.state.update(repository=None, path=str(self.root))
        self.state.update(branch=branch, base_commit=self._head())

    def _checkout_ref(self, target: Path, ref: str) -> None:
        # A branch or tag the clone already has, else a commit or ref fetched from the remote.
        if self._git("rev-parse", "--verify", "-q", f"{ref}^{{commit}}", cwd=target, check=False):
            self._git("checkout", "--quiet", ref, cwd=target)
            return
        if self._git("rev-parse", "--verify", "-q", f"origin/{ref}^{{commit}}", cwd=target, check=False):
            self._git("checkout", "--quiet", f"origin/{ref}", cwd=target)
            return
        self._git("fetch", "--quiet", "origin", ref, cwd=target, remote=True)
        self._git("checkout", "--quiet", "FETCH_HEAD", cwd=target)

    def exclude(self, *patterns: str) -> None:
        """Add paths to `.git/info/exclude`, so files the runtime writes are never committed."""
        info = self.path / ".git" / "info"
        if not info.parent.exists():
            return
        info.mkdir(exist_ok=True)
        path = info / "exclude"
        lines = path.read_text().splitlines() if path.exists() else []
        added = [p for p in patterns if p not in lines]
        if added:
            path.write_text("\n".join([*lines, *added]) + "\n")

    def snapshot_sdk_settings(self) -> Optional[bytes]:
        """The bytes of `.bob/settings.json` before bob-agent-sdk adds its hook bridge to it."""
        path = self.path / SDK_SETTINGS
        return path.read_bytes() if path.is_file() else None

    def restore_sdk_settings(self, before: Optional[bytes]) -> None:
        """Undo what bob-agent-sdk's hook bridge did to `.bob/settings.json`, and keep Bob's own edits.

        The SDK adds its bridge before Bob starts and, on close, rewrites the file with its own
        JSON formatting. When the file means the same as before once the bridge is removed, the
        original bytes come back. Otherwise Bob changed it: the file keeps Bob's change, without
        the bridge (which a cut-off turn can leave in place).
        """
        path = self.path / SDK_SETTINGS
        if not path.is_file():
            return
        try:
            now = json.loads(path.read_text())
        except (ValueError, UnicodeDecodeError):
            return  # Not JSON: Bob (or the user) wrote it as it is.
        cleaned = strip_hook_bridge(now)
        if before is not None:
            try:
                if strip_hook_bridge(json.loads(before)) == cleaned:
                    path.write_bytes(before)
                    return
            except (ValueError, UnicodeDecodeError):
                pass
        elif cleaned == {}:
            path.unlink()  # The SDK created the file and nothing else is in it.
            return
        if cleaned != now:
            path.write_text(json.dumps(cleaned, indent=2) + "\n")

    def is_tracked(self, relative: str) -> bool:
        if not (self.path / ".git").exists():
            return False
        return bool(self._git("ls-files", "--", relative, check=False))

    # --------------------------------------------------------------- finish

    def commit(self, message: str) -> Optional[str]:
        """Commit every change on the session branch. Returns the new commit, or None when clean."""
        if not (self.path / ".git").exists():
            return None
        self._git("add", "-A")
        if not self._git("status", "--porcelain"):
            return None
        self._git("commit", "--quiet", "--no-verify", "-m", message)
        return self._head()

    def report(self) -> dict[str, Any]:
        """The `workspace` part of the per-run output: the session's changes from its base."""
        base = self.state.get("base_commit")
        if not base or not (self.path / ".git").exists():
            return {}
        head = self._head()
        current = self._git("rev-parse", "--abbrev-ref", "HEAD", check=False)
        if current != self.state.get("branch"):
            self.warnings.append(f"HEAD is on {current!r}, not on the session branch")
        # -z: NUL-separated, unquoted paths, so non-ASCII names come through as they are.
        names = subprocess.run(
            ["git", "-c", "core.quotePath=false", "diff", "--name-status", "--no-renames", "-z", base, "HEAD"],
            cwd=str(self.path), capture_output=True, timeout=600, check=True,
        ).stdout.split(b"\0")
        changed = []
        for status, path in zip(names[0::2], names[1::2]):
            if path:
                changed.append({"path": os.fsdecode(path), "status": status.decode()[:1]})
        raw = subprocess.run(
            ["git", "diff", "--binary", "--no-color", base, "HEAD"],
            cwd=str(self.path), capture_output=True, timeout=600,
        ).stdout
        report: dict[str, Any] = {
            "branch": self.state.get("branch"),
            "base_commit": base,
            "head_commit": head,
            "changed_files": changed,
            **encode_patch(raw),
        }
        return report

    def push(self) -> str:
        """Commit pending changes and push the session branch to origin. Returns a sentence for the run."""
        if not self.state.get("repository"):
            raise WorkspaceError("This session has no repository, so there is nothing to push")
        branch = self.state["branch"]
        self.commit("Bob OS: changes before push")
        self._git("push", "--quiet", "origin", f"HEAD:refs/heads/{branch}", remote=True)
        head = self._head()
        url = self.state["repository"]["url"]
        return f"Pushed branch {branch} at {head} to {url}."
