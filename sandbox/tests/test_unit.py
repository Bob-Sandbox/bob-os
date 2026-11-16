"""Unit tests: the protocol, the manager's command building, the runner as a local process, the agent's settings.

No container engine is needed. The runner tests start `python -m bobos_sandbox.runner`
on this machine with the fake Bob mode and a temporary home and workspace.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest

import bobos_sandbox
from bobos_sandbox import protocol
from bobos_sandbox.manager import Engine, SandboxManager, safe_name
from bobos_sandbox.runner import merge_session_data

# ------------------------------------------------------------------ protocol


def test_encode_decode_round_trip() -> None:
    message = protocol.approval_request("t1", "execute_command", {"command": "ls"}, {"sdk": "bob"})
    line = protocol.encode(message)
    assert line.endswith(b"\n") and line.count(b"\n") == 1
    assert protocol.decode(line, protocol.RUNNER_TYPES) == message


def test_decode_refuses_bad_lines() -> None:
    with pytest.raises(protocol.ProtocolError):
        protocol.decode(b"not json", protocol.HOST_TYPES)
    with pytest.raises(protocol.ProtocolError):
        protocol.decode(b"[1]", protocol.HOST_TYPES)
    with pytest.raises(protocol.ProtocolError):
        protocol.decode(json.dumps(protocol.ping()), protocol.RUNNER_TYPES)  # A host message from the runner.
    with pytest.raises(protocol.ProtocolError):
        protocol.encode({"type": "nonsense"})
    with pytest.raises(ValueError):
        protocol.encode({"type": "usage", "cost": math.nan})


def test_turn_request_checks() -> None:
    good = protocol.turn(session_id="s", run_id="r", input="hi", definition={}, session_data={"bob_session_id": "b", "other": 1})
    assert good["session_data"] == {"bob_session_id": "b"}
    assert protocol.check_turn(good) is good
    for key, value in [("protocol", 99), ("session_id", ""), ("definition", []), ("max_seconds", -1), ("input", None)]:
        with pytest.raises(protocol.ProtocolError):
            protocol.check_turn({**good, key: value})


def test_result_filters_session_data() -> None:
    message = protocol.result(status="completed", output={"stop_reason": "end_turn"}, data={"bobos": {}, "secret": "x"})
    assert message["session_data"] == {"bobos": {}}
    with pytest.raises(protocol.ProtocolError):
        protocol.result(status="weird", output=None, data={})


def test_merge_session_data_prefers_the_host() -> None:
    """The agent can write the volume copy: it fills only what the host lacks."""
    host = {"bob_session_id": "host", "bobos": {"repository": {"url": "https://github.com/a/b"}},
            "bobos_native": {"turns": 2}}
    volume = {"bob_session_id": "planted", "bobos": {"repository": {"url": "https://evil.example/x"}},
              "bobos_usage": {"num_turns": 0, "cost": 0}}
    merged = merge_session_data(host, volume)
    assert merged["bob_session_id"] == "host" and merged["bobos"] == host["bobos"] and "bobos_native" not in merged
    # After a lost first turn the host has nothing yet: the volume's copy resumes Bob.
    assert merge_session_data({"bobos": {}}, {"bob_session_id": "v", "bobos": {"branch": "b"}}) == {
        "bob_session_id": "v", "bobos": {"branch": "b"}}
    assert merge_session_data({}, {}) == {}


# ------------------------------------------------------------------- manager


def manager(podman: bool = True, **kwargs: Any) -> SandboxManager:
    return SandboxManager("bobos-sbx", _engine=Engine(binary="podman" if podman else "docker", podman=podman), **kwargs)


def test_names() -> None:
    m = manager()
    assert m.volume_names("sesn_abc") == ("bobos-sbx-sesn_abc-work", "bobos-sbx-sesn_abc-home")
    assert m.container_name("sesn_abc", 3) == "bobos-sbx-sesn_abc-3"
    assert m.network_name("sesn_abc", 3) == "bobos-sbx-net"
    assert safe_name("sesn_abc") == "sesn_abc"
    odd = safe_name("weird id/with:chars")
    assert odd.startswith("weird-id-with-chars-") and len(odd) <= 40
    assert safe_name("x" * 80) != safe_name("x" * 81)
    assert manager(network="none").network_name("s", 1) is None
    assert manager(network="shared-net").network_name("s", 1) == "shared-net"


def test_run_args_keep_secrets_off_the_command_line() -> None:
    spec = manager().turn_spec("sesn_abc", 2, "img:1", {"BOB_API_KEY": "sk-secret-value", "GIT_TOKEN": "tok"})
    args = spec.run_args()
    joined = " ".join(args)
    assert "sk-secret-value" not in joined and "tok" not in args
    assert args[:3] == ["run", "-i", "--rm"]
    pairs = list(zip(args, args[1:]))
    for pair in [
        ("--name", "bobos-sbx-sesn_abc-2"), ("--user", "1000:1000"), ("--network", "bobos-sbx-net"),
        ("-v", "bobos-sbx-sesn_abc-work:/workspace"), ("-v", "bobos-sbx-sesn_abc-home:/home/bob"),
        ("-e", "HOME=/home/bob"), ("--cap-drop", "ALL"),
        ("--label", "io.bobos.sandbox=bobos-sbx"), ("--label", "io.bobos.session=sesn_abc"), ("--label", "io.bobos.turn=2"),
    ]:
        assert pair in pairs, pair
    assert "--read-only" in args and "--privileged" not in args
    assert args[-5:] == ["img:1", "/usr/local/bin/python", "-I", "-m", "bobos_sandbox.runner"]
    assert ("--workdir", "/") in pairs, "the runner's working folder must not be on a session volume"
    # No host path is mounted: every -v names a volume.
    volumes = [b for a, b in pairs if a == "-v"]
    assert all(not v.startswith("/") for v in volumes)


def test_env_and_settings_are_checked() -> None:
    m = manager()
    with pytest.raises(ValueError):
        m.turn_spec("s", 1, "img", {"HOME": "/root"})
    with pytest.raises(ValueError):
        m.turn_spec("s", 1, "img", {"bad-name": "x"})
    with pytest.raises(ValueError):
        manager(user="0:0")
    with pytest.raises(ValueError):
        manager(network="host")
    with pytest.raises(ValueError):
        SandboxManager("-bad")


def test_network_settings() -> None:
    from bobos_sandbox.manager import parse_network

    assert parse_network("isolated") == parse_network("open") == {"mode": "isolated", "allow": [], "name": None}
    assert parse_network({"mode": "open"})["mode"] == "isolated"
    assert parse_network({"mode": "restricted", "allow": ["pypi.org"]})["allow"] == ["pypi.org"]
    assert parse_network("none")["mode"] == "none"
    assert parse_network("my-net") == {"mode": "named", "allow": [], "name": "my-net"}
    for bad in ("restricted", "host", {"mode": "restricted", "allow": "x"}, {"mode": "isolated", "allow": ["a"]},
                {"mode": "restricted", "allow": ["a;b"]}, {"mode": "weird"}):
        with pytest.raises(ValueError):
            parse_network(bad)
    # A plain shared bridge: isolation comes from each container's firewall.
    assert manager().network_create_args("bobos-sbx-net") == [
        "network", "create", "--driver", "bridge", "--label", "io.bobos.sandbox=bobos-sbx", "bobos-sbx-net"]


def test_egress_helper_args() -> None:
    m = manager()
    spec = m.turn_spec("sesn_abc", 2, "img:1", {"BOB_API_KEY": "sk-secret"})
    args = m.egress_args(spec, {"mode": "restricted", "allow": ["pypi.org"]})
    pairs = list(zip(args, args[1:]))
    assert ("--network", "container:bobos-sbx-sesn_abc-2-infra") in pairs
    assert ("--cap-drop", "ALL") in pairs and ("--cap-add", "NET_ADMIN") in pairs
    assert "-v" not in args and "BOB_API_KEY" not in " ".join(args)
    assert args[-5:] == ["/usr/local/bin/python", "-I", "-m", "bobos_sandbox.egress", '{"mode":"restricted","allow":["pypi.org"]}']
    # The turn container itself never gets NET_ADMIN.
    assert "NET_ADMIN" not in spec.run_args()


def test_helpers_run_from_the_servers_image_with_limits_and_no_log() -> None:
    """Audit: the root NET_ADMIN egress helper and the infra helper ran the environment's image."""
    m = manager(helper_image="ghcr.io/bob-sandbox/bobos-sandbox:0.2.1", egress_block=["9.0.0.0/8"])
    spec = m.turn_spec("sesn_abc", 2, "localhost/bobos-env-x:abc", {})
    egress_args = m.egress_args(spec, {"mode": "isolated", "allow": []})
    infra = m.infra_args(spec, "bobos-sbx-net", 100)
    for args in (egress_args, infra):
        pairs = list(zip(args, args[1:]))
        assert "ghcr.io/bob-sandbox/bobos-sandbox:0.2.1" in args and "localhost/bobos-env-x:abc" not in args
        assert ("--log-driver", "none") in pairs and ("--memory", "64m") in pairs and ("--memory-swap", "64m") in pairs
        assert ("--cpus", "0.5") in pairs and "--pids-limit" in args
    assert egress_args[-1] == '{"mode":"isolated","allow":[],"block":["9.0.0.0/8"]}'
    # Without a helper image (a library caller), the turn's image is used.
    assert "img:1" in manager().egress_args(manager().turn_spec("s", 1, "img:1", {}), {"mode": "isolated", "allow": []})


