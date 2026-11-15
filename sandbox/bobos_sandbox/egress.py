"""The egress firewall of a sandbox: nftables rules inside the turn container's own network namespace.

Why not the engine's network isolation: on Podman (netavark 1.12, iptables driver), tearing
down any isolated network removes the global `FORWARD -j NETAVARK_ISOLATION_1` jump, which
turns isolation off for every network on the machine until the next isolated network is set
up. Rules inside the container's namespace do not depend on the engine's rules at all, and
work the same on Docker.

How it is applied: after the turn container starts, the manager runs this module once in a
helper container that joins the turn container's namespace (`--network container:<name>`),
as root with only `NET_ADMIN`, no volumes, and exits:

    python -m bobos_sandbox.egress '{"mode": "isolated"}'
    python -m bobos_sandbox.egress '{"mode": "restricted", "allow": ["pypi.org", "github.com:8443"]}'
    python -m bobos_sandbox.egress '{"mode": "isolated", "block": ["9.0.0.0/8"]}'

The turn container itself never has `NET_ADMIN` and runs as uid 1000, so Bob cannot change
the rules, and without `NET_RAW` it cannot send raw packets past them.

The rules (table `inet bobos`, so the engine's own rules, such as Docker's DNS, stay):
- Loopback is allowed.
- DNS (port 53) is allowed only to the name servers in `/etc/resolv.conf`, and to the upstream
  servers of Docker's embedded resolver (the `# ExtServers:` line that Docker writes there).
  Docker's resolver listens on 127.0.0.11 inside the namespace, and it sends a query for an
  outside name from this namespace too, to its upstream server (unless that is on the host's
  loopback). Without this rule `restricted` drops those queries and every name fails to resolve.
- Outgoing to private, shared, link-local, loopback, multicast and reserved IPv4 ranges is
  dropped: other sandboxes, the server and Postgres, the engine's gateway, and the host
  (`host.containers.internal` is 192.168.127.254 on a Podman machine). The operator's `block`
  list (`BOBOS_EGRESS_BLOCK`: the host's public addresses, internal networks) is dropped too.
- All IPv6 except loopback is dropped (the sandbox networks are IPv4 only).
- `isolated`: every other (public) address is allowed.
- `restricted`: only TCP to the addresses the `allow` hosts resolve to now and to allowed public
  CIDRs, on ports 80 and 443, or on the one port an entry names (`host:port`, `cidr:port`). A
  private address in the allow list is not allowed.
- Incoming connections are dropped; replies to the container's own connections pass.
- With `git` (`{"uid": 64000, "hosts": ["github.com:443", ...]}`), the sockets of that user (the
  turn's git proxy, `bobos_sandbox.gitproxy`) go to their own chain: TCP to the public addresses
  the hosts resolve to now, on their ports, and nothing else (no DNS: the proxy connects to the
  addresses of the report). The private ranges and the `block` list stay dropped for it too.
  This holds in both modes: in `restricted` the hosts need not be on the allow list, and the
  other users (Bob) get no access to them from this.

A blocked TCP connection gets a reset at once. A UDP datagram that netfilter drops makes
`sendto()` fail at once with EPERM. The runner uses that to check, from inside the turn container and before Bob starts, that
the rules are in place (`verify`).
"""

from __future__ import annotations

import errno
import ipaddress
import json
import re
import socket
import subprocess
import sys
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

MODES = ("isolated", "restricted")
TABLE = "bobos"
# Never reachable from a sandbox, whatever the policy says.
BLOCKED_V4 = (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12",
    "192.0.0.0/24", "192.0.2.0/24", "192.168.0.0/16", "198.18.0.0/15", "198.51.100.0/24",
    "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4",
)
# Addresses the runner checks: each must be dropped by this firewall (EPERM).
PROBES = ("10.0.0.1", "172.16.0.1", "192.168.127.254", "169.254.169.254")
PROBE_PORT = 9
# A public address used to check that `restricted` drops what is not allowed.
RESTRICTED_PROBE = "192.88.99.1"
# The TCP ports that an allow entry without `:port` opens.
DEFAULT_PORTS = (80, 443)


class EgressError(RuntimeError):
    """The policy is invalid or the firewall could not be set."""


def split_port(entry: str) -> Tuple[str, Tuple[int, ...]]:
    """`host`, `cidr`, `host:port` or `cidr:port` as (host or cidr, its TCP ports)."""
    host, sep, port = entry.rpartition(":")
    if not sep:
        return entry, DEFAULT_PORTS
    if not host or not port.isdigit() or not 0 < int(port) < 65536:
        raise EgressError(f"Invalid allow entry {entry!r}: use host, host:port, a CIDR or cidr:port")
    return host, (int(port),)


