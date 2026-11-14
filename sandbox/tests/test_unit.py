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


def test_merge_session_data_prefers_the_volume() -> None:
    host = {"bob_session_id": "old", "bobos": {"branch": "b"}, "bobos_native": {"turns": 2}}
    volume = {"bob_session_id": "new"}
    assert merge_session_data(host, volume) == {"bob_session_id": "new", "bobos": {"branch": "b"}}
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
        ("-e", "BOB_API_KEY"), ("-e", "GIT_TOKEN"), ("-e", "HOME=/home/bob"), ("--cap-drop", "ALL"),
        ("--label", "io.bobos.sandbox=bobos-sbx"), ("--label", "io.bobos.session=sesn_abc"), ("--label", "io.bobos.turn=2"),
    ]:
        assert pair in pairs, pair
    assert "--read-only" in args and "--privileged" not in args
    assert args[-4:] == ["img:1", "python", "-m", "bobos_sandbox.runner"]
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
    assert ("--network", "container:bobos-sbx-sesn_abc-2") in pairs
    assert ("--cap-drop", "ALL") in pairs and ("--cap-add", "NET_ADMIN") in pairs
    assert "-v" not in args and "BOB_API_KEY" not in " ".join(args)
    assert args[-4:] == ["python", "-m", "bobos_sandbox.egress", '{"mode":"restricted","allow":["pypi.org"]}']
    # The turn container itself never gets NET_ADMIN.
    assert "NET_ADMIN" not in spec.run_args()


def test_egress_ruleset() -> None:
    from bobos_sandbox import egress

    rules = egress.ruleset("isolated", ["10.89.0.1"], [])
    assert "policy drop" in rules and 'oifname "lo" accept' in rules
    assert "ip daddr { 10.89.0.1 } udp dport 53 accept" in rules
    assert "192.168.0.0/16" in rules and "10.0.0.0/8" in rules and "meta nfproto ipv6 drop" in rules
    assert rules.index("udp dport 53") < rules.index("10.0.0.0/8, ") < rules.rindex("    accept")
    restricted = egress.ruleset("restricted", [], ["151.101.0.223"])
    assert "ip daddr { 151.101.0.223 } accept" in restricted
    assert "\n    accept\n" not in restricted
    assert egress.nameservers("nameserver 10.89.0.1\nnameserver ::1\nsearch x\n") == ["10.89.0.1"]


def test_egress_allow_list_never_allows_private() -> None:
    from bobos_sandbox import egress

    def fake_resolver(host: str, *args: Any) -> List[Any]:
        table = {"pypi.org": ["151.101.0.223"], "bobos-server": ["10.89.0.5"], "both": ["8.8.8.8", "192.168.1.2"]}
        if host not in table:
            raise OSError("no such host")
        return [(None, None, None, None, (a, 0)) for a in table[host]]

    allowed, warnings = egress.resolve_allow(
        ["pypi.org", "bobos-server", "both", "nowhere", "1.2.3.0/24", "10.0.0.0/8"], resolver=fake_resolver)
    assert allowed == ["151.101.0.223", "8.8.8.8", "1.2.3.0/24"]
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
    assert engine.command("ps")[:3] == ["podman", "--remote", "ps"]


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
    assert ready == {"type": "ready", "protocol": 1, "runner": "0.1.0", "fake": True}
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
    assert result["status"] == "cancelled"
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