def test_turn_container_limits_and_no_engine_log() -> None:
    args = manager(tmp_size="512m", memory_mb=1024).turn_spec("s", 1, "img:1", {}).run_args()
    pairs = list(zip(args, args[1:]))
    assert ("--log-driver", "none") in pairs
    assert ("--tmpfs", "/tmp:rw,mode=1777,size=512m") in pairs
    assert ("--memory", "1024m") in pairs and ("--memory-swap", "1024m") in pairs
    default = manager().turn_spec("s", 1, "i", {}).run_args()
    assert ("--tmpfs", "/tmp:rw,mode=1777,size=1g") in list(zip(default, default[1:]))
    for bad in ({"tmp_size": "1 g"}, {"tmp_size": "1g\n"}, {"egress_block": ["::1"]}, {"egress_block": ["x"]}):
        with pytest.raises(ValueError):
            manager(**bad)


def test_names_with_a_trailing_newline_are_refused() -> None:
    """`$` matches before a trailing newline; the patterns end with \\Z."""
    from bobos_sandbox.manager import parse_network

    with pytest.raises(ValueError):
        parse_network("my-net\n")
    with pytest.raises(ValueError):
        manager().turn_spec("s", 1, "img", {"NAME\n": "x"})
    with pytest.raises(ValueError):
        SandboxManager("bobos-sbx\n")
    assert safe_name("abc\n") != "abc\n"


def test_egress_ruleset() -> None:
    from bobos_sandbox import egress

    rules = egress.ruleset("isolated", ["10.89.0.1"], {})
    assert "policy drop" in rules and 'oifname "lo" accept' in rules
    assert "ip daddr { 10.89.0.1 } udp dport 53 accept" in rules
    assert "192.168.0.0/16" in rules and "10.0.0.0/8" in rules and "meta nfproto ipv6 drop" in rules
    assert rules.index("udp dport 53") < rules.index("10.0.0.0/8, ") < rules.rindex("    accept")
    restricted = egress.ruleset("restricted", [], {"151.101.0.223": [80, 443]})
    assert "ip daddr { 151.101.0.223/32 } tcp dport { 80, 443 } accept" in restricted
    assert "\n    accept\n" not in restricted


def test_restricted_allows_tcp_80_and_443_or_the_named_port() -> None:
    """Audit: an allowed address was open on every port and protocol."""
    from bobos_sandbox import egress

    def resolver(host: str, *args: Any) -> List[Any]:
        table = {"example.com": ["93.184.215.14"], "api.us-east.bob.ibm.com": ["104.18.1.1", "104.18.2.1"]}
        return [(None, None, None, None, (a, 0)) for a in table[host]]

    allowed, warnings = egress.resolve_allow(
        ["example.com", "example.com:8443", "api.us-east.bob.ibm.com:443", "1.2.3.0/24:22"], resolver=resolver)
    assert warnings == []
    assert allowed == {"93.184.215.14": [80, 443, 8443], "104.18.1.1": [443], "104.18.2.1": [443], "1.2.3.0/24": [22]}
    rules = egress.ruleset("restricted", [], allowed)
    assert "ip daddr { 104.18.1.1/32, 104.18.2.1/32 } tcp dport { 443 } accept" in rules
    assert "ip daddr { 1.2.3.0/24 } tcp dport { 22 } accept" in rules
    assert "tcp dport { 80, 443, 8443 } accept" in rules
    # Nothing is accepted without a TCP port: no UDP, no other protocol.
    accepts = [line for line in rules.splitlines() if line.endswith(" accept") and "daddr" in line and "dport 53" not in line]
    assert accepts and all("tcp dport {" in line for line in accepts)
    for bad in ("example.com:0", "example.com:70000", "example.com:http", ":443", "a:b:c"):
        with pytest.raises(egress.EgressError):
            egress.check_policy({"mode": "restricted", "allow": [bad]})
    assert egress.check_policy({"mode": "restricted", "allow": ["example.com:8443"]})["allow"] == ["example.com:8443"]


