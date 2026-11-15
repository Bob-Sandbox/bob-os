"""The container engine, driven through its CLI (podman, podman-remote or docker), as Agno's sandbox does."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from typing import Any

# The OCI label with the release version; every Bob OS image carries it (images/README.md).
VERSION_LABEL = "org.opencontainers.image.version"


def detect(configured: str | None) -> str:
    """The configured CLI, else the first installed one that answers. The server image has both
    podman-remote and docker: on a Podman socket only podman-remote speaks the full API, on a
    Docker socket only docker answers, so the one that answers wins."""
    if configured:
        return configured
    found = [c for c in ("podman", "podman-remote", "docker") if shutil.which(c)]
    for candidate in found:
        try:
            if subprocess.run([candidate, "version"], capture_output=True, timeout=15).returncode == 0:
                return candidate
        except (OSError, subprocess.TimeoutExpired):
            continue
    return found[0] if found else "podman"


async def run(binary: str, *args: str, stdin: bytes | None = None, timeout: float = 60) -> tuple[int, str]:
    """Run one engine command; returns (exit code, stdout+stderr)."""
    try:
        process = await asyncio.create_subprocess_exec(
            binary, *args,
            stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
    except FileNotFoundError:
        return 127, f"{binary}: not found"
    try:
        out, _ = await asyncio.wait_for(process.communicate(stdin), timeout)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        return 124, f"{binary} {' '.join(args[:2])}: timed out after {timeout:.0f}s"
    except asyncio.CancelledError:
        # A cancelled caller (a superseded build) must not leave the engine command running.
        if process.returncode is None:
            process.kill()
            await asyncio.shield(process.wait())
        raise
    return process.returncode or 0, out.decode(errors="replace")


async def ok(binary: str) -> bool:
    code, _ = await run(binary, "version", timeout=15)
    return code == 0


async def rootless(binary: str) -> bool | None:
    """Whether the engine behind the CLI runs rootless; None when it cannot be told."""
    code, out = await run(binary, "info", "--format", "{{.Host.Security.Rootless}}", timeout=30)
    if code == 0 and out.strip() in ("true", "false"):
        return out.strip() == "true"
    code, out = await run(binary, "info", "--format", "{{json .SecurityOptions}}", timeout=30)  # Docker
    if code != 0:
        return None
    return "rootless" in out


async def image_exists(binary: str, image: str) -> bool:
    code, _ = await run(binary, "image", "inspect", image, timeout=30)
    return code == 0


async def image_labels(binary: str, image: str) -> dict[str, str] | None:
    """The labels of a local image; None when the engine does not have it."""
    code, out = await run(binary, "image", "inspect", "--format", "{{json .Config.Labels}}", image, timeout=30)
    if code != 0:
        return None
    try:
        return json.loads(out.strip().splitlines()[-1]) or {}
    except (ValueError, IndexError):
        return {}


def parse_ps(output: str) -> list[dict[str, Any]]:
    """`ps --format json` of Podman (one JSON array, Labels a map, Names a list) or Docker (one
    object per line, Labels a "k=v,k=v" string, Names a string), as {name, state, labels}."""
    text = output.strip()
    if not text:
        return []
    try:
        items = json.loads(text) if text.startswith("[") else [json.loads(line) for line in text.splitlines() if line.strip()]
    except ValueError:
        return []
    result = []
    for item in items:
        names = item.get("Names")
        name = names[0] if isinstance(names, list) and names else names
        labels = item.get("Labels") or {}
        if isinstance(labels, str):
            labels = dict(pair.split("=", 1) for pair in labels.split(",") if "=" in pair)
        result.append({"name": name, "state": str(item.get("State", "")).lower(), "labels": labels})
    return result


async def containers(binary: str, label: str) -> list[dict[str, Any]]:
    """Every container (running or not) that carries the label `key=value`."""
    code, out = await run(binary, "ps", "-a", "--filter", f"label={label}", "--format", "json", timeout=30)
    return parse_ps(out) if code == 0 else []
