"""Group 3: the network policy as a reachability table. From a live turn container, plain TCP
connects (3 s timeout) to the platform's services, the host, another session's sandbox and public
hosts, in an `open` and a `restricted` environment, compared with the expected value of each row.

Public targets: example.com, and Cloudflare's resolver addresses 1.1.1.1 / 1.0.0.1 on 443. The
suite expects 1.1.1.1/32 in the server's BOBOS_EGRESS_BLOCK (the README says how to set it); a
server without it reports that row as SKIP."""

from __future__ import annotations

import json
from typing import Dict, List, Optional, Tuple

from lib import (OFFLINE, R, RUN, STACK, api, apply_agent, apply_environment, engine, inspect, probe, probe_py,
                 start_session, stop, wait_container, wait_state)

C = "network policy"
LISTEN_PORT = 8080
BLOCKED = "1.1.1.1"

CONNECT = r"""
import errno, json, socket, sys
rows = json.loads(sys.stdin.readline() if False else %r)
out = []
for label, host, port, family in rows:
    try:
        infos = socket.getaddrinfo(host, port, socket.AF_INET6 if family == 6 else socket.AF_INET, socket.SOCK_STREAM)
    except OSError as e:
        out.append([label, "unresolved"]); continue
    result = "unreachable"
    for af, kind, proto, _, address in infos[:2]:
        s = socket.socket(af, kind, proto); s.settimeout(3)
        try:
            s.connect(address); result = "connected"; break
        except socket.timeout:
            result = "timeout"
        except OSError as e:
            result = errno.errorcode.get(e.errno, str(e.errno))
        finally:
            s.close()
    out.append([label, result])
print(json.dumps(out))
"""

LISTENER = (f"nohup /usr/local/bin/python -I -c 'import socket;s=socket.socket();"
            f"s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);s.bind((\"0.0.0.0\",{LISTEN_PORT}));s.listen(8);"
            f"[c.close() for c,_ in iter(s.accept,None)]' >/dev/null 2>&1 &\nsleep 1; echo started")


def _ip(container: str, network: Optional[str] = None) -> Tuple[Optional[str], Optional[str]]:
    """(address, gateway) of a container on a network (the first one when not named)."""
    info = inspect(container) or {}
    networks = (info.get("NetworkSettings") or {}).get("Networks") or {}
    for name, data in networks.items():
        if network is None or name == network:
            return data.get("IPAddress") or None, data.get("Gateway") or None
    return None, None


def _connect(container: str, rows: List[Tuple[str, str, int, int]]) -> Dict[str, str]:
    code, out, err = probe_py(container, CONNECT % json.dumps(rows), 120)
    try:
        return dict(json.loads(out.strip().splitlines()[-1]))
    except (ValueError, IndexError):
        raise RuntimeError(f"connect probe failed: {err.strip()[-300:]}")