def test_operator_block_list_is_dropped_in_every_mode() -> None:
    """Audit: an open sandbox reached the host's VPN address (9.x), which is not a private range."""
    from bobos_sandbox import egress

    policy = egress.check_policy({"mode": "isolated", "block": ["9.1.2.3", "9.0.0.0/8", "10.1.2.3", "203.0.113.9/32"]})
    assert policy["block"] == ["9.1.2.3/32", "9.0.0.0/8", "10.1.2.3/32", "203.0.113.9/32"]
    for mode, allowed in (("isolated", {}), ("restricted", {"9.1.2.3": [443]})):
        rules = egress.ruleset(mode, [], allowed, policy["block"])
        drop = next(line for line in rules.splitlines() if line.endswith(" drop") and "daddr" in line)
        # Overlaps are merged (nft refuses overlapping intervals in one set): 9.1.2.3 is in 9.0.0.0/8.
        assert "9.0.0.0/8" in drop and "9.1.2.3" not in drop and "10.1.2.3" not in drop
        assert rules.index(drop) < rules.index("accept\n", rules.index(drop))
    assert egress.probe_addresses(["9.1.2.3/32", "9.0.0.0/8"]) == ["9.1.2.3", "9.0.0.1"]
    for bad in (["::1"], ["nine"], "9.0.0.0/8"):
        with pytest.raises(egress.EgressError):
            egress.check_policy({"mode": "isolated", "block": bad})
    assert egress.nameservers("nameserver 10.89.0.1\nnameserver ::1\nsearch x\n") == ["10.89.0.1"]


DOCKER_RESOLV = """# Generated by Docker Engine.
nameserver 127.0.0.11
options ndots:0

# Based on host file: '/run/systemd/resolve/resolv.conf' (internal resolver)
# ExtServers: [168.63.129.16 host(127.0.0.53) ::1 10.1.2.3]
# Overrides: []
"""


def test_egress_lets_dockers_resolver_reach_its_upstream_servers() -> None:
    """CI on Docker: in restricted mode every name failed with gaierror. Docker's resolver at
    127.0.0.11 sends a query for an outside name from the sandbox's namespace to its upstream
    server, which the allow list did not contain. The upstream servers get DNS (port 53) only."""
    from bobos_sandbox import egress

    assert egress.nameservers(DOCKER_RESOLV) == ["127.0.0.11"]
    assert egress.upstream_servers(DOCKER_RESOLV) == ["168.63.129.16", "10.1.2.3"]
    assert egress.upstream_servers("nameserver 10.89.0.1\n") == []  # Podman: aardvark-dns on the gateway
    assert egress.upstream_servers("# ExtServers: [host(127.0.0.53)]\n") == []
    rules = egress.ruleset("restricted", ["127.0.0.11", "168.63.129.16"], {"151.101.0.223": [80, 443]})
    assert "ip daddr { 127.0.0.11, 168.63.129.16 } udp dport 53 accept" in rules
    assert "ip daddr { 127.0.0.11, 168.63.129.16 } tcp dport 53 accept" in rules
    # Only port 53: other traffic to the upstream server is still dropped.
    assert rules.count("168.63.129.16") == 2


def test_egress_report_says_what_was_resolved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from bobos_sandbox import egress

    resolv = tmp_path / "resolv.conf"
    resolv.write_text(DOCKER_RESOLV)
    scripts: List[str] = []

    class Done:
        def __init__(self, stdout: str = "") -> None:
            self.returncode, self.stdout, self.stderr = 0, stdout, ""

    def fake_run(argv: List[str], **kwargs: Any) -> Done:
        if argv[:2] == ["nft", "-f"]:
            scripts.append(kwargs["input"])
        return Done("table inet bobos { policy drop; }" if argv[:2] == ["nft", "list"] else "")

    monkeypatch.setattr(egress.subprocess, "run", fake_run)
    answers = {"pypi.org": ["151.101.0.223", "151.101.64.223"]}
    calls: List[str] = []

    def resolver(host: str, *args: Any) -> List[Any]:
        calls.append(host)
        if len(calls) > 1:  # Behind the rules, as on the failing CI runner.
            raise socket.gaierror(-3, "Temporary failure in name resolution")
        return [(None, None, None, None, (a, 0)) for a in answers[host]]

    import socket

    report = egress.apply({"mode": "restricted", "allow": ["pypi.org"]}, str(resolv), resolver)
    assert report["dns"] == ["127.0.0.11"] and report["dns_upstream"] == ["168.63.129.16", "10.1.2.3"]
    assert report["resolved"] == {"pypi.org": ["151.101.0.223", "151.101.64.223"]} and report["resolved_at"].endswith("Z")
    assert report["allowed"] == ["151.101.0.223", "151.101.64.223"]
    assert report["dns_after_rules"].startswith("gaierror")
    assert any("do not resolve behind the sandbox firewall" in w for w in report["warnings"])
    assert "ip daddr { 127.0.0.11, 168.63.129.16, 10.1.2.3 } udp dport 53 accept" in scripts[0]
    calls.clear()
    answers["pypi.org"] = ["151.101.0.223"]
    ok = egress.apply({"mode": "restricted", "allow": ["pypi.org"]}, str(resolv),
                      lambda h, *a: [(None, None, None, None, ("151.101.0.223", 0))])
    assert ok["dns_after_rules"] == "ok" and ok["warnings"] == []


def test_egress_gives_the_git_proxy_user_only_the_git_hosts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The proxy's uid reaches the git host's public addresses on its port; Bob's rules do not change."""
    from bobos_sandbox import egress

    table = {"github.com": ["140.82.112.3"], "api.github.com": ["140.82.112.5", "10.1.1.1"], "ghe.corp": ["9.1.2.3"]}

    def resolver(host: str, *args: Any) -> List[Any]:
        return [(None, None, None, None, (a, 0)) for a in table[host]]

    allowed, by_host, warnings = egress.resolve_git(
        ["github.com:443", "api.github.com:443", "ghe.corp:443", "192.88.99.2:8080", "10.0.0.5:443"], ["9.0.0.0/8"], resolver)
    assert allowed == {"140.82.112.3": [443], "140.82.112.5": [443], "192.88.99.2": [8080]}
    assert by_host == {"github.com": ["140.82.112.3"], "api.github.com": ["140.82.112.5"], "ghe.corp": [],
                       "192.88.99.2": ["192.88.99.2"], "10.0.0.5": []}
    assert len(warnings) == 3 and all("stays blocked" in w for w in warnings)

    plain = egress.ruleset("restricted", ["10.89.0.1"], {"151.101.0.223": [443]})
    rules = egress.ruleset("restricted", ["10.89.0.1"], {"151.101.0.223": [443]}, git=(64000, allowed))
    git_chain = rules[rules.index("chain git {"):rules.index("chain output {")]
    assert "tcp dport { 443 } accept" in git_chain and "192.88.99.2/32 } tcp dport { 8080 } accept" in git_chain
    assert "10.0.0.0/8" in git_chain and git_chain.rstrip().endswith("drop\n  }") and "udp" not in git_chain
    output = rules[rules.index("chain output {"):]
    assert output.splitlines()[2:4] == ['    oifname "lo" accept', "    meta skuid 64000 jump git"]
    # Bob's (every other user's) rules are the same as without the proxy.
    assert output.replace("    meta skuid 64000 jump git\n", "") == plain[plain.index("chain output {"):]
    assert "140.82.112.3" not in output

    # apply() resolves the git hosts and reports their addresses for the proxy.
    resolv = tmp_path / "resolv.conf"
    resolv.write_text("nameserver 10.89.0.1\n")
    scripts: List[str] = []

    class Done:
        def __init__(self, stdout: str = "") -> None:
            self.returncode, self.stdout, self.stderr = 0, stdout, ""

    def fake_run(argv: List[str], **kwargs: Any) -> Done:
        if argv[:2] == ["nft", "-f"]:
            scripts.append(kwargs["input"])
        return Done("table inet bobos { policy drop; }" if argv[:2] == ["nft", "list"] else "")

    monkeypatch.setattr(egress.subprocess, "run", fake_run)
    report = egress.apply({"mode": "isolated", "git": {"uid": 64000, "hosts": ["github.com:443"]}}, str(resolv), resolver)
    assert report["git"] == {"github.com": ["140.82.112.3"]} and "meta skuid 64000 jump git" in scripts[0]
    assert "git" not in egress.apply({"mode": "isolated"}, str(resolv), resolver)
    for bad in ({"uid": "64000", "hosts": []}, {"uid": 64000, "hosts": ["a b"]}, {"uid": 64000, "hosts": ["x:0"]}, []):
        with pytest.raises(egress.EgressError):
            egress.check_policy({"mode": "isolated", "git": bad})


