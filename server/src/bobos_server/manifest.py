"""Validate an agent manifest and compile it into the definition of CONTRACTS section 2.

The manifest is an input format (the Ixora rule): only the compiled definition is stored.
The CLI sends the YAML header as JSON, the Markdown body as `instructions`, and the files of
the agent folder as `files` (text, keyed by path relative to the folder).
"""

from __future__ import annotations

import json
import posixpath
import re
from dataclasses import dataclass, field
from typing import Any

import yaml
from bobos_agent.materialize import BUILTIN_MODES, hook_timeout_problem, mode_slug, subagent_problems

from bobos_server.errors import ApiError

NAME = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
SECRET = re.compile(r"^[A-Z][A-Z0-9_]*$")
GROUPS = ("read", "edit", "execute", "mcp", "skill", "todo", "subagent", "mode")
APPROVALS = ("ask", "auto")
TOP_KEYS = (
    "name", "description", "groups", "mode", "skills", "subagents", "modes",
    "mcp_servers", "hooks", "approval", "limits", "secrets",
)
LIMIT_KEYS = ("max_turns", "max_cost")
HOOK_KEYS = ("matcher", "command", "timeout")
MAX_DEFINITION = 700 * 1024
RESERVED_RULES = ("rules/bobos-workspace.md", "rules/bobos-memory.md")
PLACEHOLDER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")

# The order of the definition's keys, which is also the order of reported changes.
DEFINITION_KEYS = (
    "name", "description", "instructions", "groups", "mode", "skills", "subagents",
    "mcp_servers", "hooks", "approval", "max_turns", "max_cost", "secrets", "files",
)


def invalid(message: str, code: str = "invalid_manifest") -> ApiError:
    return ApiError(422, code, message)


@dataclass
class Compiled:
    definition: dict[str, Any]
    warnings: list[str] = field(default_factory=list)


def _clean_path(path: Any, what: str) -> str:
    if not isinstance(path, str) or not path.strip():
        raise invalid(f"{what}: a path must be a nonempty string")
    raw = path.strip().replace("\\", "/")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise invalid(f"{what}: {path!r} must be relative to the agent folder")
    clean = posixpath.normpath(raw)
    if clean == "." or clean.startswith("../") or clean == "..":
        raise invalid(f"{what}: {path!r} points outside the agent folder")
    return clean


