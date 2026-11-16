"""Agents: compiled definitions stored as versioned Agno component configs of a `BobAgent`.

The component id is the manifest name in the project `default`, and `<project>.<name>` in every
other project (docs/PROJECTS.md section 8). The API shows only the name. Each config is what `BobAgent.to_dict()` writes:
`{"sdk": "bob-agent-sdk", "name", "description", <the other section 2 keys>}`, so Agno's
own loaders rebuild a `BobAgent` from it. A new version is stored only when the compiled
definition changes.
"""

from __future__ import annotations

from typing import Any

from agno.db.base import ComponentType
from agno.db.postgres import PostgresDb
from sqlalchemy import text

from bobos_server import db as tables
from bobos_server import manifest
from bobos_server.errors import ApiError, not_found
from bobos_server.projects import DEFAULT

SDK = "bob-agent-sdk"


def to_config(definition: dict[str, Any]) -> dict[str, Any]:
    return {"sdk": SDK, **definition}


def from_config(config: dict[str, Any]) -> dict[str, Any]:
    """The section 2 definition from a stored config (drops Agno's own keys)."""
    return {key: config.get(key) for key in manifest.DEFINITION_KEYS}


def _archived(component: dict) -> bool:
    return bool((component.get("metadata") or {}).get("archived"))


def component_id(project: str, name: str) -> str:
    """The Agno component id of agent `name` of `project`. A name has no dot, so the ids never collide."""
    if not manifest.NAME.fullmatch(name):
        raise not_found("Agent", name)  # never a component id of another project
    return name if project == DEFAULT else f"{project}.{name}"


def _in_project(project: str, cid: str) -> str | None:
    """The agent name of component id `cid` if it belongs to `project`, else None."""
    if project == DEFAULT:
        return cid if "." not in cid else None
    head, dot, name = cid.partition(".")
    return name if dot and head == project else None