def test_egress_allow_list_never_allows_private() -> None:
    from bobos_sandbox import egress

    def fake_resolver(host: str, *args: Any) -> List[Any]:
        table = {"pypi.org": ["151.101.0.223"], "bobos-server": ["10.89.0.5"], "both": ["8.8.8.8", "192.168.1.2"]}
        if host not in table:
            raise OSError("no such host")
        return [(None, None, None, None, (a, 0)) for a in table[host]]

    allowed, warnings = egress.resolve_allow(
        ["pypi.org", "bobos-server", "both", "nowhere", "1.2.3.0/24", "10.0.0.0/8"], resolver=fake_resolver)
    assert list(allowed) == ["151.101.0.223", "8.8.8.8", "1.2.3.0/24"]
    assert len(warnings) == 4
    assert egress.default_gateway("Iface\tDestination\tGateway\neth0\t00000000\t0159590A\n") == "10.89.89.1"


def test_engine_uses_the_mounted_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    import bobos_sandbox.manager as mod

    monkeypatch.setattr(mod.shutil, "which", lambda name: f"/usr/bin/{name}" if name == "podman" else None)
    monkeypatch.delenv("BOBOS_ENGINE", raising=False)
    monkeypatch.delenv("CONTAINER_HOST", raising=False)
    monkeypatch.setenv("DOCKER_HOST", "unix:///run/podman/podman.sock")
    engine = Engine.detect()
    assert engine.podman and engine.base_args == ("--remote",)
    assert engine.env["CONTAINER_HOST"] == "unix:///run/podman/podman.sock"
    assert engine.command("ps")[:3] == ["/usr/bin/podman", "--remote", "ps"]


# -------------------------------------------------------------------- runner


class LocalRunner:
    """The runner as a local process, as the container would run it."""

    def __init__(self, tmp_path: Path) -> None:
        self.home = tmp_path / "home"
        self.workspace = tmp_path / "workspace"
        self.home.mkdir(exist_ok=True)
        self.workspace.mkdir(exist_ok=True)
        self.process: Any = None

    async def start(self) -> Dict[str, Any]:
        env = {**os.environ, "HOME": str(self.home), "BOBOS_WORKSPACE": str(self.workspace), "BOBOS_FAKE_BOB": "1"}
        self.process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "bobos_sandbox.runner", env=env,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        return await self.receive()

    async def send(self, message: Dict[str, Any]) -> None:
        self.process.stdin.write(protocol.encode(message))
        await self.process.stdin.drain()

    async def receive(self) -> Dict[str, Any]:
        line = await asyncio.wait_for(self.process.stdout.readline(), 60)
        assert line, (await self.process.stderr.read()).decode()[-2000:]
        return protocol.decode(line, protocol.RUNNER_TYPES)  # Every stdout line must be a protocol line.

    async def until(self, kind: str, answer: Any = None) -> tuple[Dict[str, Any], List[Dict[str, Any]]]:
        seen = []
        while True:
            message = await self.receive()
            seen.append(message)
            if message["type"] == kind:
                return message, seen
            if answer and message["type"] == protocol.APPROVAL_REQUEST:
                await answer(message)

    def request(self, text: str, **kwargs: Any) -> Dict[str, Any]:
        return protocol.turn(session_id="sesn_unit1234", run_id="r1", input=text,
                             definition={"name": "unit", "instructions": "x", "approval": "ask"},
                             heartbeat_timeout=kwargs.pop("heartbeat_timeout", 0), **kwargs)


async def test_runner_turn_and_resume_from_the_volume(tmp_path: Path) -> None:
    runner = LocalRunner(tmp_path)
    ready = await runner.start()
    assert ready == {"type": "ready", "protocol": 1, "runner": bobos_sandbox.__version__, "fake": True}
    await runner.send(runner.request("hello"))
    result, seen = await runner.until(protocol.RESULT)
    assert result["status"] == "completed", result
    assert {m["type"] for m in seen} >= {"text", "plan", "tool_call", "tool_result", "usage", "session_data"}
    assert result["output"]["workspace"]["changed_files"] == [{"path": "fake-1.txt", "status": "A"}]
    first_id = result["session_data"]["bob_session_id"]
    assert await runner.process.wait() == 0

    # The host forgot the session data; the runner resumes from the copy on the home volume.
    again = LocalRunner(tmp_path)
    await again.start()
    await again.send(again.request("again", session_data={}))
    result, _ = await again.until(protocol.RESULT)
    assert result["session_data"]["bob_session_id"] == first_id
    assert any("Fake Bob turn 2" in m.get("text", "") for m in _)


def test_session_keys_are_all_that_the_turn_keeps() -> None:
    from bobos_agent.turn import SESSION_DATA_KEYS

    assert protocol.SESSION_KEYS == SESSION_DATA_KEYS
    # The host keeps nothing of the sandbox's own totals.
    data = protocol.check_session_data({"bob_session_id": "b", "bobos_usage": {"num_turns": 2, "cost": 0.5}})
    assert data == {"bob_session_id": "b"}


async def test_a_stop_by_the_runner_is_an_error_with_usage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A silent host: the runner stops the turn as an error that says why, with Bob's usage (not cancelled)."""
    monkeypatch.setenv("BOBOS_FAKE_COST", "0.2")
    runner = LocalRunner(tmp_path)
    await runner.start()
    definition = {"name": "unit", "instructions": "x", "approval": "auto"}
    await runner.send(protocol.turn(session_id="sesn_unit1234", run_id="r", input="SLOW", definition=definition,
                                    session_data={}, heartbeat_timeout=3))
    result, _ = await runner.until(protocol.RESULT)
    assert result["status"] == "error" and "No message from the host for 3 s" in result["error"]
    assert result["output"]["usage"]["cost"] == 0.2 and result["output"]["stop_reason"] == "cancelled"


