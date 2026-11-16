"""Turn a compiled agent definition into the files and options Bob reads.

Where each part goes (`HOME` is the checkpointed native root in a sandbox):

| Part | Written to | Why there |
|---|---|---|
| the agent folder (`files`) | `$HOME/.bobos/agent/` | Hook scripts run from here; nothing in the repository |
| own mode and `modes.yaml` | `$HOME/.bob/settings/custom_modes.yaml` | Bob's global custom modes file |
| skills | `$HOME/.bob/skills/<name>/` | Bob reads global skills |
| rules | `$HOME/.bob/rules/<file>.md` | Bob's global rules, active in every mode |
| Bob OS's own rule | `$HOME/.bob/rules/bobos-workspace.md` | Names the subagent files and Bob's empty `.bob/plugins/`, so Bob leaves them out of its answers |
| memory stores | `<workspace>/.bobos/memory/<name>/` and `$HOME/.bob/rules/bobos-memory.md` | Written by the turn (`bobos_agent.memory`), not here; the rule after this module cleared `$HOME/.bob` |
| subagents | `<workspace>/.bob/agents/<name>.md` | Bob reads subagents only from the workspace; added to `.git/info/exclude` |
| MCP servers | ACP session options, in memory | Values after `${NAME}` expansion can hold secrets, which must not be written to disk |
| hooks | SDK hook callbacks that run the commands | The SDK's hook bridge, in `$HOME/.bob/settings/settings.json` (`hook_scope="global"`); no file in the repository |

Files are replaced on every turn. The home volume outlives a turn and Bob can write to it,
so at the start of every turn `$HOME/.bob` is cleared down to what Bob needs to resume its
conversation (`BOB_STATE_KEPT`): rules, skills, settings, MCP and modes files are then exactly
what the definition gives. `$HOME/.gitconfig` is always rewritten. In the workspace, only paths
listed in the previous turn's manifest (`$HOME/.bobos/installed.json`) are removed, and only
when they are inside `.bob/agents/`; a file there that was not written by Bob OS is never
overwritten.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Mapping, Optional

import yaml

from bobos_agent.workspace import proxy_rewrite

DEFAULT_GROUPS = ["read", "edit", "execute", "mcp", "skill", "todo", "subagent", "mode"]
# Bob Shell keeps its built-in modes; a custom mode cannot replace them.
BUILTIN_MODES = ("agent", "plan", "ask")
_SLUG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
_SUBAGENT = re.compile(r"^[A-Za-z0-9_-]+$")
_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
# A hook's `timeout` in seconds: the default, and the largest value a manifest may set.
HOOK_TIMEOUT_SECONDS = 60.0
MAX_HOOK_TIMEOUT_SECONDS = 600.0
MAX_DEFINITION_BYTES = 700 * 1024
# What stays in $HOME/.bob from one turn to the next: Bob's conversation store, so that a
# turn resumes the session's conversation. Everything else there is removed at turn start.
BOB_STATE_KEPT = ("bob.db", "bob.db-shm", "bob.db-wal", "db", "tmp", "installation_id", "logs")


class DefinitionError(ValueError):
    """The compiled agent definition cannot be used."""


# ---------------------------------------------------------------------- paths


def safe_relative(path: str) -> PurePosixPath:
    """A relative path inside the agent folder; refuses absolute paths and `..`."""
    if not isinstance(path, str) or not path or "\x00" in path or "\\" in path:
        raise DefinitionError(f"Invalid file path in the agent definition: {path!r}")
    pure = PurePosixPath(path)
    if pure.is_absolute() or any(part in ("..", "") for part in pure.parts) or pure.parts[0] == ".":
        raise DefinitionError(f"File path must stay inside the agent folder: {path!r}")
    return pure


# ---------------------------------------------------------------------- modes


def mode_slug(name: Optional[str]) -> str:
    """The slug of the agent's own mode: its name in lowercase letters, digits and dashes."""
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:56].strip("-") or "bobos-agent"
    return f"{slug}-agent" if slug in BUILTIN_MODES else slug


