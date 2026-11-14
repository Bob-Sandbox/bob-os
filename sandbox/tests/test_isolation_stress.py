"""Stress test for network isolation between sandboxes. Not run by default.

    BOBOS_STRESS=40 uv run pytest tests/test_isolation_stress.py -s
    BOBOS_STRESS=40 BOBOS_STRESS_CHURN=1 uv run pytest tests/test_isolation_stress.py -s

Each round starts two sandboxes with `SandboxManager.start_turn` (firewall included), runs
a web server in one ("the peer"), and probes from the other's network namespace: the peer,
a web server on a normal network ("the server network") and a port the host publishes on
127.0.0.1 must be unreachable, the internet reachable. Rounds run `BOBOS_STRESS_PARALLEL`
at a time (default 4). With `BOBOS_STRESS_CHURN=1`, a background task creates and removes
unrelated networks with containers the whole time, alternating plain, `isolate=true` and
`isolate=strict` ones, as other stacks on the same machine do. Tearing down an isolated
network is what switched netavark's isolation off for the whole machine.

`BOBOS_STRESS_MODE=netavark` runs the old design instead (a strict network for each turn,
no firewall), to measure the failure rate before the fix.
"""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from typing import Any, Dict, List

import pytest

from bobos_sandbox import SandboxManager
from conftest import free_port

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.environ.get("BOBOS_STRESS"), reason="set BOBOS_STRESS=<rounds> to run"),
]

PROBE = """
import sys, urllib.request
for url in sys.argv[1:]:
    try:
        urllib.request.urlopen(url, timeout=3).read(1); print("REACH", url)
    except Exception:
        print("BLOCK", url)
"""


async def sh(*args: str, check: bool = True) -> str:
    process = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, err = await process.communicate()
    if check and process.returncode:
        raise RuntimeError(f"{' '.join(args[:4])}: {err.decode()[:300]}")
    return out.decode().strip()


async def ip_of(container: str, network: str) -> str:
    return await sh("podman", "inspect", container, "--format",
                    "{{(index .NetworkSettings.Networks \"%s\").IPAddress}}" % network)


async def churn(prefix: str, image: str, stop: asyncio.Event) -> int:
    count = 0
    while not stop.is_set():
        name = f"{prefix}-churn-{uuid.uuid4().hex[:6]}"
        options = [[], ["--opt", "isolate=true"], ["--opt", "isolate=strict"]][count % 3]
        await sh("podman", "network", "create", *options, name, check=False)
        await sh("podman", "run", "-d", "--name", name, "--network", name, image, "sleep", "30", check=False)
        await asyncio.sleep(0.2)
        await sh("podman", "rm", "-f", "-t", "0", name, check=False)
        await sh("podman", "network", "rm", name, check=False)
        count += 1
    return count


async def probe(netns_of: str, image: str, *urls: str) -> str:
    return await sh("podman", "run", "--rm", "--network", f"container:{netns_of}", "--user", "1000",
                    "--cap-drop", "ALL", image, "python", "-c", PROBE, *urls)


def verdict(i: int, out: str, peer: str, targets: Dict[str, str]) -> Dict[str, Any]:
    return {"round": i, "peer": f"REACH {peer}" in out, "server": f"REACH {targets['server']}" in out,
            "host": f"REACH {targets['host']}" in out, "internet": "REACH https://pypi.org" in out}


async def firewall_round(manager: SandboxManager, image: str, i: int, targets: Dict[str, str]) -> Dict[str, Any]:
    a = await manager.start_turn(f"sesn_r{i}a", 1, image, {})
    b = await manager.start_turn(f"sesn_r{i}b", 1, image, {})
    try:
        await sh("podman", "exec", "-d", b.name, "python", "-m", "http.server", "8000")
        await asyncio.sleep(1)
        peer = f"http://{await ip_of(b.name, manager.shared_network)}:8000/"
        out = await probe(a.name, image, peer, targets["server"], targets["host"], "https://pypi.org/simple/")
        return verdict(i, out, peer, targets)
    finally:
        await a.finish(5)
        await b.finish(5)


async def netavark_round(prefix: str, image: str, i: int, targets: Dict[str, str]) -> Dict[str, Any]:
    """The design before the fix: one isolate=strict network per sandbox, no firewall."""
    peer_net, probe_net, web = f"{prefix}-r{i}-peer-net", f"{prefix}-r{i}-probe-net", f"{prefix}-r{i}-web"
    try:
        for net in (peer_net, probe_net):
            await sh("podman", "network", "create", "--opt", "isolate=strict", net)
        await sh("podman", "run", "-d", "--name", web, "--network", peer_net, image, "python", "-m", "http.server", "8000")
        peer = f"http://{await ip_of(web, peer_net)}:8000/"
        await asyncio.sleep(1)
        out = await sh("podman", "run", "--rm", "--network", probe_net, image, "python", "-c", PROBE,
                       peer, targets["server"], targets["host"], "https://pypi.org/simple/")
        return verdict(i, out, peer, targets)
    finally:
        await sh("podman", "rm", "-f", "-t", "0", web, check=False)
        await sh("podman", "network", "rm", peer_net, probe_net, check=False)


async def test_isolation_stress(image: str, prefix: str) -> None:
    rounds = int(os.environ["BOBOS_STRESS"])
    parallel = int(os.environ.get("BOBOS_STRESS_PARALLEL", "4"))
    old_design = os.environ.get("BOBOS_STRESS_MODE") == "netavark"
    manager = SandboxManager(prefix)
    server_net, server, hostweb = f"{prefix}-servernet", f"{prefix}-server", f"{prefix}-hostweb"
    port = free_port()
    await sh("podman", "network", "create", server_net)
    await sh("podman", "run", "-d", "--name", server, "--network", server_net, image, "python", "-m", "http.server", "8000")
    await sh("podman", "run", "-d", "--name", hostweb, "-p", f"127.0.0.1:{port}:8000", image, "python", "-m", "http.server", "8000")
    targets = {"server": f"http://{await ip_of(server, server_net)}:8000/", "host": f"http://host.containers.internal:{port}/"}
    stop = asyncio.Event()
    churner = asyncio.create_task(churn(prefix, image, stop)) if os.environ.get("BOBOS_STRESS_CHURN") else None
    gate = asyncio.Semaphore(parallel)
    started = time.monotonic()

    async def guarded(i: int) -> Dict[str, Any]:
        async with gate:
            if old_design:
                return await netavark_round(prefix, image, i, targets)
            return await firewall_round(manager, image, i, targets)

    results: List[Dict[str, Any]] = await asyncio.gather(*(guarded(i) for i in range(rounds)))
    stop.set()
    churned = await churner if churner else 0
    leaks = [r for r in results if r["peer"] or r["server"] or (r["host"] and not old_design)]
    print(f"\n{'netavark strict networks' if old_design else 'in-namespace firewall'}: {rounds} rounds, "
          f"{parallel} in parallel, {churned} churn networks, {time.monotonic() - started:.0f} s: "
          f"{len(leaks)} leaked ({100 * len(leaks) / rounds:.1f} %): peer {sum(r['peer'] for r in results)}, "
          f"server {sum(r['server'] for r in results)}, host {sum(r['host'] for r in results)}, "
          f"no internet {sum(not r['internet'] for r in results)}")
    for r in leaks[:5]:
        print("  leak:", r)
    assert not leaks
    assert all(r["internet"] for r in results)