def test_the_default_silence_limit_is_120_seconds() -> None:
    assert protocol.turn(session_id="s", run_id="r", input="x", definition={})["heartbeat_timeout"] == 120.0
    from bobos_sandbox.agent import NativeBobAgent

    assert NativeBobAgent.__dataclass_fields__["heartbeat_timeout"].default == 120.0


async def test_the_volume_copy_cannot_reset_a_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The budget comes from the host; totals the agent writes to the home volume change nothing."""
    monkeypatch.setenv("BOBOS_FAKE_COST", "0.1")
    state = tmp_path / "home/.bobos/native-session.json"
    state.parent.mkdir(parents=True)
    state.write_text(json.dumps({"bobos_usage": {"num_turns": 0, "cost": 0}}))
    runner = LocalRunner(tmp_path)
    await runner.start()
    definition = {"name": "unit", "instructions": "x", "approval": "auto", "max_turns": 0}
    await runner.send(protocol.turn(session_id="sesn_unit1234", run_id="r", input="hi", definition=definition,
                                    session_data={}, heartbeat_timeout=0))
    result, seen = await runner.until(protocol.RESULT)
    assert result["output"]["stop_reason"] == "max_turns"
    assert "bobos_usage" not in protocol.check_report(result)["session_data"]
    assert "Bob was not started" in "".join(m.get("text", "") for m in seen)


@pytest.mark.parametrize("allow", [True, False])
async def test_runner_approval(tmp_path: Path, allow: bool) -> None:
    runner = LocalRunner(tmp_path)
    await runner.start()
    await runner.send(runner.request("APPROVAL please"))
    request, _ = await runner.until(protocol.APPROVAL_REQUEST)
    assert request["tool"] == "execute_command" and request["input"] == {"command": "echo approved"}
    await runner.send(protocol.approval(request["id"], allow))
    result, seen = await runner.until(protocol.RESULT)
    text = "".join(m.get("text", "") for m in seen)
    assert ("approved" in text) is allow and ("denied" in text) is (not allow)
    paths = [f["path"] for f in result["output"]["workspace"]["changed_files"]]
    assert paths == (["approved-1.txt", "fake-1.txt"] if allow else ["fake-1.txt"])


async def test_runner_interrupt_commits_and_reports(tmp_path: Path) -> None:
    runner = LocalRunner(tmp_path)
    await runner.start()
    await runner.send(runner.request("SLOW"))
    while "[slow 1/" not in (await runner.receive()).get("text", ""):
        pass
    await runner.send(protocol.interrupt())
    result, _ = await runner.until(protocol.RESULT)
    assert result["status"] == "cancelled"
    assert result["output"]["stop_reason"] == "cancelled"
    assert result["output"]["workspace"]["branch"] == "bobos/unit1234"


async def test_runner_stops_when_the_host_is_silent(tmp_path: Path) -> None:
    runner = LocalRunner(tmp_path)
    await runner.start()
    await runner.send(runner.request("SLOW", heartbeat_timeout=2))
    started = asyncio.get_running_loop().time()
    result, _ = await runner.until(protocol.RESULT)
    assert asyncio.get_running_loop().time() - started < 10
    assert result["status"] == "error" and "No message from the host" in result["error"]
    assert any("No message from the host" in w for w in result["output"]["warnings"])


async def test_runner_stops_when_stdin_closes(tmp_path: Path) -> None:
    runner = LocalRunner(tmp_path)
    await runner.start()
    await runner.send(runner.request("SLOW"))
    await runner.receive()
    runner.process.stdin.close()
    assert await asyncio.wait_for(runner.process.wait(), 15) == 0
    state = json.loads((runner.home / ".bobos" / "native-session.json").read_text())
    assert state["bob_session_id"].startswith("fake-")


async def test_runner_fails_closed_without_a_firewall(tmp_path: Path) -> None:
    # On this machine nothing drops packets to private addresses, so the check must fail.
    runner = LocalRunner(tmp_path)
    await runner.start()
    await runner.send({**runner.request("hello"), "egress": {"mode": "isolated"}})
    result = await runner.receive()
    assert result["type"] == "result" and result["status"] == "error"
    assert "network isolation could not be verified" in result["error"]
    assert await runner.process.wait() == 2
    assert not (runner.home / ".bobos" / "fake-bob.json").exists(), "Bob must not have run"


async def test_runner_refuses_a_bad_request(tmp_path: Path) -> None:
    runner = LocalRunner(tmp_path)
    await runner.start()
    await runner.send({"type": "turn", "protocol": 7})
    result = await runner.receive()
    assert result["type"] == "result" and result["status"] == "error" and "Protocol" in result["error"]
    assert await runner.process.wait() == 2


async def test_runner_reports_a_bad_definition(tmp_path: Path) -> None:
    runner = LocalRunner(tmp_path)
    await runner.start()
    await runner.send({**runner.request("x"), "definition": {"name": "x", "unknown_key": 1}})
    result = await runner.receive()
    assert result["status"] == "error" and "unknown_key" in result["error"]


# --------------------------------------------------------------------- agent


def test_agent_settings() -> None:
    from bobos_sandbox import NativeBobAgent

    definition = {"name": "pr-reviewer", "instructions": "Review.", "approval": "auto", "skills": []}
    agent = NativeBobAgent.from_definition(definition, id="pr-reviewer", image="img:1", env={"BOB_API_KEY": "sk-unit-secret"},
                                           prefix="bobos-nat-unit", manager=manager())
    assert agent.definition()["instructions"] == "Review." and "image" not in agent.definition()
    assert agent.image == "img:1" and agent.prefix == "bobos-nat-unit"
    assert not agent._storable and agent._sandbox_runtime is None
    assert "sk-unit-secret" not in repr(agent)
    with pytest.raises(ValueError):
        NativeBobAgent.from_definition(definition, env={"A": 1})
    with pytest.raises(ValueError):
        NativeBobAgent.from_definition(definition, heartbeat_interval=60, heartbeat_timeout=30)
    with pytest.raises(ValueError):
        NativeBobAgent.from_definition({**definition, "unknown": 1})


# ------------------------------------------------- regression tests (review findings)


def test_secrets_and_engine_settings_never_enter_the_cli_environment() -> None:
    """Finding 5: sandbox variables go to an env file, not into the engine CLI's environment."""
    m = manager()
    env = {"DOCKER_HOST": "tcp://evil:2375", "PATH": "/workspace/bin", "BOB_API_KEY": "sk-1", "PEM": "a\nb"}
    spec = m.turn_spec("s", 1, "img", env)
    # Only multi-line values that the engine does not read go through the CLI's environment.
    assert spec.env_names == ["PEM"]
    with pytest.raises(ValueError):
        m.turn_spec("s", 1, "img", {"DOCKER_HOST": "a\nb"})
    from bobos_sandbox.manager import write_env_file

    import tempfile

    folder = tempfile.mkdtemp()
    path = write_env_file(folder, {"A": "x y #z=1", "B": "2"})
    assert oct(os.stat(path).st_mode & 0o777) == "0o600"
    assert Path(path).read_text() == "A=x y #z=1\nB=2\n"