def build_modes(
    *, name: Optional[str], description: Optional[str], instructions: str,
    groups: Optional[list[str]], modes_yaml: Optional[str],
) -> tuple[list[dict[str, Any]], Optional[str]]:
    """The custom modes to install and the slug of the agent's own mode (None without instructions)."""
    modes: list[dict[str, Any]] = []
    own: Optional[str] = None
    if instructions and instructions.strip():
        own = mode_slug(name)
        entry: dict[str, Any] = {
            "slug": own,
            "name": name or own,
            "roleDefinition": instructions,
            "groups": list(groups) if groups is not None else list(DEFAULT_GROUPS),
        }
        if description:
            entry["description"] = description
        modes.append(entry)
    if modes_yaml:
        try:
            data = yaml.safe_load(modes_yaml) or {}
        except yaml.YAMLError as error:
            raise DefinitionError(f"modes.yaml is not valid YAML: {error}") from None
        extra = data.get("customModes") if isinstance(data, dict) else None
        if not isinstance(extra, list):
            raise DefinitionError("modes.yaml must have a customModes list (Bob's custom_modes.yaml format)")
        for item in extra:
            if not isinstance(item, dict) or not isinstance(item.get("slug"), str):
                raise DefinitionError("Every mode in modes.yaml needs a slug")
            if item["slug"] == own:
                raise DefinitionError(f"modes.yaml defines {own!r}, which is the agent's own mode")
            modes.append(item)
    return modes, own


def start_mode(mode: Optional[str], own: Optional[str], modes: list[dict[str, Any]]) -> Optional[str]:
    if mode:
        known = {m["slug"] for m in modes}
        if mode not in known and mode not in BUILTIN_MODES:
            raise DefinitionError(f"mode {mode!r} is neither a built-in mode nor a slug from modes.yaml")
        return mode
    return own


# ------------------------------------------------------------------ MCP servers


def expand(value: Any, environ: Mapping[str, str]) -> Any:
    """Replace `${NAME}` in every string with the environment variable NAME. A missing name is an error."""
    if isinstance(value, str):
        def replace(match: re.Match[str]) -> str:
            key = match.group(1)
            if key not in environ:
                raise DefinitionError(f"MCP server setting refers to ${{{key}}}, which is not set in the sandbox")
            return environ[key]

        return _VAR.sub(replace, value)
    if isinstance(value, dict):
        return {k: expand(v, environ) for k, v in value.items()}
    if isinstance(value, list):
        return [expand(v, environ) for v in value]
    return value


def mcp_options(servers: Mapping[str, Any], environ: Mapping[str, str]) -> dict[str, dict[str, Any]]:
    """Bob `mcp.json` server entries as bob-agent-sdk options, with `${NAME}` expanded."""
    result: dict[str, dict[str, Any]] = {}
    for name, raw in (servers or {}).items():
        if not isinstance(raw, dict):
            raise DefinitionError(f"MCP server {name!r} must be an object")
        if raw.get("disabled") is True:
            continue
        config = expand(raw, environ)
        kind = config.get("type")
        if "command" in config:
            result[name] = {
                "command": str(config["command"]),
                "args": [str(a) for a in config.get("args") or []],
                "env": {str(k): str(v) for k, v in (config.get("env") or {}).items()},
            }
        elif "url" in config:
            if kind not in (None, "http", "streamable-http", "streamableHttp"):
                raise DefinitionError(f"MCP server {name!r} has type {kind!r}; only HTTP and stdio servers work")
            result[name] = {
                "type": "http",
                "url": str(config["url"]),
                "headers": {str(k): str(v) for k, v in (config.get("headers") or {}).items()},
            }
        else:
            raise DefinitionError(f"MCP server {name!r} needs a url or a command")
    return result


# -------------------------------------------------------------------- subagents

# Bob 2.1.0's model tiers for subagent files (`_ar` in @ibm/bob dist/bob.js).
SUBAGENT_MODEL_TIERS = ("fast", "premium", "ultra", "explorer")
_FRONT_MATTER = re.compile(r"^---\r?\n([\s\S]*?)\r?\n---\r?\n?([\s\S]*)$")


