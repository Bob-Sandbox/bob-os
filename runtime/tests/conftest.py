"""Shared fixtures. Integration fixtures create only resources named `bobos-rt-*` and remove them."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import time
import uuid
from pathlib import Path
from typing import Iterator

import pytest

PREFIX = "bobos-rt"
IMAGE = os.environ.get("BOBOS_TEST_IMAGE", "localhost/bobos-sandbox:0.1.0")
SITE_PACKAGES = Path(__file__).resolve().parents[1] / ".venv" / "lib" / "python3.12" / "site-packages"


def engine() -> str:
    for name in (os.environ.get("BOBOS_ENGINE"), "podman", "docker"):
        if name and shutil.which(name):
            return name
    pytest.skip("no container engine")


def run(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run([engine(), *args], capture_output=True, text=True, check=check, timeout=300)


def ours(kind: str, prefix: str) -> list[str]:
    fmt = "{{.Name}}" if kind == "volume" else "{{.Names}}" if kind == "container" else "{{.Name}}"
    out = run(kind, "ls" if kind != "container" else "ps", *(["-a"] if kind == "container" else []),
              "--format", fmt, check=False).stdout
    return [name for name in out.split() if name.startswith(prefix)]


def remove_all(prefix: str) -> None:
    for name in ours("container", prefix):
        run("rm", "-f", "-v", name, check=False)
    for name in ours("volume", prefix):
        run("volume", "rm", "-f", name, check=False)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def image() -> str:
    if run("image", "exists", IMAGE, check=False).returncode != 0 and run("image", "inspect", IMAGE, check=False).returncode != 0:
        pytest.skip(f"image {IMAGE} not built; run images/sandbox/build.sh")
    return IMAGE


@pytest.fixture(scope="session")
def postgres_url() -> Iterator[str]:
    name = f"{PREFIX}-pg"
    run("rm", "-f", "-v", name, check=False)
    port = free_port()
    run("run", "-d", "--name", name, "-e", "POSTGRES_USER=ai", "-e", "POSTGRES_PASSWORD=ai", "-e", "POSTGRES_DB=ai",
        "-p", f"127.0.0.1:{port}:5432", "docker.io/library/postgres:17")
    try:
        for _ in range(120):
            if run("exec", name, "pg_isready", "-U", "ai", "-d", "ai", check=False).returncode == 0:
                break
            time.sleep(0.5)
        time.sleep(1)
        yield f"postgresql+psycopg://ai:ai@127.0.0.1:{port}/ai"
    finally:
        run("rm", "-f", "-v", name, check=False)


@pytest.fixture(scope="session")
def network() -> Iterator[str]:
    name = f"{PREFIX}-net"
    yield name
    run("network", "rm", "-f", name, check=False)


@pytest.fixture
def sandbox_prefix() -> Iterator[str]:
    prefix = f"{PREFIX}-sbx-{uuid.uuid4().hex[:6]}"
    yield prefix
    remove_all(prefix)


@pytest.fixture
def db(postgres_url: str):
    from agno.db.postgres import PostgresDb

    return PostgresDb(db_url=postgres_url, db_schema="bobos_rt_" + uuid.uuid4().hex[:8])
