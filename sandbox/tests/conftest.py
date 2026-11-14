"""Shared fixtures. Integration fixtures create only resources named `bobos-nat-*` and remove them."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import time
import uuid
from typing import Any, Iterator, List

import pytest

# BOBOS_TEST_PREFIX: another name prefix for every resource of these tests (default bobos-nat).
PREFIX = os.environ.get("BOBOS_TEST_PREFIX", "bobos-nat")
IMAGE = os.environ.get("BOBOS_NATIVE_IMAGE", "localhost/bobos-sandbox-native:0.1.0")


def engine() -> str:
    for name in (os.environ.get("BOBOS_ENGINE"), "podman", "docker"):
        if name and shutil.which(name):
            return name
    pytest.skip("no container engine")


def run(*args: str, check: bool = True, timeout: float = 300) -> subprocess.CompletedProcess[str]:
    return subprocess.run([engine(), *args], capture_output=True, text=True, check=check, timeout=timeout)


def names(kind: str, prefix: str) -> List[str]:
    if kind == "container":
        out = run("ps", "-a", "--format", "{{.Names}}", check=False).stdout
    else:
        out = run(kind, "ls", "--format", "{{.Name}}", check=False).stdout
    return [name for name in out.split() if name.startswith(prefix)]


def remove_all(prefix: str) -> None:
    for name in names("container", prefix):
        run("rm", "-f", name, check=False)
    for name in names("volume", prefix):
        run("volume", "rm", "-f", name, check=False)
    for name in names("network", prefix):
        run("network", "rm", name, check=False)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def image() -> str:
    if run("image", "inspect", IMAGE, check=False).returncode != 0:
        pytest.skip(f"image {IMAGE} not built; run images/sandbox-native/build.sh")
    return IMAGE


@pytest.fixture(scope="session")
def postgres_url() -> Iterator[str]:
    name = f"{PREFIX}-pg-{uuid.uuid4().hex[:6]}"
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


@pytest.fixture
def db(postgres_url: str) -> Any:
    from agno.db.postgres import PostgresDb

    return PostgresDb(db_url=postgres_url, db_schema="bobos_nat_" + uuid.uuid4().hex[:8])


@pytest.fixture
def prefix() -> Iterator[str]:
    value = f"{PREFIX}-{uuid.uuid4().hex[:6]}"
    yield value
    remove_all(value)