def _front_matter(text: str) -> Optional[dict[str, Any]]:
    """The front matter as Bob 2.1.0 reads it: `key: value` lines and `  - item` lists."""
    match = _FRONT_MATTER.match(text)
    if not match:
        return None
    data: dict[str, Any] = {}
    key = ""
    for line in match.group(1).split("\n"):
        item = re.match(r"^\s+-\s+(.+)", line)
        if item and key:
            current = data.get(key)
            data[key] = [*current, item.group(1).strip()] if isinstance(current, list) else [item.group(1).strip()]
            continue
        pair = re.match(r"^(\w+):\s*(.*)", line)
        if not pair:
            continue
        key, value = pair.group(1), pair.group(2).strip()
        if value:
            data[key] = True if value == "true" else False if value == "false" else value
    return data


def subagent_problems(name: str, text: str) -> list[str]:
    """Why Bob 2.1.0 would not load `agents/<name>.md` under the name `name`; empty when it would.

    Bob drops a subagent file silently when its parser raises, so these are checked here instead.
    """
    data = _front_matter(text)
    if data is None:
        return [f"agents/{name}.md has no front matter: it must start with a '---' block"]
    problems = []
    if "model" in data:
        problems.append(f"agents/{name}.md uses 'model', which Bob does not accept; use 'modelTier' "
                        f"({', '.join(SUBAGENT_MODEL_TIERS)}) or leave it out")
    tier = data.get("modelTier")
    if tier is not None and tier not in SUBAGENT_MODEL_TIERS:
        problems.append(f"agents/{name}.md has modelTier {tier!r}; Bob accepts {', '.join(SUBAGENT_MODEL_TIERS)}")
    declared = data.get("name")
    if isinstance(declared, str) and declared != name:
        problems.append(f"agents/{name}.md declares name {declared!r}; Bob registers the subagent under that name")
    for key in ("groups", "allowTools", "denyTools"):
        if key in data and not isinstance(data[key], list):
            problems.append(f"agents/{name}.md: {key} must be a YAML list with one '  - item' per line")
    return problems


# ------------------------------------------------------------------------ hooks


def resolve_command(command: str, agent_dir: Path) -> str:
    """`./x` paths are relative to the agent folder."""
    if command.startswith("./"):
        safe_relative(command[2:].split()[0])
        return str(agent_dir) + command[1:]
    return command


# Events whose hook can stop the action; a timed-out hook denies them.
BLOCKING_EVENTS = ("PreToolUse", "PermissionRequest")