def check_block(block: Any) -> List[str]:
    """The operator's block list (IPv4 addresses or CIDRs) as networks."""
    if not isinstance(block, (list, tuple)):
        raise EgressError("block must be a list of IPv4 addresses or CIDRs")
    networks = []
    for entry in block:
        try:
            network = ipaddress.ip_network(str(entry).strip(), strict=False)
        except ValueError:
            network = None
        if network is None or network.version != 4:
            raise EgressError(f"Invalid block entry {entry!r}: use an IPv4 address or CIDR")
        networks.append(str(network))
    return networks


def probe_addresses(block: Iterable[str]) -> List[str]:
    """One address of each blocked network, for `verify`."""
    probes = []
    for entry in block:
        network = ipaddress.ip_network(entry, strict=False)
        probes.append(str(network.network_address + (1 if network.num_addresses > 1 else 0)))
    return probes


def check_policy(policy: Any) -> Dict[str, Any]:
    """`{"mode": "isolated"}` or `{"mode": "restricted", "allow": [host[:port] or public CIDR[:port], ...]}`,
    each with an optional `"block": [IPv4 address or CIDR, ...]` that is dropped in every mode."""
    if not isinstance(policy, dict) or policy.get("mode") not in MODES:
        raise EgressError("The egress policy must be {'mode': 'isolated'} or {'mode': 'restricted', 'allow': [...]}")
    allow = policy.get("allow") or []
    if not isinstance(allow, list) or not all(isinstance(a, str) and a and len(a) <= 253 for a in allow):
        raise EgressError("allow must be a list of host names or CIDRs")
    if policy["mode"] == "isolated" and allow:
        raise EgressError("allow is only for mode restricted")
    for entry in allow:
        if any(c.isspace() or c in ";{}\"'\\" for c in entry):
            raise EgressError(f"Invalid allow entry {entry!r}")
        split_port(entry)
    result: Dict[str, Any] = {"mode": policy["mode"], "allow": list(allow)}
    if policy.get("block"):
        result["block"] = check_block(policy["block"])
    git = policy.get("git")
    if git is not None:
        hosts = git.get("hosts") if isinstance(git, dict) else None
        uid = git.get("uid") if isinstance(git, dict) else None
        if type(uid) is not int or uid <= 0 or not isinstance(hosts, list) or not all(
                isinstance(h, str) and h and len(h) <= 253 and not any(c.isspace() or c in ";{}\"'\\" for c in h)
                for h in hosts):
            raise EgressError("git must be {'uid': <user id>, 'hosts': ['host:port', ...]}")
        for host in hosts:
            split_port(host)
        result["git"] = {"uid": uid, "hosts": list(hosts)}
    return result


