"""The session's git workspace: clone, session branch, commit, patch and push.

All git commands run with a fixed author (`Bob OS <bobos@localhost>`). The runtime
never holds a git token. When the sandbox has a git proxy (`BOBOS_GIT_PROXY`, set by the
native sandbox for a firewalled turn), the session repository's URL is rewritten to the
proxy (`url.<proxy>/<host>/<path>.insteadOf=<url>`), which adds the token outside the
sandbox and applies the session's push rule. Without a proxy, git talks to the host
directly, without credentials.

The workspace volume outlives a turn, and Bob can change `.git/config`, `.git/hooks`
and `~/.gitconfig` during one. The runtime's own git commands therefore read no
system or global config, run no hooks, pager, editor, external diff or filter, and
the repository config is reset to an allow-list of plain keys at the start and the
end of every turn (`Workspace.reset_config`).
"""

from __future__ import annotations

import base64
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from bobos_agent.memory import MEMORY_DIR

AUTHOR_NAME = "Bob OS"
AUTHOR_EMAIL = "bobos@localhost"
REPOSITORY_DIR = "repository"
PATCH_LIMIT = 256 * 1024
# A repository URL is https only: the git proxy sends the token there. Tests that serve a
# repository on a local http or git:// server set BOBOS_TEST_INSECURE_GIT=1 in the runtime's
# environment; the server never accepts such a URL.
INSECURE_GIT_ENV = "BOBOS_TEST_INSECURE_GIT"
# The git proxy of the turn, for example http://127.0.0.1:7801 (set by the native sandbox).
GIT_PROXY_ENV = "BOBOS_GIT_PROXY"
PUSH_RULES = ("branches", "session", "all", "off")


# A branch, tag or commit name: no leading `-`, no `..`, no control or refspec characters.
_REF = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._/+-]{0,254}$")


def valid_ref(ref: Any) -> bool:
    return (isinstance(ref, str) and _REF.fullmatch(ref) is not None and ".." not in ref and "//" not in ref
            and not ref.endswith(("/", ".", ".lock")))


# The only keys of `.git/config` the runtime keeps between turns. Everything else (url.*.insteadOf,
# core.sshCommand, core.editor, core.pager, core.fsmonitor, core.hooksPath, core.worktree,
# diff.*, filter.*, credential.*, include.*, remote.*.pushurl, ...) is dropped.
_KEEP_CONFIG = re.compile(
    r"^(core\.(repositoryformatversion|filemode|logallrefupdates|ignorecase|precomposeunicode|symlinks)"
    r"|extensions\.objectformat|remote\.origin\.fetch|branch\..+\.(remote|merge))$"
)

# The environment of every git command the runtime runs: no system or global config (Bob can
# write ~/.gitconfig), no pager, editor, ssh command or prompt.
_SAFE_GIT_ENV = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_PAGER": "cat",
    "PAGER": "cat",
    "GIT_EDITOR": "true",
    "GIT_SSH_COMMAND": "false",
    "GIT_ASKPASS": "",
    "SSH_ASKPASS": "",
}
# Options before every git command; command-line config wins over the repository's.
SAFE_GIT_OPTIONS = (
    "--no-pager",
    "-c", "core.hooksPath=/dev/null",
    "-c", "core.fsmonitor=false",
    "-c", "core.sshCommand=false",
    "-c", "core.pager=cat",
    "-c", "core.editor=true",
    "-c", "core.askPass=",
    "-c", "diff.external=",
    "-c", "credential.helper=",
    "-c", "protocol.allow=never",
    "-c", "protocol.https.allow=always",
    "-c", "protocol.file.allow=always",
)