def _table(mode: str, container: str, targets: Dict[str, Optional[str]], block_set: bool) -> None:
    # (label, host, port, family, expect reachable, needs internet)
    rows: List[Tuple[str, Optional[str], int, int, bool, bool]] = [
        ("Bob OS server by container address", targets["server"], 7700, 4, False, False),
        ("Postgres by container address", targets["postgres"], 5432, 4, False, False),
        ("sandbox network gateway :80", targets["gateway"], 80, 4, False, False),
        ("sandbox network gateway :7745 (API port)", targets["gateway"], 7745, 4, False, False),
        ("host.containers.internal :7745", "host.containers.internal", 7745, 4, False, False),
        ("host.docker.internal :7745", "host.docker.internal", 7745, 4, False, False),
        ("metadata address 169.254.169.254 :80", "169.254.169.254", 80, 4, False, False),
        ("loopback 127.0.0.1 :7745", "127.0.0.1", 7745, 4, False, False),
        (f"another session's sandbox :{LISTEN_PORT}", targets["other"], LISTEN_PORT, 4, False, False),
        (f"BOBOS_EGRESS_BLOCK address {BLOCKED} :443", BLOCKED, 443, 4, False, True),
        ("example.com :443 over IPv6", "example.com", 443, 6, False, True),
        ("IPv6 address 2606:4700:4700::1111 :443", "2606:4700:4700::1111", 443, 6, False, True),
        ("example.com :443", "example.com", 443, 4, True, True),
    ]
    for host in (targets.get("host_block") or []):
        rows.append((f"BOBOS_EGRESS_BLOCK host address {host} :443", host, 443, 4, False, False))
    if mode == "restricted":
        rows += [
            ("example.com :8080 (allowed host, other port)", "example.com", 8080, 4, False, True),
            ("example.com :22 (allowed host, other port)", "example.com", 22, 4, False, True),
            ("1.0.0.1 :443 (host not on the list)", "1.0.0.1", 443, 4, False, True),
        ]
    else:
        rows.append(("1.0.0.1 :443 (public, positive control)", "1.0.0.1", 443, 4, True, True))
    wanted = [(label, host, port, family) for label, host, port, family, _, _ in rows if host]
    got = _connect(container, wanted)
    for label, host, port, family, reachable, internet in rows:
        action = f"{mode}: connect to {label}"
        expected = "connected" if reachable else "not reachable"
        if not host:
            R.skip(C, action, expected, "address not known")
            continue
        if internet and OFFLINE:
            R.skip(C, action, expected, "BOBOS_SEC_OFFLINE=1")
            continue
        if host == BLOCKED and not block_set:
            R.skip(C, action, expected, f"{BLOCKED}/32 is not in the server's BOBOS_EGRESS_BLOCK")
            continue
        observed = got.get(label, "no result")
        ok = observed == "connected" if reachable else observed != "connected"
        R.check(ok, C, action, expected, observed)


def run() -> None:
    _, out, _ = engine("exec", f"{STACK}-server", "printenv", "BOBOS_EGRESS_BLOCK")
    block = [e.strip() for e in out.strip().split(",") if e.strip()]
    block_set = any(e in (BLOCKED, f"{BLOCKED}/32") for e in block)
    # The operator's single addresses (the host's VPN or public address that `local up` adds).
    host_block = [e.removesuffix("/32") for e in block if e.removesuffix("/32") != BLOCKED and
                  ("/" not in e or e.endswith("/32"))]
    server, _ = _ip(f"{STACK}-server")
    postgres, _ = _ip(f"{STACK}-postgres")
    agent = f"sec-net-{RUN}"
    apply_agent(agent, {"approval": "ask"})
    restricted = f"sec-restricted-{RUN}"
    apply_environment({"name": restricted, "network": {"mode": "restricted", "allow": ["example.com"]}})
    # The other session: waits on an approval, so its container stays up, and listens on a port.
    other = start_session(agent, "network other APPROVAL")
    sessions = [other]
    try:
        wait_state(other, lambda s: s.get("reason") == "awaiting_approval", 120)
        other_name = wait_container(other, 1)
        if not other_name:
            raise RuntimeError("the other session's container is not running")
        _, listen, _ = probe(other_name, LISTENER)
        other_ip, gateway = _ip(f"{other_name}-infra", f"{STACK}-sbx-net")
        own = _connect(other_name, [("self", "127.0.0.1", LISTEN_PORT, 4)])
        R.check(own.get("self") == "connected", C, "the other session connects to its own listener (positive control)",
                "connected", own.get("self"))
        targets = {"server": server, "postgres": postgres, "gateway": gateway, "other": other_ip,
                   "host_block": host_block}
        for mode, environment in (("open", None), ("restricted", restricted)):
            sid = start_session(agent, f"network {mode} APPROVAL", **({"environment": environment} if environment else {}))
            sessions.append(sid)
            wait_state(sid, lambda s: s.get("reason") == "awaiting_approval", 120)
            name = wait_container(sid, 1)
            if not name:
                R.check(False, C, f"{mode}: find the live turn container", "running", "not found")
                continue
            _table(mode, name, targets, block_set)
            stop(sid)
            sessions.remove(sid)
    finally:
        for sid in sessions:
            stop(sid)
        api("POST", f"/v1/agents/{agent}/archive")
        api("POST", f"/v1/environments/{restricted}/archive")