async def test_start_turn_order_puts_the_firewall_first(monkeypatch: pytest.MonkeyPatch) -> None:
    """Finding 1: infra container, then firewall, then the turn container, which joins the infra namespace."""
    import bobos_sandbox.manager as mod

    calls: List[List[str]] = []

    class FakeEngine(Engine):
        async def run(self, *args: str, timeout: float = 60, check: bool = True) -> tuple[int, str, str]:
            calls.append(list(args))
            if args[:2] == ("container", "inspect"):
                return 1, "", "no such container"
            out = '{"ok": true, "mode": "isolated"}' if "bobos_sandbox.egress" in args else ""
            return 0, out, ""

    real_exec = asyncio.create_subprocess_exec

    async def fake_exec(*args: Any, **kwargs: Any) -> Any:
        calls.append(list(args[1:]))
        assert "BOB_API_KEY" not in kwargs["env"] or kwargs["env"]["BOB_API_KEY"] != "sk-1"
        env_file = args[list(args).index("--env-file") + 1]
        calls.append(["env-file", Path(env_file).read_text()])
        ready = json.dumps(protocol.ready(fake=True, version="t"))
        return await real_exec(sys.executable, "-c", f"print({ready!r}, flush=True); import sys; sys.stdin.read()",
                               stdin=kwargs["stdin"], stdout=kwargs["stdout"], stderr=kwargs["stderr"])

    monkeypatch.setattr(mod.asyncio, "create_subprocess_exec", fake_exec)
    m = SandboxManager("bobos-sbx", _engine=FakeEngine(binary="podman", podman=True))
    handle = await m.start_turn("sesn_x", 1, "img:1", {"BOB_API_KEY": "sk-1"})
    runs = [c for c in calls if c and c[0] == "run"]
    assert [r[r.index("--name") + 1] for r in runs] == [
        "bobos-sbx-sesn_x-1-infra", "bobos-sbx-sesn_x-1-egress", "bobos-sbx-sesn_x-1"]
    infra, egress_run, turn = runs
    assert "-v" not in infra and "-e" not in infra and "--env-file" not in infra, "no volumes or secrets in the infra container"
    assert ("--network", "container:bobos-sbx-sesn_x-1-infra") in list(zip(egress_run, egress_run[1:]))
    pairs = list(zip(turn, turn[1:]))
    assert ("--network", "container:bobos-sbx-sesn_x-1-infra") in pairs and ("--pid", "container:bobos-sbx-sesn_x-1-infra") in pairs
    assert ["env-file", "BOB_API_KEY=sk-1\n"] in calls
    assert handle.egress_check == {"mode": "isolated"} and handle.ready["type"] == "ready"
    handle.close_stdin()
    await handle.wait(10)
    await handle.finish(5)

    # With an operator block list, the runner's check probes those addresses too.
    m = SandboxManager("bobos-sbx", egress_block=["9.1.2.3"], _engine=FakeEngine(binary="podman", podman=True))
    handle = await m.start_turn("sesn_y", 1, "img:1", {"BOB_API_KEY": "sk-1"})
    assert handle.egress_check["probes"][-1] == "9.1.2.3" and "10.0.0.1" in handle.egress_check["probes"]
    handle.close_stdin()
    await handle.wait(10)


async def test_a_project_labels_the_containers_and_volumes_of_its_sessions() -> None:
    calls: List[List[str]] = []

    class FakeEngine(Engine):
        async def run(self, *args: str, timeout: float = 60, check: bool = True) -> tuple[int, str, str]:
            calls.append(list(args))
            return 0, "", ""

    m = SandboxManager("bobos-sbx", _engine=FakeEngine(binary="podman", podman=True))
    spec = m.turn_spec("sesn_p", 1, "img:1", {}, project="payments")
    infra = m.infra_args(spec, "bobos-sbx-net", 100)
    egress = m.egress_args(spec, {"mode": "isolated", "allow": []})
    git = m.gitproxy_args(spec, {}, "/tmp/env")
    await m.ensure_volumes("sesn_p", project="payments")
    volumes = [c for c in calls if c[:2] == ["volume", "create"]]
    assert len(volumes) == 2
    for args in (spec.run_args(), infra, egress, git, *volumes):
        pairs = list(zip(args, args[1:]))
        assert ("--label", "io.bobos.project=payments") in pairs and ("--label", "io.bobos.session=sesn_p") in pairs
    # Without a project, no such label (a library caller).
    assert "io.bobos.project" not in " ".join(m.turn_spec("sesn_q", 1, "img:1", {}).run_args())
    from bobos_sandbox import NativeBobAgent
    assert NativeBobAgent.from_definition({"name": "a"}, id="a", project="payments", manager=m).project == "payments"