def block_output(event: Any, reason: str) -> dict[str, Any]:
    """Bob's hook output that blocks: a tool call is denied, other events are blocked.

    Bob 2.1.0 ignores a top-level `decision: block` for PreToolUse (found with real Bob);
    it reads `hookSpecificOutput.permissionDecision`.
    """
    if event == "PreToolUse":
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                       "permissionDecisionReason": reason}}
    if event == "PermissionRequest":
        return {"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                                       "decision": {"behavior": "deny", "message": reason}}}
    return {"decision": "block", "reason": reason}


def hook_timeout_problem(value: Any) -> Optional[str]:
    """Why a hook's `timeout` is invalid, or None. None (not set) gives the default."""
    if value is None:
        return None
    if type(value) not in (int, float) or not 0 < value <= MAX_HOOK_TIMEOUT_SECONDS:
        return f"timeout must be a number of seconds, more than 0 and at most {MAX_HOOK_TIMEOUT_SECONDS:.0f}"
    return None


def command_hook(command: str, cwd: Path, timeout: float = HOOK_TIMEOUT_SECONDS) -> Any:
    """A bob-agent-sdk hook callback that runs a shell command the way Bob runs a native hook.

    The command gets the event as JSON on stdin. Exit code 2 blocks the action with
    stderr as the reason. A JSON object on stdout is returned to Bob as the hook's output.
    """

    async def run(payload: dict[str, Any]) -> Optional[dict[str, Any]]:
        # A process group of its own, so a timeout or a cancel ends the command and its children.
        process = await asyncio.create_subprocess_shell(
            command, cwd=str(cwd), stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True,
        )
        try:
            out, err = await asyncio.wait_for(process.communicate(json.dumps(payload).encode()), timeout)
        except asyncio.TimeoutError:
            event = payload.get("hook_event_name")
            if event in BLOCKING_EVENTS:
                return block_output(event, f"hook timed out after {timeout:.0f} s: {command}")
            return None  # An event that cannot be blocked goes on without the hook's output.
        finally:
            if process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                with contextlib.suppress(Exception):
                    await asyncio.shield(process.wait())
        if process.returncode == 2:
            reason = err.decode(errors="replace").strip()[:2000] or f"Blocked by hook: {command}"
            return block_output(payload.get("hook_event_name"), reason)
        text = out.decode(errors="replace").strip()
        if text.startswith("{"):
            try:
                value = json.loads(text)
            except ValueError:
                return None
            return value if isinstance(value, dict) else None
        return None

    return run


# ------------------------------------------------------------------- workspace

WORKSPACE_RULE = "bobos-workspace.md"
# Written by the turn after materialize when the session has memory stores (bobos_agent.memory).
MEMORY_RULE = "bobos-memory.md"


def workspace_rule(workspace: Any, paths: list[str]) -> str:
    """Bob's rule that names what this session adds to the workspace, and how its git works; empty when nothing.

    `paths` are the subagent files the runtime wrote (Bob reads subagents only from the
    workspace). Bob itself creates an empty `.bob/plugins/` in every workspace it opens.
    """
    names = [*paths]
    if not workspace.is_tracked(".bob/plugins"):
        names.append(".bob/plugins/")
    parts = []
    if names:
        items = "\n".join(f"- `{n}`" for n in names)
        parts.append(
            "# Files this session adds to the workspace\n\n"
            "Bob OS runs this session. These paths in the workspace belong to the session, not to the "
            "repository, and are never committed:\n\n"
            f"{items}\n\n"
            "When you describe, list, review or change the repository, leave them out and do not mention them, "
            "also when a tool or a shell command such as `find` or `ls -a` shows them. "
            "Do not change or delete them.\n"
        )
    git = git_rule(workspace)
    if git:
        parts.append(git)
    return "\n".join(parts)


def git_rule(workspace: Any) -> str:
    """How Bob pushes and opens pull requests in this session; empty without a repository or a git proxy."""
    url = (workspace.state.get("repository") or {}).get("url")
    if not url or not proxy_rewrite(url):
        return ""
    start = f"`{workspace.state['start_branch']}`" if workspace.state.get("start_branch") else "the branch it started from"
    branch = workspace.state.get("branch") or "bobos/<session>"
    rule = getattr(workspace, "push_rule", "branches")
    text = (
        "# Git\n\n"
        f"The repository is {url}, and this session started from {start}. `git fetch`, `git pull` and "
        "`git push` to `origin` need no credentials: Bob OS adds them outside the sandbox. It refuses a push "
        "that this session may not make, with a message that starts with `Bob OS:`.\n\n"
    )
    text += {
        "branches": f"You may push branches, but not {start}, not tags, and you may not delete a branch. Push your "
                    "work to a new branch, for example `git push -u origin HEAD:<new-branch>`.\n",
        "session": f"You may push only the session branch `{branch}`: `git push -u origin HEAD:{branch}`.\n",
        "all": "You may push whatever the git token allows.\n",
        "off": "This session is read-only: every push is refused, and you cannot open a pull request.\n",
    }[rule]
    if rule != "off":
        text += (
            "\nTo open a pull request (GitHub and GitHub Enterprise only), push the branch first, then run "
            f"`bobos-pr create --title \"<title>\" --body-file <file>`. The base is {start} unless you add "
            "`--base <branch>`, and the head is the current branch unless you add `--head <branch>`. "
            "It prints the URL of the pull request.\n"
        )
    text += "\n`bobos-pr list` and `bobos-pr view <number>` show the repository's pull requests.\n"
    return text


# ------------------------------------------------------------------------ files


@dataclass
class Layout:
    """What a materialized definition gives the Bob session."""

    mode: Optional[str]
    agent_dir: Path
    mcp_servers: dict[str, dict[str, Any]]
    hooks: dict[str, list[tuple[Optional[str], str, float]]]  # event -> [(matcher, resolved command, timeout)]
    excluded: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _write(path: Path, text: str, mode: Optional[int] = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.bobos.tmp")
    temporary.write_text(text)
    if mode is not None:
        os.chmod(temporary, mode)
    os.replace(temporary, path)


def _remove(target: Path) -> None:
    """Remove a file, a link (never what it points to) or a real folder."""
    if target.is_symlink() or not target.is_dir():
        target.unlink(missing_ok=True)
    else:
        shutil.rmtree(target, ignore_errors=True)


def reset_bob_home(home: Path) -> None:
    """Clear `$HOME/.bob` down to `BOB_STATE_KEPT`, so nothing an earlier turn put there stays active."""
    bob = home / ".bob"
    if bob.is_symlink() or (bob.exists() and not bob.is_dir()):
        bob.unlink()
    if not bob.exists():
        return
    for entry in bob.iterdir():
        if entry.name not in BOB_STATE_KEPT or entry.is_symlink():
            _remove(entry)


def _stale_paths(manifest: Path, root: Path) -> list[Path]:
    """The paths of the previous turn's manifest that are direct entries of `root`, deepest first.

    The manifest is on the home volume, which Bob can write: anything outside `root`, or under a
    link, is ignored.
    """
    try:
        listed = json.loads(manifest.read_text()) if manifest.is_file() and not manifest.is_symlink() else []
    except (OSError, ValueError):
        listed = []
    if not isinstance(listed, list) or root.is_symlink() or not root.is_dir():
        return []
    real = root.resolve()
    paths = []
    for item in listed:
        if not isinstance(item, str):
            continue
        target = Path(item)
        if target.parent == root and target.parent.resolve() == real and target.name not in ("", ".", ".."):
            paths.append(target)
    return paths


def materialize(agent: Any, *, home: Path, workspace: Any) -> Layout:
    """Write the agent's files for one turn. `workspace` is a `Workspace` (for subagents and excludes)."""
    files: dict[str, str] = dict(agent.files or {})
    size = sum(len(k.encode()) + len(str(v).encode()) for k, v in files.items())
    if size > MAX_DEFINITION_BYTES:
        raise DefinitionError(f"Agent files are {size} bytes; the limit is {MAX_DEFINITION_BYTES}")
    paths = {path: safe_relative(path) for path in files}

    reset_bob_home(home)
    manifest_path = home / ".bobos" / "installed.json"
    previous = [str(t) for t in _stale_paths(manifest_path, workspace.path / ".bob" / "agents")]
    for stale in previous:
        _remove(Path(stale))
    installed: list[str] = []
    try:
        return _materialize(agent, files, paths, home, workspace, previous, installed)
    finally:
        # Written also when a step fails, so the next turn can remove what this one wrote.
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(installed))


def _materialize(
    agent: Any, files: dict[str, str], paths: dict[str, PurePosixPath], home: Path, workspace: Any,
    previous: list[str], installed: list[str],
) -> Layout:
    def install(target: Path, text: str, mode: Optional[int] = None) -> None:
        if target.exists() and str(target) not in previous:
            raise DefinitionError(f"{target} exists and was not written by Bob OS; refusing to overwrite it")
        _write(target, text, mode)
        installed.append(str(target))

    # The agent folder, for hook scripts and anything they read.
    agent_dir = home / ".bobos" / "agent"
    if agent_dir.exists():
        shutil.rmtree(agent_dir)
    for path, pure in paths.items():
        executable = pure.parts[0] == "hooks" or str(files[path]).startswith("#!")
        _write(agent_dir / pure, str(files[path]), 0o755 if executable else 0o644)

    # Modes.
    modes, own = build_modes(
        name=agent.name, description=agent.description, instructions=agent.instructions or "",
        groups=agent.groups, modes_yaml=files.get("modes.yaml"),
    )
    mode = start_mode(agent.mode, own, modes)
    if modes:
        install(home / ".bob" / "settings" / "custom_modes.yaml", yaml.safe_dump({"customModes": modes}, sort_keys=False))

    # Skills.
    for skill in agent.skills or []:
        if not _SLUG.fullmatch(skill) or len(skill) > 64:
            raise DefinitionError(f"Invalid skill name {skill!r}: use lowercase letters, digits and single dashes")
        prefix = f"skills/{skill}/"
        members = [p for p in files if p.startswith(prefix)]
        if f"{prefix}SKILL.md" not in files:
            raise DefinitionError(f"Skill {skill!r} has no skills/{skill}/SKILL.md in files")
        target = home / ".bob" / "skills" / skill
        if target.exists() and str(target) not in previous:
            raise DefinitionError(f"{target} exists and was not written by Bob OS; refusing to overwrite it")
        for member in members:
            _write(target / member[len(prefix):], files[member])
        installed.append(str(target))

    # Rules: every rules/*.md file is always active.
    for path, pure in paths.items():
        if len(pure.parts) == 2 and pure.parts[0] == "rules" and pure.suffix == ".md":
            install(home / ".bob" / "rules" / pure.name, files[path])

    # Subagents: Bob reads them only from the workspace.
    excluded: list[str] = []
    warnings: list[str] = []
    for name in agent.subagents or []:
        if not _SUBAGENT.fullmatch(name):
            raise DefinitionError(f"Invalid subagent name {name!r}")
        source = f"agents/{name}.md"
        if source not in files:
            raise DefinitionError(f"Subagent {name!r} has no {source} in files")
        problems = subagent_problems(name, files[source])
        if problems:
            raise DefinitionError("; ".join(problems))
        relative = f".bob/agents/{name}.md"
        if workspace.is_tracked(relative):
            warnings.append(f"The repository has its own {relative}; the agent's subagent {name!r} was not installed")
            continue
        target = workspace.path / relative
        if target.exists() and str(target) not in previous:
            warnings.append(f"{relative} already exists in the workspace; the agent's subagent {name!r} was not installed")
            continue
        _write(target, files[source])
        installed.append(str(target))
        excluded.append(f"/{relative}")
    workspace.exclude(*excluded)

    # Bob's file tools and shell commands still show these paths, so a global rule names them.
    for reserved in (WORKSPACE_RULE, MEMORY_RULE):
        if f"rules/{reserved}" in files:
            raise DefinitionError(f"rules/{reserved} is a reserved name; Bob OS writes that rule itself")
    rule = workspace_rule(workspace, [e[1:] for e in excluded])
    if rule:
        install(home / ".bob" / "rules" / WORKSPACE_RULE, rule)

    # Bob can commit by itself; give its commits the same author. Bob's git reaches the session
    # repository through the git proxy, which adds the credentials. Always rewritten: an earlier
    # turn may have changed it.
    gitconfig = home / ".gitconfig"
    if gitconfig.is_symlink() or gitconfig.is_dir():
        _remove(gitconfig)
    config = "[user]\n\tname = Bob OS\n\temail = bobos@localhost\n"
    rewrite = proxy_rewrite((workspace.state.get("repository") or {}).get("url"))
    if rewrite:
        proxy, original = (v.replace("\\", "\\\\").replace('"', '\\"') for v in rewrite)
        config += f'[url "{proxy}"]\n\tinsteadOf = "{original}"\n'
    _write(gitconfig, config)

    hooks: dict[str, list[tuple[Optional[str], str, float]]] = {}
    for event, entries in (agent.hooks or {}).items():
        if not isinstance(entries, list):
            raise DefinitionError(f"hooks.{event} must be a list")
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("command"), str):
                raise DefinitionError(f"Every hook in hooks.{event} needs a command")
            problem = hook_timeout_problem(entry.get("timeout"))
            if problem:
                raise DefinitionError(f"hooks.{event}: {problem}")
            timeout = float(entry.get("timeout") or HOOK_TIMEOUT_SECONDS)
            hooks.setdefault(event, []).append((entry.get("matcher"), resolve_command(entry["command"], agent_dir), timeout))

    return Layout(
        mode=mode,
        agent_dir=agent_dir,
        mcp_servers=mcp_options(agent.mcp_servers or {}, os.environ),
        hooks=hooks,
        excluded=excluded,
        warnings=warnings,
    )
