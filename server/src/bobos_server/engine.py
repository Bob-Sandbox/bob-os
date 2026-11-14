"""The container engine, driven through its CLI (podman, podman-remote or docker), as Agno's sandbox does."""

from __future__ import annotations

import asyncio
import shutil


def detect(configured: str | None) -> str:
    if configured:
        return configured
    for candidate in ("podman", "podman-remote", "docker"):
        if shutil.which(candidate):
            return candidate
    return "podman"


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


async def image_exists(binary: str, image: str) -> bool:
    code, _ = await run(binary, "image", "inspect", image, timeout=30)
    return code == 0