def _string_list(value: Any, what: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise invalid(f"{what} must be a list of strings")
    return list(value)


def _check_json(value: Any, what: str) -> None:
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise invalid(f"{what} must be plain JSON ({error})") from error


def compile_manifest(manifest: Any, instructions: Any, files: Any) -> Compiled:
    if not isinstance(manifest, dict):
        raise invalid("manifest must be an object (the YAML header as JSON)")
    unknown = [key for key in manifest if key not in TOP_KEYS]
    if unknown:
        raise invalid(f"unknown manifest key: {unknown[0]!r}", "unknown_key")
    if instructions is None:
        instructions = ""
    if not isinstance(instructions, str):
        raise invalid("instructions must be a string")
    if files is None:
        files = {}
    if not isinstance(files, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in files.items()):
        raise invalid("files must be an object of path -> text")
    warnings: list[str] = []

    name = manifest.get("name")
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise invalid("name is required: lowercase letters, digits and dashes, at most 63 characters")
    description = manifest.get("description")
    if description is not None and not isinstance(description, str):
        raise invalid("description must be a string")

    source: dict[str, str] = {}
    for path, text in files.items():
        source[_clean_path(path, "files")] = text
    # The runtime writes these rules itself (bobos_agent.materialize); an agent may not bring its own.
    for reserved in RESERVED_RULES:
        if reserved in source:
            raise invalid(f"files: {reserved} is a reserved name; Bob OS writes that rule itself")
    out_files: dict[str, str] = {}
    consumed: set[str] = set()

    groups = manifest.get("groups")
    if groups is not None:
        groups = _string_list(groups, "groups")
        bad = [g for g in groups if g not in GROUPS]
        if bad:
            raise invalid(f"groups: unknown group {bad[0]!r}; known groups: {', '.join(GROUPS)}")
        groups = list(dict.fromkeys(groups))

    mode = manifest.get("mode")
    if mode is not None and (not isinstance(mode, str) or not mode.strip()):
        raise invalid("mode must be a mode slug")

    skills: list[str] = []
    for path in _string_list(manifest.get("skills"), "skills"):
        clean = _clean_path(path, "skills")
        skill = posixpath.basename(clean)
        if not NAME.fullmatch(skill) and not re.fullmatch(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$", skill):
            raise invalid(f"skills: {path!r} is not a usable skill folder name")
        if skill in skills:
            raise invalid(f"skills: two skills are named {skill!r}")
        members = {p: t for p, t in source.items() if p.startswith(clean + "/")}
        if clean + "/SKILL.md" not in members:
            raise invalid(f"skills: {path!r} has no SKILL.md in files", "missing_file")
        for p, t in members.items():
            out_files[f"skills/{skill}/{p[len(clean) + 1:]}"] = t
            consumed.add(p)
        skills.append(skill)

    subagents: list[str] = []
    for path in _string_list(manifest.get("subagents"), "subagents"):
        clean = _clean_path(path, "subagents")
        if not clean.endswith(".md"):
            raise invalid(f"subagents: {path!r} must be a Markdown file")
        if clean not in source:
            raise invalid(f"subagents: {path!r} is not in files", "missing_file")
        sub = posixpath.basename(clean)[:-3]
        if sub in subagents:
            raise invalid(f"subagents: two subagents are named {sub!r}")
        # Bob drops a subagent file it cannot parse without a word; refuse it here instead.
        problems = subagent_problems(sub, source[clean])
        if problems:
            where = "" if clean == f"agents/{sub}.md" else f" ({path!r} is stored as agents/{sub}.md)"
            raise invalid(f"subagents: {clean}{where}: " + "; ".join(problems), "invalid_subagent")
        out_files[f"agents/{sub}.md"] = source[clean]
        consumed.add(clean)
        subagents.append(sub)

    modes = manifest.get("modes")
    mode_slugs: list[str] = []
    if modes is not None:
        clean = _clean_path(modes, "modes")
        if clean not in source:
            raise invalid(f"modes: {modes!r} is not in files", "missing_file")
        try:
            parsed = yaml.safe_load(source[clean]) or {}
        except yaml.YAMLError as error:
            raise invalid(f"modes: {modes!r} is not valid YAML: {error}") from error
        if not isinstance(parsed, dict) or not isinstance(parsed.get("customModes", []), list):
            raise invalid("modes: the file must be Bob's custom_modes.yaml format (a customModes list)")
        mode_slugs = [m.get("slug") for m in parsed.get("customModes", []) if isinstance(m, dict)]
        out_files["modes.yaml"] = source[clean]
        consumed.add(clean)

    mcp_servers = manifest.get("mcp_servers") or {}
    if not isinstance(mcp_servers, dict) or not all(isinstance(v, dict) for v in mcp_servers.values()):
        raise invalid("mcp_servers must be an object of server name -> definition")
    _check_json(mcp_servers, "mcp_servers")

    hooks = manifest.get("hooks") or {}
    if not isinstance(hooks, dict):
        raise invalid("hooks must be an object of event name -> list of hooks")
    for event, entries in hooks.items():
        if not isinstance(entries, list):
            raise invalid(f"hooks.{event} must be a list")
        for i, entry in enumerate(entries):
            if not isinstance(entry, dict):
                raise invalid(f"hooks.{event}[{i}] must be an object")
            bad = [k for k in entry if k not in HOOK_KEYS]
            if bad:
                raise invalid(f"unknown manifest key: 'hooks.{event}[{i}].{bad[0]}'", "unknown_key")
            command = entry.get("command")
            if not isinstance(command, str) or not command:
                raise invalid(f"hooks.{event}[{i}].command is required")
            problem = hook_timeout_problem(entry.get("timeout"))
            if problem:
                raise invalid(f"hooks.{event}[{i}].{problem}")
            if command.startswith("./"):
                script = _clean_path(command.split()[0], f"hooks.{event}[{i}].command")
                if script not in source:
                    warnings.append(f"hooks.{event}[{i}]: {script} is not in files")
    _check_json(hooks, "hooks")

    approval = manifest.get("approval", "ask")
    if approval not in APPROVALS:
        raise invalid("approval must be 'ask' or 'auto'")

    limits = manifest.get("limits") or {}
    if not isinstance(limits, dict):
        raise invalid("limits must be an object")
    bad = [k for k in limits if k not in LIMIT_KEYS]
    if bad:
        raise invalid(f"unknown manifest key: 'limits.{bad[0]}'", "unknown_key")
    max_turns, max_cost = limits.get("max_turns"), limits.get("max_cost")
    if max_turns is not None and (type(max_turns) is not int or max_turns < 1):
        raise invalid("limits.max_turns must be a positive integer")
    if max_cost is not None and (type(max_cost) not in (int, float) or max_cost <= 0):
        raise invalid("limits.max_cost must be a positive number")

    secrets = _string_list(manifest.get("secrets"), "secrets")
    for s in secrets:
        if not SECRET.fullmatch(s):
            raise invalid(f"secrets: {s!r} must match [A-Z][A-Z0-9_]*")
    secrets = list(dict.fromkeys(secrets))
    for ref in sorted(set(PLACEHOLDER.findall(json.dumps(mcp_servers)))):
        if ref not in secrets:
            warnings.append(f"mcp_servers uses ${{{ref}}}, which is not in secrets; the sandbox must get it from the environment")

    if mode is None and not instructions.strip():
        raise invalid("the manifest body (instructions) is empty and no mode is set")
    if mode is not None:
        # The modes the runtime can start in (bobos_agent.materialize.start_mode): Bob Shell's
        # built-in modes, the slugs of the modes file, and the agent's own mode.
        valid = [*BUILTIN_MODES, *[s for s in mode_slugs if isinstance(s, str)]]
        if instructions.strip():
            valid.append(mode_slug(name))
        if mode not in valid:
            raise invalid(f"mode {mode!r} is not a mode of this agent; valid modes: {', '.join(dict.fromkeys(valid))}",
                          "unknown_mode")

    # Every other file of the folder is kept where it is (rules/, hooks/, ...).
    for path, text in source.items():
        if path not in consumed:
            out_files.setdefault(path, text)

    definition = {
        "name": name,
        "description": description or "",
        "instructions": instructions,
        "groups": groups,
        "mode": mode,
        "skills": skills,
        "subagents": subagents,
        "mcp_servers": mcp_servers,
        "hooks": hooks,
        "approval": approval,
        "max_turns": max_turns,
        "max_cost": float(max_cost) if max_cost is not None else None,
        "secrets": secrets,
        "files": dict(sorted(out_files.items())),
    }
    size = len(json.dumps(definition).encode())
    if size > MAX_DEFINITION:
        raise ApiError(413, "definition_too_large", f"The compiled agent is {size // 1024} KB; the limit is 700 KB")
    return Compiled(definition, warnings)


def _file_part(path: str) -> str:
    if path.startswith("skills/"):
        return "skills"
    if path.startswith("agents/"):
        return "subagents"
    if path.startswith("rules/"):
        return "rules"
    if path.startswith("hooks/"):
        return "hooks"
    if path == "modes.yaml":
        return "modes"
    return "files"


def changes(old: dict[str, Any] | None, new: dict[str, Any]) -> list[str]:
    """The parts of the definition that differ. A changed file is reported as the part it belongs to."""
    old = old or {}
    parts: list[str] = []

    def add(part: str) -> None:
        if part not in parts:
            parts.append(part)

    for key in DEFINITION_KEYS:
        if key == "files":
            before, after = old.get("files") or {}, new.get("files") or {}
            for path in sorted(set(before) | set(after)):
                if before.get(path) != after.get(path):
                    add(_file_part(path))
        elif old.get(key) != new.get(key):
            add(key)
    return parts