def git_env() -> dict[str, str]:
    """os.environ without git's own variables, plus `_SAFE_GIT_ENV`."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(_SAFE_GIT_ENV)
    return env


def allowed_schemes() -> tuple[str, ...]:
    return ("https", "http", "git") if os.environ.get(INSECURE_GIT_ENV) == "1" else ("https",)


def proxy_rewrite(url: Optional[str]) -> Optional[tuple[str, str]]:
    """(proxy URL, repository URL prefix) for `url.<proxy>.insteadOf=<prefix>`, or None without a proxy.

    The prefix is the URL without `.git`, so both forms of the URL reach the proxy."""
    proxy = (os.environ.get(GIT_PROXY_ENV) or "").rstrip("/")
    parts = urlsplit(url or "")
    if not proxy or parts.scheme != "https" or not parts.netloc:
        return None
    path = parts.path.rstrip("/")
    path = path[:-4] if path.endswith(".git") else path
    return f"{proxy}/{parts.netloc}{path}", f"https://{parts.netloc}{path}"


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
    if parts.scheme not in allowed_schemes() or not parts.netloc:
        raise WorkspaceError("bobos.repository.url must be an https:// git URL")
    if parts.username or parts.password:
        raise WorkspaceError("bobos.repository.url must not contain credentials; use the GIT_TOKEN secret")
    ref = repository.get("ref")
    if ref is not None and not valid_ref(ref):
        raise WorkspaceError("bobos.repository.ref must be a branch, tag or commit name")
    if repository.get("push") not in (None, *PUSH_RULES):
        raise WorkspaceError(f"bobos.repository.push must be one of {', '.join(PUSH_RULES)}")
    return {"url": url, "ref": ref}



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
    # The session's push rule for this turn (`bobos.repository.push`); the git proxy enforces it.
    push_rule: str = "branches"

    # ------------------------------------------------------------------ git

    @property
    def path(self) -> Path:
        stored = self.state.get("path")
        return Path(stored) if stored else self.root

    def _git(self, *args: str, cwd: Optional[Path] = None, check: bool = True, remote: bool = False,
             url: Optional[str] = None) -> str:
        command = [
            "git", *SAFE_GIT_OPTIONS,
            "-c", f"user.name={AUTHOR_NAME}",
            "-c", f"user.email={AUTHOR_EMAIL}",
            "-c", "commit.gpgsign=false",
            "-c", "init.defaultBranch=main",
            "-c", "advice.detachedHead=false",
        ]
        if remote:
            if "http" in allowed_schemes():
                command += ["-c", "protocol.http.allow=always", "-c", "protocol.git.allow=always"]
            # The same rewrite as Bob's ~/.gitconfig: these commands read no global config.
            rewrite = proxy_rewrite(url or (self.state.get("repository") or {}).get("url"))
            if rewrite:
                command += ["-c", f"url.{rewrite[0]}.insteadOf={rewrite[1]}", "-c", "protocol.http.allow=always"]
        env = {
            **git_env(),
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
            raise WorkspaceError(f"git {args[0]} failed: {message[:1500]}")
        return result.stdout.strip()

    def reset_config(self) -> None:
        """Make the repository's git state one the runtime can run git in safely.

        Bob can change `.git` during a turn. `.git` must be a real folder (not a link or a
        `gitdir:` file), and `.git/config` is rewritten with only the keys of `_KEEP_CONFIG`,
        plus `remote.origin.url` from the session record.
        """
        git = self.path / ".git"
        if git.is_symlink() or not git.is_dir() or (git / "commondir").exists():
            raise WorkspaceError("The session's .git is not a plain git folder; the runtime will not use it")
        config = git / "config"
        if config.is_symlink():
            config.unlink()
        (git / "config.worktree").unlink(missing_ok=True)
        listed = ""
        if config.is_file():
            listed = subprocess.run(
                ["git", "config", "--file", str(config), "--null", "--list"],
                cwd=str(self.path), env=git_env(), capture_output=True, timeout=60,
            ).stdout.decode("utf-8", "replace")
        keep: list[tuple[str, str]] = []
        for entry in filter(None, listed.split("\0")):
            key, _, value = entry.partition("\n")
            if _KEEP_CONFIG.fullmatch(key):
                keep.append((key, value))
        url = (self.state.get("repository") or {}).get("url")
        if url:
            keep.append(("remote.origin.url", url))
        fresh = git / ".config.bobos.tmp"
        fresh.unlink(missing_ok=True)
        fresh.write_text("")
        for key, value in keep:
            subprocess.run(["git", "config", "--file", str(fresh), "--add", key, value],
                           env=git_env(), capture_output=True, timeout=60, check=True)
        os.replace(fresh, config)

    def _head(self) -> Optional[str]:
        out = self._git("rev-parse", "--verify", "-q", "HEAD", check=False)
        return out or None

    # -------------------------------------------------------------- prepare

    def prepare(self, repository: Any = None) -> None:
        """Make the workspace ready for a turn. Idempotent; the first turn clones or initializes."""
        if isinstance(repository, dict) and repository.get("push") in PUSH_RULES:
            self.push_rule = repository["push"]
        if self.state.get("base_commit"):
            if repository is not None:
                wanted = validate_repository(repository)
                if wanted["url"] != (self.state.get("repository") or {}).get("url"):
                    raise WorkspaceError("This session already has another repository; start a new session")
            if not (self.path / ".git").exists():
                raise WorkspaceError("The session's git workspace is missing; its checkpoint was not restored")
            self.reset_config()
            branch = branch_name(self.session_id)
            if self.state.get("branch") != branch:
                # A workspace copied from another session (a fork): this session works on a branch
                # of its own, from the head it was copied at. Uncommitted files stay as they are.
                self._git("checkout", "--quiet", "-B", branch)
                self.state["branch"] = branch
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
            self._git("clone", "--quiet", "--no-tags", repo["url"], str(partial), cwd=self.root, remote=True,
                      url=repo["url"])
            if repo["ref"]:
                self._checkout_ref(partial, repo["ref"], repo["url"])
            # The branch the session started from: `ref` when it is a branch, else the default branch.
            start = repo["ref"] if repo["ref"] and self._git(
                "rev-parse", "--verify", "-q", f"refs/remotes/origin/{repo['ref']}", cwd=partial, check=False) else None
            if not start:
                head = self._git("symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD", cwd=partial, check=False)
                start = head.removeprefix("origin/") or None
            self._git("checkout", "--quiet", "-B", branch, cwd=partial)
            # Only a complete clone on the session branch becomes the repository.
            os.replace(partial, target)
            self.state.update(repository=repo, path=str(target), start_branch=start)
        else:
            if not (self.root / ".git").exists():
                self._git("init", "--quiet", cwd=self.root)
            self._git("checkout", "--quiet", "-B", branch, cwd=self.root)
            # Files already in the workspace (for example restored or staged media) are the base.
            self._git("add", "-A", cwd=self.root)
            self._git("commit", "--quiet", "--allow-empty", "-m", "Bob OS: session start", cwd=self.root)
            self.state.update(repository=None, path=str(self.root))
        self.state.update(branch=branch, base_commit=self._head())

    def _checkout_ref(self, target: Path, ref: str, url: str) -> None:
        # A branch or tag the clone already has, else a commit or ref fetched from the remote.
        if self._git("rev-parse", "--verify", "-q", f"{ref}^{{commit}}", cwd=target, check=False):
            self._git("checkout", "--quiet", ref, cwd=target)
            return
        if self._git("rev-parse", "--verify", "-q", f"origin/{ref}^{{commit}}", cwd=target, check=False):
            self._git("checkout", "--quiet", f"origin/{ref}", cwd=target)
            return
        self._git("fetch", "--quiet", url, ref, cwd=target, remote=True, url=url)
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

    def is_tracked(self, relative: str) -> bool:
        if not (self.path / ".git").exists():
            return False
        return bool(self._git("ls-files", "--", relative, check=False))

    # --------------------------------------------------------------- finish

    def commit(self, message: str) -> Optional[str]:
        """Commit every change on the session branch. Returns the new commit, or None when clean."""
        if not (self.path / ".git").exists():
            return None
        self.reset_config()
        self._git("add", "-A")
        # Memory stores are never work, also when Bob removed their exclude line or staged them.
        self._git("reset", "--quiet", "--", MEMORY_DIR)
        if not self._git("diff", "--cached", "--name-only", "--no-renames"):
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
        safe = ["git", *SAFE_GIT_OPTIONS]
        names = subprocess.run(
            [*safe, "-c", "core.quotePath=false", "diff", "--no-ext-diff", "--no-textconv", "--name-status", "--no-renames", "-z", base, "HEAD"],
            cwd=str(self.path), env=git_env(), capture_output=True, timeout=600, check=True,
        ).stdout.split(b"\0")
        changed = []
        for status, path in zip(names[0::2], names[1::2]):
            if path:
                changed.append({"path": os.fsdecode(path), "status": status.decode()[:1]})
        raw = subprocess.run(
            [*safe, "diff", "--no-ext-diff", "--no-textconv", "--binary", "--no-color", base, "HEAD"],
            cwd=str(self.path), env=git_env(), capture_output=True, timeout=600,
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
        url = self.state["repository"]["url"]
        # The URL from the session record, not `origin`, which Bob can change; through the git proxy.
        self._git("push", "--quiet", url, f"HEAD:refs/heads/{branch}", remote=True, url=url)
        head = self._head()
        return f"Pushed branch {branch} at {head} to {url}."