class AgentStore:
    def __init__(self, agno_db: PostgresDb) -> None:
        self.db = agno_db

    def _component(self, agent_id: str) -> dict | None:
        row = self.db.get_component(agent_id)
        if row is None:
            return None
        if (row.get("metadata") or {}).get("sdk") != SDK:
            raise ApiError(409, "not_a_bob_agent", f"Component {agent_id!r} exists and is not a Bob OS agent")
        return row

    def _definition(self, agent_id: str, version: int | None = None) -> tuple[int, dict, dict] | None:
        row = self.db.get_config(agent_id, version=version)
        if row is None or not isinstance(row.get("config"), dict):
            return None
        return int(row["version"]), from_config(row["config"]), row

    def apply(self, project: str, body: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
        compiled = manifest.compile_manifest(body.get("manifest"), body.get("instructions"), body.get("files"))
        cid = component_id(project, compiled.definition["name"])
        if dry_run:
            return self._apply(cid, compiled, dry_run)
        # One apply of an agent at a time, across threads and servers: two applies of the same new
        # definition must not both see it as changed and each add a version.
        with self.db.db_engine.connect() as lock:
            lock.execute(text("SELECT pg_advisory_lock(hashtext(:key))"), {"key": "bobos-agent:" + cid})
            try:
                return self._apply(cid, compiled, dry_run)
            finally:
                lock.execute(text("SELECT pg_advisory_unlock(hashtext(:key))"), {"key": "bobos-agent:" + cid})
                lock.commit()

    def _apply(self, cid: str, compiled: manifest.Compiled, dry_run: bool) -> dict[str, Any]:
        definition = compiled.definition
        agent_id = definition["name"]
        component = self._component(cid)
        current = self._definition(cid) if component is not None else None
        archived = component is not None and _archived(component)
        if current is not None and current[1] == definition and not archived:
            return {"id": agent_id, "version": current[0], "action": "unchanged", "changes": [],
                    "warnings": compiled.warnings}
        parts = manifest.changes(current[1] if current else None, definition)
        if current is None:  # a new agent reports the parts it has
            parts = [p for p in parts if p not in definition or definition[p] not in (None, "", [], {})]
        action = "update" if current is not None else "create"
        if current is not None and current[1] == definition:
            parts = ["archived"]  # only restoring an archived agent
        next_version = (current[0] if current else 0) + 1
        if dry_run:
            version = current[0] if current is not None and current[1] == definition else next_version
            return {"id": agent_id, "version": version, "action": action, "changes": parts,
                    "warnings": compiled.warnings, "dry_run": True}
        version = current[0] if current is not None and current[1] == definition else None
        self.db.upsert_component(
            component_id=cid,
            component_type=ComponentType.AGENT,
            name=agent_id,
            description=definition["description"] or None,
            metadata={**((component or {}).get("metadata") or {}), "sdk": SDK, "archived": False},
        )
        if version is None:
            stored = self.db.upsert_config(component_id=cid, config=to_config(definition), stage="published")
            version = int(stored["version"])
        return {"id": agent_id, "version": version, "action": action, "changes": parts, "warnings": compiled.warnings}

    def list(self, project: str) -> list[dict[str, Any]]:
        result = []
        offset = 0
        while True:
            rows, total = self.db.list_components(
                component_type=ComponentType.AGENT, limit=100, offset=offset
            )
            for row in rows:
                name = _in_project(project, row["component_id"])
                if name is None or (row.get("metadata") or {}).get("sdk") != SDK:
                    continue
                result.append({
                    "id": name,
                    "name": name,
                    "description": row.get("description") or "",
                    "version": row.get("current_version"),
                    "updated_at": tables.iso(row.get("updated_at")),
                    "archived": _archived(row),
                })
            offset += len(rows)
            if not rows or offset >= total:
                break
        return sorted(result, key=lambda a: a["id"])

    def get(self, project: str, agent_id: str, version: int | None = None) -> dict[str, Any]:
        cid = component_id(project, agent_id)
        component = self._component(cid)
        if component is None:
            raise not_found("Agent", agent_id)
        found = self._definition(cid, version)
        if found is None:
            raise ApiError(404, "not_found", f"Agent {agent_id!r} has no version {version}")
        number, definition, row = found
        return {
            "id": agent_id,
            "name": agent_id,
            "version": number,
            "definition": definition,
            "archived": _archived(component),
            "created_at": tables.iso(row.get("created_at") or component.get("created_at")),
            "updated_at": tables.iso(row.get("updated_at") or component.get("updated_at")),
        }

    def versions(self, project: str, agent_id: str) -> list[dict[str, Any]]:
        cid = component_id(project, agent_id)
        if self._component(cid) is None:
            raise not_found("Agent", agent_id)
        rows = self.db.list_configs(cid)
        return [{"version": r["version"], "created_at": tables.iso(r.get("created_at"))}
                for r in sorted(rows, key=lambda r: r["version"])]

    def archive(self, project: str, agent_id: str) -> dict[str, Any]:
        cid = component_id(project, agent_id)
        component = self._component(cid)
        if component is None:
            raise not_found("Agent", agent_id)
        if not _archived(component):
            # A flag, not Agno's soft delete: a soft-deleted component's versions cannot be read,
            # and archived agents must stay readable (sessions record the version they used).
            self.db.upsert_component(component_id=cid, component_type=ComponentType.AGENT,
                                     metadata={**(component.get("metadata") or {}), "archived": True})
        return {"id": agent_id, "archived": True}

    def resolve(self, project: str, agent_id: str, version: int | None) -> tuple[int, dict[str, Any]]:
        """The definition a new session runs: the current version, or an explicit one."""
        cid = component_id(project, agent_id)
        component = self._component(cid)
        if component is None:
            raise not_found("Agent", agent_id)
        if _archived(component) and version is None:
            raise ApiError(409, "agent_archived", f"Agent {agent_id!r} is archived; apply it again to use it")
        found = self._definition(cid, version)
        if found is None:
            raise ApiError(404, "not_found", f"Agent {agent_id!r} has no version {version}")
        return found[0], found[1]