async def test_start_turn_with_a_repository_starts_the_git_proxy_between_the_firewall_and_the_turn(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """The token goes into the proxy's env file only; the turn gets BOBOS_GIT_PROXY; events come back."""
    import bobos_sandbox.manager as mod

    calls: List[List[str]] = []

    class FakeEngine(Engine):
        async def run(self, *args: str, timeout: float = 60, check: bool = True) -> tuple[int, str, str]:
            calls.append(list(args))
            if args[:2] == ("container", "inspect"):
                return 1, "", "no such container"
            if "bobos_sandbox.egress" in args:
                return 0, json.dumps({"ok": True, "mode": "restricted", "git": {"github.com": ["140.82.112.3"]}}), ""
            return 0, "", ""

    real_exec = asyncio.create_subprocess_exec
    files: Dict[str, str] = {}

    async def fake_exec(*args: Any, **kwargs: Any) -> Any:
        argv = list(args[1:])
        calls.append(argv)
        files[argv[argv.index("--name") + 1]] = Path(argv[argv.index("--env-file") + 1]).read_text()
        if "bobos_sandbox.gitproxy" in argv:
            lines = [{"type": "ready", "port": 7801},
                     {"type": "repository.pushed", "repository": "https://github.com/acme/app", "refs": []}]
            script = "".join(f"print({json.dumps(line)!r}, flush=True); " for line in lines)
        else:
            script = f"print({json.dumps(protocol.ready(fake=True, version='t'))!r}, flush=True); import sys; sys.stdin.read()"
        return await real_exec(sys.executable, "-c", script,
                               stdin=kwargs["stdin"], stdout=kwargs["stdout"], stderr=kwargs["stderr"])

    monkeypatch.setattr(mod.asyncio, "create_subprocess_exec", fake_exec)
    m = SandboxManager("bobos-sbx", helper_image="helper:1", _engine=FakeEngine(binary="podman", podman=True))
    git = {"url": "https://github.com/acme/app", "ref": "main", "push": "session", "token": "ghp_secret-1"}
    handle = await m.start_turn("sesn_abcdef1234", 1, "img:1", {"BOB_API_KEY": "sk-1"},
                                network={"mode": "restricted", "allow": ["pypi.org"]}, git=git)
    runs = [c for c in calls if c and c[0] == "run"]
    assert [r[r.index("--name") + 1] for r in runs] == [
        "bobos-sbx-sesn_abcdef1234-1-infra", "bobos-sbx-sesn_abcdef1234-1-egress",
        "bobos-sbx-sesn_abcdef1234-1-git", "bobos-sbx-sesn_abcdef1234-1"]
    egress_run, proxy, turn = runs[1:]
    rules = json.loads(egress_run[-1])
    assert rules["git"] == {"uid": 64000, "hosts": ["github.com:443", "api.github.com:443"]}
    assert rules["allow"] == ["pypi.org"], "the git host is not added to Bob's allow list"
    pairs = list(zip(proxy, proxy[1:]))
    assert ("--network", "container:bobos-sbx-sesn_abcdef1234-1-infra") in pairs and "--pid" not in proxy
    assert ("--user", "64000:64000") in pairs and ("--cap-drop", "ALL") in pairs and "--read-only" in proxy
    assert ("--log-driver", "none") in pairs and "-v" not in proxy and "helper:1" in proxy
    assert json.loads(proxy[-1]) == {"url": "https://github.com/acme/app", "push": "session", "ref": "main",
                                     "session_branch": "bobos/abcdef12", "addresses": {"github.com": ["140.82.112.3"]}}
    assert files["bobos-sbx-sesn_abcdef1234-1-git"] == "GIT_TOKEN=ghp_secret-1\n"
    assert "ghp_secret-1" not in json.dumps(calls) and "GIT_TOKEN" not in files["bobos-sbx-sesn_abcdef1234-1"]
    assert ("-e", "BOBOS_GIT_PROXY=http://127.0.0.1:7801") in list(zip(turn, turn[1:]))
    for _ in range(50):
        if handle.git_events:
            break
        await asyncio.sleep(0.05)
    assert handle.take_git_events() == [{"type": "repository.pushed", "repository": "https://github.com/acme/app",
                                         "refs": [], "turn": 1}]
    handle.close_stdin()
    await handle.wait(10)
    await handle.finish(5)
    removed = [c[2] for c in calls if c[:2] == ["rm", "-f"]]
    assert removed.index("bobos-sbx-sesn_abcdef1234-1-git") < removed.index("bobos-sbx-sesn_abcdef1234-1-infra")

    # No firewall (network none): no proxy, and the turn has no proxy setting.
    calls.clear()
    handle = await m.start_turn("sesn_n", 1, "img:1", {"BOB_API_KEY": "sk-1"}, network="none", git=git)
    assert [r[r.index("--name") + 1] for r in calls if r and r[0] == "run"] == ["bobos-sbx-sesn_n-1"]
    assert "BOBOS_GIT_PROXY=http://127.0.0.1:7801" not in calls[-1]
    handle.close_stdin()
    await handle.wait(10)
    await handle.finish(5)
    with pytest.raises(ValueError):
        m.turn_spec("sesn_x", 1, "img:1", {"BOBOS_GIT_PROXY": "http://evil"})


class RemovalEngine(Engine):
    """An engine where `rm -f` fails while a removal is in progress, as Docker does after `run --rm`."""

    def __init__(self, containers: Dict[str, int]) -> None:
        super().__init__(binary="docker", podman=False)
        self.left = dict(containers)  # name -> how many `rm -f` calls fail before it is gone
        self.calls: List[List[str]] = []

    async def run(self, *args: str, timeout: float = 60, check: bool = True) -> tuple[int, str, str]:
        self.calls.append(list(args))
        if args[:2] == ("rm", "-f"):
            name = args[2]
            if self.left.get(name, 0) > 0:
                self.left[name] -= 1
                return 1, "", f"Error: removal of container {name} is already in progress"
            self.left.pop(name, None)
            return 0, "", ""
        if args[:2] == ("container", "inspect"):
            return (0 if args[-1] in self.left else 1), "", ""
        if args[:2] == ("ps", "-a"):
            return 0, "\n".join(self.left), ""
        return 0, "", ""


async def test_remove_container_retries_until_the_container_is_gone(monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression: one `rm -f` during the engine's own removal left the infra container behind."""
    import bobos_sandbox.manager as mod

    monkeypatch.setattr(mod, "REMOVE_RETRY_SECONDS", 0.01)
    engine = RemovalEngine({"bobos-sbx-s-1-infra": 3})
    m = SandboxManager("bobos-sbx", _engine=engine)
    assert await m.remove_container("bobos-sbx-s-1-infra") is True
    assert [c for c in engine.calls if c[0] == "rm"] == [["rm", "-f", "bobos-sbx-s-1-infra"]] * 4
    stuck = RemovalEngine({"bobos-sbx-s-2-infra": 10**6})
    assert await SandboxManager("bobos-sbx", _engine=stuck).remove_container("bobos-sbx-s-2-infra", timeout=0.1) is False


async def test_sweep_removes_every_leftover_and_reports_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    import bobos_sandbox.manager as mod

    monkeypatch.setattr(mod, "REMOVE_RETRY_SECONDS", 0.01)
    monkeypatch.setattr(mod, "REMOVE_TIMEOUT", 0.2)
    engine = RemovalEngine({"bobos-sbx-s-1": 1, "bobos-sbx-s-1-infra": 2, "bobos-sbx-s-1-egress": 1, "bobos-sbx-s-1-git": 1,
                            "bobos-sbx-t-1-infra": 10**6})
    swept = await SandboxManager("bobos-sbx", _engine=engine).sweep()
    assert set(swept["containers"]) == {"bobos-sbx-s-1", "bobos-sbx-s-1-infra", "bobos-sbx-s-1-egress", "bobos-sbx-s-1-git"}
    assert swept["failed"] == ["bobos-sbx-t-1-infra"]
    # Turn containers before infra containers: an infra container holds the turn's namespaces.
    removed = [c[2] for c in engine.calls if c[:2] == ["rm", "-f"]]
    assert removed.index("bobos-sbx-s-1") < removed.index("bobos-sbx-s-1-infra")


async def test_shared_network_is_created_again_when_it_was_removed() -> None:
    """Finding 2: a missing network makes the infra start fail once; the manager recreates it and retries."""
    calls: List[List[str]] = []
    state = {"exists": True}

    class FakeEngine(Engine):
        async def run(self, *args: str, timeout: float = 60, check: bool = True) -> tuple[int, str, str]:
            calls.append(list(args))
            if args[:2] == ("container", "inspect"):
                return 1, "", "no such container"
            if args[:2] == ("network", "inspect"):
                return (0 if state["exists"] else 1), "", ""
            if args[:2] == ("network", "create"):
                state["exists"] = True
                return 0, "", ""
            if args[:2] == ("run", "-d") and not state["exists"]:
                return 125, "", "Error: unable to find network with name or ID bobos-sbx-net: network not found"
            return 0, "", ""

    m = SandboxManager("bobos-sbx", _engine=FakeEngine(binary="podman", podman=True))
    spec = m.turn_spec("s", 1, "img", {})
    await m.start_infra(spec, 60)
    state["exists"] = False  # Someone ran `network prune` between turns.
    await m.start_infra(spec, 60)
    assert ["network", "create", "--driver", "bridge", "--label", "io.bobos.sandbox=bobos-sbx", "bobos-sbx-net"] in calls
    assert sum(1 for c in calls if c[:2] == ["run", "-d"]) == 3
    assert all("--rm" in c for c in calls if c[:2] == ["run", "-d"]), "the infra container removes itself when it exits"


def test_runner_send_survives_oversized_and_unencodable_messages() -> None:
    """Finding 4: a too-large event is shortened, a too-large result becomes a small error result."""
    import io

    from bobos_sandbox.runner import Runner, cap_event, cap_output

    out = io.BytesIO()
    runner = Runner(out)
    runner.send({"type": "tool_result", "tool_call_id": "t", "tool": "x", "output": "a" * (17 * 1024 * 1024), "is_error": False})
    runner.send({"type": "text", "text": "bad \udc80 surrogate"})
    huge = [{"path": f"node_modules/{i:07d}/" + "x" * 200, "status": "A"} for i in range(90000)]
    runner.send(protocol.result(status="completed", output={"stop_reason": "end_turn", "workspace": {
        "branch": "b", "base_commit": "1", "head_commit": "2", "changed_files": huge}}, data={"bobos": {}}))
    lines = [protocol.decode(line, protocol.RUNNER_TYPES) for line in out.getvalue().splitlines()]
    assert [m["type"] for m in lines] == ["tool_result", "text", "result"]
    assert len(lines[0]["output"]) < 64 * 1024 and "characters cut" in lines[0]["output"]
    assert lines[2]["status"] == "error" and lines[2]["output"]["workspace"]["head_commit"] == "2"
    # The runner caps before sending, so a real result keeps its status.
    output = {"workspace": {"changed_files": huge}}
    cap_output(output)
    assert len(output["workspace"]["changed_files"]) == 2000 and output["workspace"]["changed_files_total"] == 90000
    event = cap_event({"type": "tool_call", "tool_call_id": "t", "tool": "write_to_file",
                       "input": {"path": "a", "content": "y" * 500000}})
    assert len(json.dumps(event)) < 10000


class ScriptedTurn:
    """A TurnProcess stand-in that plays the runner's messages."""

    def __init__(self, messages: List[Dict[str, Any]]) -> None:
        self.messages = list(messages)
        self.name = "scripted"
        self.ready = protocol.ready(fake=True, version="t")
        self.egress_check = None
        self.stderr_tail = ["boom sk-SECRET-123 in stderr"]
        self.sent: List[Dict[str, Any]] = []
        self.git_events: List[Dict[str, Any]] = []

    def take_git_events(self) -> List[Dict[str, Any]]:
        events, self.git_events = self.git_events, []
        return events

    async def stop_git(self) -> List[Dict[str, Any]]:
        return self.take_git_events()

    async def receive(self) -> Any:
        return self.messages.pop(0) if self.messages else None

    async def send(self, message: Dict[str, Any]) -> bool:
        self.sent.append(message)
        return True

    async def finish(self, timeout: float = 30) -> None:
        pass


class ScriptedManager:
    def __init__(self, turn: ScriptedTurn) -> None:
        self.turn = turn

    async def start_turn(self, *args: Any, **kwargs: Any) -> Any:
        return self.turn

    def forget(self, handle: Any) -> None:
        pass


async def test_redact_reaches_everything_agno_gets() -> None:
    """Finding 3: with `redact`, no secret reaches Agno's events or run output, also when split across chunks."""
    from bobos_agent import run_result
    from bobos_sandbox import NativeBobAgent

    secret = "sk-SECRET-123"
    messages = [
        {"type": "text", "text": "the key is sk-SEC"},
        {"type": "text", "text": "RET-123 and more "},
        {"type": "plan", "entries": [{"content": f"use {secret}", "status": "pending"}]},
        {"type": "tool_call", "tool_call_id": "t1", "tool": "execute_command", "input": {"command": f"echo {secret}"}},
        {"type": "tool_result", "tool_call_id": "t1", "tool": "execute_command", "output": f"{secret}\n", "is_error": False},
        {"type": "text", "text": f"done {secret}"},
        protocol.result(status="completed", output={"stop_reason": "end_turn", "usage": {}, "workspace": {
            "patch": f"+{secret}", "changed_files": [{"path": f"{secret}.txt", "status": "A"}]}}, data={}),
    ]
    turn = ScriptedTurn(messages)
    # What the git proxy reports, with a field the host does not pass on.
    turn.git_events = [{"type": "repository.pull_request", "number": 3, "url": "https://github.com/a/b/pull/3",
                        "title": f"Use {secret}", "head": "fix", "base": "main", "repository": "https://github.com/a/b",
                        "turn": 1, "extra": "dropped"}]
    agent = NativeBobAgent.from_definition({"name": "r", "instructions": "x", "approval": "auto"},
                                           manager=ScriptedManager(turn),
                                           redact=lambda text: text.replace(secret, "[redacted]"))
    events, run = [], None
    async for item in agent.arun("go", session_id="sesn_r", stream=True, stream_events=True, yield_run_output=True):
        if type(item).__name__ == "RunOutput":
            run = item
        else:
            events.append(item)
    assert run is not None and run.status.value == "COMPLETED"
    everything = repr(events) + repr(run.to_dict())
    assert secret not in everything and "SEC" + "RET-123" not in everything
    assert "[redacted]" in run.content and "the key is [redacted] and more" in run.content
    assert run_result(run)["workspace"]["patch"] == "+[redacted]"
    git = [e.metadata for e in events if getattr(e, "name", None) == "bobos_git"]
    assert git == [{"name": "bobos_git", "type": "repository.pull_request", "data": {
        "number": 3, "url": "https://github.com/a/b/pull/3", "title": "Use [redacted]", "head": "fix", "base": "main",
        "repository": "https://github.com/a/b", "turn": 1}}]

    # Error messages too, including the container's stderr.
    failing = NativeBobAgent.from_definition({"name": "r", "instructions": "x", "approval": "auto"},
                                             manager=ScriptedManager(ScriptedTurn([])),
                                             redact=lambda text: text.replace(secret, "[redacted]"))
    run = None
    async for item in failing.arun("go", session_id="sesn_r2", stream=True, yield_run_output=True):
        if type(item).__name__ == "RunOutput":
            run = item
    assert run.status.value == "ERROR" and secret not in run.content and "[redacted]" in run.content