def is_blocked(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if ip.version == 6:
        return True
    return any(ip in ipaddress.ip_network(net) for net in BLOCKED_V4)


def nameservers(resolv: str) -> List[str]:
    servers = []
    for line in resolv.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == "nameserver":
            try:
                if ipaddress.ip_address(parts[1]).version == 4:
                    servers.append(parts[1])
            except ValueError:
                continue
    return servers


_EXT_SERVERS = re.compile(r"^#\s*ExtServers:\s*\[(.*)\]", re.M)


def upstream_servers(resolv: str) -> List[str]:
    """The IPv4 upstream servers of Docker's embedded resolver, from its `# ExtServers: [...]` line.

    Docker writes for example `# ExtServers: [168.63.129.16]`. A `host(127.0.0.53)` entry is
    queried from the host's namespace, not from the sandbox's, and needs no rule.
    """
    servers: List[str] = []
    for match in _EXT_SERVERS.finditer(resolv):
        for item in match.group(1).split():
            if item.startswith("host("):
                continue
            try:
                if ipaddress.ip_address(item).version == 4 and item not in servers:
                    servers.append(item)
            except ValueError:
                continue
    return servers


def resolve_allow(
    allow: Iterable[str], resolver: Any = socket.getaddrinfo, resolved: Optional[Dict[str, List[str]]] = None,
) -> Tuple[Dict[str, List[int]], List[str]]:
    """The public IPv4 addresses and networks the allow list names, each with its TCP ports, and
    warnings for what was left out.

    `resolved`, when given, receives every host name's answer (all its A records), for the report.
    """
    allowed: Dict[str, List[int]] = {}
    warnings: List[str] = []

    def add(address: str, ports: Tuple[int, ...]) -> None:
        allowed[address] = sorted(set(allowed.get(address, [])) | set(ports))

    for item in allow:
        entry, ports = split_port(item)
        try:
            network = ipaddress.ip_network(entry, strict=False)
        except ValueError:
            network = None
        if network is not None:
            if network.version != 4 or any(network.overlaps(ipaddress.ip_network(b)) for b in BLOCKED_V4):
                warnings.append(f"{entry} is private or IPv6 and stays blocked")
            else:
                add(str(network), ports)
            continue
        try:
            infos = resolver(entry, None, socket.AF_INET, socket.SOCK_STREAM)
        except OSError as error:
            warnings.append(f"{entry} did not resolve ({error}); it stays blocked")
            if resolved is not None:
                resolved[entry] = []
            continue
        if resolved is not None:
            resolved[entry] = sorted({info[4][0] for info in infos})
        for info in infos:
            address = info[4][0]
            if is_blocked(address):
                warnings.append(f"{entry} resolves to the private address {address}, which stays blocked")
            else:
                add(address, ports)
    return allowed, warnings


def resolve_git(
    hosts: Iterable[str], block: Iterable[str] = (), resolver: Any = socket.getaddrinfo,
) -> Tuple[Dict[str, List[int]], Dict[str, List[str]], List[str]]:
    """The addresses the git proxy may connect to: ({address: ports}, {host: [addresses]}, warnings).

    Private addresses and the operator's block list are left out, with a warning."""
    blocked = [ipaddress.ip_network(b, strict=False) for b in block]
    allowed: Dict[str, List[int]] = {}
    by_host: Dict[str, List[str]] = {}
    warnings: List[str] = []
    for item in hosts:
        host, ports = split_port(item)
        by_host.setdefault(host, [])
        try:
            addresses = [str(ipaddress.ip_address(host))]
        except ValueError:
            try:
                addresses = sorted({info[4][0] for info in resolver(host, None, socket.AF_INET, socket.SOCK_STREAM)})
            except OSError as error:
                warnings.append(f"The git host {host} did not resolve ({error}); git cannot reach it in this turn")
                continue
        for address in addresses:
            if is_blocked(address) or any(ipaddress.ip_address(address) in b for b in blocked):
                warnings.append(f"The git host {host} resolves to the blocked address {address}, which stays blocked")
                continue
            allowed[address] = sorted(set(allowed.get(address, [])) | set(ports))
            if address not in by_host[host]:
                by_host[host].append(address)
    return allowed, by_host, warnings


def _by_ports(allowed: Dict[str, List[int]]) -> List[str]:
    """One nft accept rule for each set of ports."""
    groups: Dict[Tuple[int, ...], List[str]] = {}
    for address, ports in allowed.items():
        groups.setdefault(tuple(ports), []).append(address)
    return [f"ip daddr {{ {_networks(addresses)} }} tcp dport {{ {', '.join(str(p) for p in ports)} }} accept"
            for ports, addresses in sorted(groups.items())]


def _networks(entries: Iterable[str]) -> str:
    """Entries as the inside of one nft set, overlaps merged: nft refuses overlapping intervals."""
    networks = ipaddress.collapse_addresses(ipaddress.ip_network(e, strict=False) for e in entries)
    return ", ".join(str(n) for n in networks)


def ruleset(mode: str, dns: List[str], allowed: Dict[str, List[int]], block: Iterable[str] = (),
            git: Optional[Tuple[int, Dict[str, List[int]]]] = None) -> str:
    """The nftables script for one sandbox. `allowed` maps an address or CIDR to its TCP ports.

    `git` is (the git proxy's uid, {address: ports} it may reach)."""
    blocked = _networks([*BLOCKED_V4, *block])
    lines = [f"table inet {TABLE} {{"]
    if git is not None:
        # Declared before the output chain, which jumps to it.
        lines += ["  chain git {", "    meta nfproto ipv6 drop", f"    ip daddr {{ {blocked} }} drop"]
        lines += [f"    {rule}" for rule in _by_ports(git[1])]
        lines += ["    meta l4proto tcp reject with tcp reset", "    drop", "  }"]
    lines += [
        "  chain output {",
        "    type filter hook output priority filter; policy drop;",
        "    oifname \"lo\" accept",
    ]
    if git is not None:
        lines.append(f"    meta skuid {int(git[0])} jump git")
    if dns:
        servers = ", ".join(dns)
        lines += [f"    ip daddr {{ {servers} }} udp dport 53 accept", f"    ip daddr {{ {servers} }} tcp dport 53 accept"]
    lines += [
        "    meta nfproto ipv6 drop",
        # A TCP reset makes a blocked connection fail at once instead of timing out.
        f"    ip daddr {{ {blocked} }} meta l4proto tcp reject with tcp reset",
        f"    ip daddr {{ {blocked} }} drop",
    ]
    if mode == "isolated":
        lines.append("    accept")
    else:
        lines += [f"    {rule}" for rule in _by_ports(allowed)]
        lines.append("    meta l4proto tcp reject with tcp reset")
    lines += [
        "  }",
        "  chain input {",
        "    type filter hook input priority filter; policy drop;",
        "    iifname \"lo\" accept",
        "    ct state established,related accept",
        "  }",
        "}",
    ]
    return "\n".join(lines) + "\n"


def dns_check(names: List[str], resolver: Any = socket.getaddrinfo) -> Optional[str]:
    """None when the first host name still resolves behind the rules, else the error."""
    for name in names:
        try:
            resolver(name, None, socket.AF_INET, socket.SOCK_STREAM)
            return None
        except OSError as error:
            return f"{type(error).__name__}: {error}"
    return None


def apply(policy: Dict[str, Any], resolv_path: str = "/etc/resolv.conf", resolver: Any = socket.getaddrinfo) -> Dict[str, Any]:
    """Install the rules in this namespace and read them back. Run as root with NET_ADMIN.

    The report says what was resolved, when and through which name servers, so that a turn whose
    allowed host is blocked can be explained from it.
    """
    policy = check_policy(policy)
    with open(resolv_path) as handle:
        resolv = handle.read()
    dns, upstream = nameservers(resolv), upstream_servers(resolv)
    resolved: Dict[str, List[str]] = {}
    resolved_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    if policy["mode"] == "restricted":
        allowed, warnings = resolve_allow(policy["allow"], resolver, resolved)
    else:
        allowed, warnings = {}, []
    block = policy.get("block") or []
    git = None
    git_hosts: Dict[str, List[str]] = {}
    if policy.get("git"):
        git_allowed, git_hosts, git_warnings = resolve_git(policy["git"]["hosts"], block, resolver)
        warnings += git_warnings
        git = (policy["git"]["uid"], git_allowed)
    script = ruleset(policy["mode"], dns + [s for s in upstream if s not in dns], allowed, block, git)
    # Replace only our own table; a missing table is fine.
    subprocess.run(["nft", "delete", "table", "inet", TABLE], capture_output=True)
    result = subprocess.run(["nft", "-f", "-"], input=script, capture_output=True, text=True)
    if result.returncode != 0:
        raise EgressError(f"nft failed: {result.stderr.strip()[:800]}")
    listed = subprocess.run(["nft", "list", "table", "inet", TABLE], capture_output=True, text=True)
    if listed.returncode != 0 or "policy drop" not in listed.stdout:
        raise EgressError("The firewall table is missing after it was installed")
    report: Dict[str, Any] = {
        "mode": policy["mode"], "dns": dns, "dns_upstream": upstream, "resolved": resolved,
        "resolved_at": resolved_at, "allowed": list(allowed), "ports": allowed, "block": block,
        "warnings": warnings,
    }
    if git is not None:
        report["git"] = git_hosts
    if resolved:
        # The same lookup again, now behind the rules: does the sandbox's DNS still work?
        problem = dns_check([name for name, addresses in resolved.items() if addresses], resolver)
        report["dns_after_rules"] = problem or "ok"
        if problem:
            warnings.append(
                f"Host names do not resolve behind the sandbox firewall ({problem}); name servers {dns}, "
                f"upstream {upstream or 'none listed'}. Allowed hosts cannot be reached by name in this turn."
            )
    return report


# ------------------------------------------------------------- verification


def default_gateway(route_table: str) -> Optional[str]:
    """The IPv4 default gateway from `/proc/net/route`."""
    for line in route_table.splitlines()[1:]:
        fields = line.split()
        if len(fields) >= 3 and fields[1] == "00000000":
            return socket.inet_ntoa(bytes.fromhex(fields[2])[::-1])
    return None


def dropped_locally(address: str, port: int = PROBE_PORT) -> bool:
    """Whether this namespace's firewall drops packets to the address.

    A UDP datagram that netfilter drops on the way out makes `sendto()` fail at once with
    EPERM; nothing else gives that error, so it proves a local rule and not a remote one.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.sendto(b"bobos-egress-check", (address, port))
        except OSError as error:
            return error.errno == errno.EPERM
    return False


def verify(check: Dict[str, Any]) -> List[str]:
    """Problems found from inside the turn container; empty when the firewall is in place.

    `check` is the turn request's `egress` field: `{"mode", "probes": [address, ...]}`.
    """
    problems = []
    probes = list(check.get("probes") or PROBES)
    try:
        with open("/proc/net/route") as handle:
            gateway = default_gateway(handle.read())
    except OSError:
        gateway = None
    if gateway:
        probes.append(gateway)
    if check.get("mode") == "restricted":
        probes.append(RESTRICTED_PROBE)
    for address in probes:
        if not dropped_locally(address):
            problems.append(f"{address} is not blocked by the sandbox firewall")
    return problems


def main(argv: List[str]) -> int:
    try:
        report = apply(json.loads(argv[1]) if len(argv) > 1 else {"mode": "isolated"})
    except (EgressError, ValueError, OSError) as error:
        print(json.dumps({"ok": False, "error": str(error)}))
        return 1
    print(json.dumps({"ok": True, **report}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
