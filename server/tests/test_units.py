from agno.models.response import ToolExecution
from agno.run.agent import (CustomEvent, RunContentEvent, RunOutput, RunPausedEvent, ToolCallCompletedEvent,
                            ToolCallStartedEvent)
from agno.run.base import RunStatus

from bobos_server.environments import containerfile, normalize, RESTRICTED_WARNING  # noqa: F401
from bobos_server.errors import ApiError
from bobos_server.eventmap import Translator, approval_from_paused, run_result
from bobos_server.sessions import _usage
from bobos_server.vault import Redactor

import pytest


def test_redactor_replaces_values_everywhere():
    r = Redactor({"BOB_API_KEY": "sk-abcdef123", "SHORT": "ab", "OTHER": "sk-abcdef123-longer"})
    data = {"text": "key sk-abcdef123 and sk-abcdef123-longer", "list": ["sk-abcdef123"], "n": 3,
            "sk-abcdef123": "as key"}
    out = r(data)
    assert out["text"] == "key [secret:BOB_API_KEY] and [secret:OTHER]"
    assert out["list"] == ["[secret:BOB_API_KEY]"] and out["n"] == 3 and "[secret:BOB_API_KEY]" in out
    assert r("ab cd") == "ab cd"  # values shorter than 4 characters are not redacted


def test_translator_maps_a_turn():
    t = Translator()
    outs = t.feed(RunContentEvent(content="Hello "))
    assert [(o.type, o.stored) for o in outs] == [("agent.message_delta", False)]
    t.feed(RunContentEvent(content="world"))
    tool = ToolExecution(tool_call_id="c1", tool_name="execute_command", tool_args={"command": "ls"})
    outs = t.feed(ToolCallStartedEvent(tool=tool))
    assert [o.type for o in outs] == ["agent.message", "agent.tool_call"]
    assert outs[0].data == {"text": "Hello world"}
    assert outs[1].data == {"tool_call_id": "c1", "tool": "execute_command", "input": {"command": "ls"}}
    tool.result = "x" * 20000
    tool.tool_call_error = True
    outs = t.feed(ToolCallCompletedEvent(tool=tool))
    assert outs[0].type == "agent.tool_result" and outs[0].data["is_error"] is True
    assert len(outs[0].data["output"].encode()) < 16 * 1024 + 100
    outs = t.feed(CustomEvent(name="bob_plan", entries=[{"content": "a", "status": "completed"}]))
    assert outs[0].data == {"entries": [{"content": "a", "status": "completed"}]}
    t.feed(RunContentEvent(content="Final."))
    meta = {"sandbox": {"native_metadata": {"bobos": {"stop_reason": "max_turns", "usage": {"cost": 1}}}}}
    outs, outcome = t.finish(RunOutput(status=RunStatus.completed, content="Final.", metadata=meta))
    assert [o.type for o in outs] == ["agent.message"]
    assert outcome.status == "completed" and outcome.stop_reason == "max_turns" and outcome.content == "Final."


def test_translator_uses_content_when_no_chunks():
    outs, outcome = Translator().finish(RunOutput(status=RunStatus.completed, content="Only this"))
    assert outs[0].data == {"text": "Only this"} and outcome.stop_reason == "end_turn"


def test_translator_error_and_cancel():
    _, outcome = Translator().finish(RunOutput(status=RunStatus.error, content="boom"))
    assert outcome.status == "error" and outcome.error == "boom"
    _, outcome = Translator().finish(RunOutput(status=RunStatus.cancelled, content="Run cancelled"))
    assert outcome.status == "cancelled"


def test_paused_event_to_approval():
    tool = ToolExecution(tool_call_id="t9", tool_name="execute_command", tool_args={"command": "rm -rf x"},
                         requires_confirmation=True)
    event = RunPausedEvent(external_agent_request={"tool_call_id": "t9", "digest": "d"}, tools=[tool])
    from bobos_server.eventmap import approval_id

    expected = approval_id("run-1", "t9")
    assert expected.startswith("apr_") and len(expected) == 20 and expected == approval_id("run-1", "t9")
    assert approval_id("run-2", "t9") != expected
    assert approval_from_paused(event, "run-1") == {"id": expected, "tool_call_id": "t9", "tool": "execute_command",
                                                    "input": {"command": "rm -rf x"}}
    outs = Translator(run_id="run-1").feed(event)
    assert outs[-1].type == "approval.requested" and outs[-1].data["approval_id"] == expected
    assert outs[-1].data["tool_call_id"] == "t9"
    # Through the wire as a dict (as the sandbox coordinator hands events on)
    assert approval_from_paused(event.to_dict(), "run-1")["id"] == expected


def test_run_result_reads_native_metadata_first():
    assert run_result({"metadata": {"bobos": {"repository": {}}}}) is None
    assert run_result({"metadata": {"sandbox": {"native_metadata": {"bobos": {"stop_reason": "x"}}}}}) == {"stop_reason": "x"}


def test_usage_aggregates():
    u = _usage({}, {"cost": 0.4, "total_cost": 0.4, "num_turns": 3, "duration_ms": 100, "num_tool_calls": 2})
    u = _usage(u, {"cost": 0.8, "total_cost": 1.2, "num_turns": 1, "duration_ms": 50, "num_tool_calls": 0})
    assert u == {"total_cost": 1.2, "last_turn_cost": 0.8, "num_turns": 4, "duration_ms": 150, "num_tool_calls": 2}


def test_environment_normalize_and_containerfile():
    spec = normalize({"name": "py", "packages": {"apt": ["jq"], "pip": ["ruff==0.6.0"]},
                      "network": {"mode": "restricted", "allow": ["pypi.org"]}})
    assert spec["packages"] == {"apt": ["jq"], "pip": ["ruff==0.6.0"]}
    text = containerfile("bobos-sandbox:1", spec["packages"])
    assert text.startswith("FROM bobos-sandbox:1\nUSER root\n") and "pip install --no-cache-dir ruff==0.6.0" in text
    assert text.rstrip().endswith("USER 1000:1000")
    for bad in ({"name": "x", "foo": 1}, {"name": "x", "packages": {"brew": []}}, {"name": "x", "network": {"hosts": []}},
                {"name": "x", "packages": {"apt": ["jq; rm -rf /"]}}, {"name": "default", "image": "x"}):
        with pytest.raises(ApiError) as error:
            normalize(bad)
        assert error.value.status == 422


def test_sandbox_network_adds_bob_hosts_but_not_the_repository():
    """Only the turn's git proxy reaches the repository host; Bob's allow list does not get it."""
    from bobos_server.environments import BOB_HOSTS, sandbox_network

    assert sandbox_network({"network": {"mode": "open", "allow": []}}, {}) == "isolated"
    net = sandbox_network({"network": {"mode": "restricted", "allow": ["pypi.org"]}},
                          {"BOB_GATEWAY_URL": "https://gw.example.com/x"})
    assert net["mode"] == "restricted"
    assert net["allow"][0] == "pypi.org" and "github.com:443" not in net["allow"] and "gw.example.com:443" in net["allow"]
    # Bob's own hosts get HTTPS only; the user's entry keeps the default ports 80 and 443.
    assert {f"{h}:443" for h in BOB_HOSTS} <= set(net["allow"]) and len(net["allow"]) == len(set(net["allow"]))


def test_environment_validation_hardening():
    """Audit findings: trailing newlines, runtime switches in env, allow entries with ports."""
    from bobos_server.environments import registry, url_package

    for bad in ({"name": "x\n"}, {"name": "x", "env": {"A\n": "1"}}, {"name": "x", "secrets": ["A\n"]},
                {"name": "x", "packages": {"pip": ["ruff\n"]}}, {"name": "x", "image": "img:1\n"},
                {"name": "x", "env": {"BOBOS_FAKE_BOB": "1"}}, {"name": "x", "env": {"LD_PRELOAD": "/x.so"}},
                {"name": "x", "env": {"BOB_API_KEY": "k"}},
                {"name": "x", "network": {"mode": "restricted", "allow": ["a.com:0"]}},
                {"name": "x", "network": {"mode": "restricted", "allow": ["a.com:99999"]}},
                {"name": "x", "network": {"mode": "restricted", "allow": ["a.com:http"]}}):
        with pytest.raises(ApiError) as error:
            normalize(bad)
        assert error.value.status == 422, bad
    ok = normalize({"name": "x", "env": {"BOB_GATEWAY_URL": "https://g", "CI": "1"},
                    "network": {"mode": "restricted", "allow": ["example.com:8443", "1.2.3.0/24", "1.2.3.0/24:22"]}})
    assert ok["network"]["allow"] == ["example.com:8443", "1.2.3.0/24", "1.2.3.0/24:22"]
    for kind, item in (("pip", "https://x.example/p.whl"), ("pip", "git+https://github.com/a/b"), ("pip", "src/pkg"),
                       ("pip", "pkg@file:/x"), ("npm", "user/repo"), ("npm", "github:user/repo"),
                       ("npm", "x@git+ssh://h/r"), ("npm", "@scope/name/extra"), ("apt", "https://x/a.deb")):
        assert url_package(kind, item), (kind, item)
    for kind, item in (("pip", "requests>=2"), ("npm", "typescript@5"), ("npm", "@scope/name@1.0"),
                       ("apt", "jq"), ("apt", "pkg/bookworm-backports")):
        assert not url_package(kind, item), (kind, item)
    assert registry("ghcr.io/a/b:1") == "ghcr.io" and registry("localhost:5000/x") == "localhost:5000"
    assert registry("python:3.12") == "docker.io" and registry("library/python") == "docker.io"


def test_environment_sources_follow_the_operator_settings():
    from bobos_server.config import Settings
    from bobos_server.environments import EnvironmentStore

    def store(**kw):
        return EnvironmentStore(None, Settings(database_url="x", api_token="t", vault_key="k", sandbox_image="img",
                                               checkpoint_dir="/tmp", **kw), "podman")

    url_spec = normalize({"name": "x", "packages": {"pip": ["git+https://github.com/a/b"]}})
    with pytest.raises(ApiError) as error:
        store()._check_sources(url_spec)
    assert error.value.code == "url_package_not_allowed"
    store(env_allow_url_packages=True)._check_sources(url_spec)
    image_spec = normalize({"name": "x", "image": "docker.io/library/python:3.12"})
    store()._check_sources(image_spec)  # empty list: any registry
    with pytest.raises(ApiError) as error:
        store(env_registries=("ghcr.io",))._check_sources(image_spec)
    assert error.value.code == "registry_not_allowed"
    store(env_registries=("ghcr.io", "docker.io"))._check_sources(image_spec)


def test_settings_egress_block_and_tmp_size():
    from bobos_server.config import ConfigError, Settings

    base = {"BOBOS_DATABASE_URL": "postgresql://u:p@h/d", "BOBOS_API_TOKEN": "t"}
    s = Settings.from_env({**base, "BOBOS_EGRESS_BLOCK": " 9.1.2.3, 9.0.0.0/8,", "BOBOS_ENV_REGISTRIES": "ghcr.io"},
                          need_secrets=False)
    assert s.egress_block == ("9.1.2.3", "9.0.0.0/8") and s.env_registries == ("ghcr.io",) and s.sandbox_tmp_size == "1g"
    for bad in ({"BOBOS_EGRESS_BLOCK": "::1"}, {"BOBOS_EGRESS_BLOCK": "nine"}, {"BOBOS_SANDBOX_TMP_SIZE": "lots"}):
        with pytest.raises(ConfigError):
            Settings.from_env({**base, **bad}, need_secrets=False)


def test_native_runner_manager_uses_the_servers_image_and_settings():
    from bobos_server.config import Settings
    from bobos_server.runner import NativeRunner

    settings = Settings(database_url="x", api_token="t", vault_key="k", sandbox_image="ghcr.io/x/sandbox:1",
                        checkpoint_dir="/tmp", project="bobos-dev-mgr", egress_block=("9.0.0.0/8",),
                        sandbox_tmp_size="512m")
    runner = NativeRunner(settings, None, "podman")
    manager = runner._manager()
    assert manager is runner._manager()  # one manager: the sweep sees the live turns
    assert manager.helper_image == "ghcr.io/x/sandbox:1" and manager.tmp_size == "512m"
    assert manager.egress_block == ["9.0.0.0/8"]


def test_stream_redactor_holds_back_only_a_possible_secret_start():
    from bobos_server.vault import StreamRedactor

    stream = StreamRedactor(Redactor({"K": "sk-secret-99"}))
    out = [stream.feed(c) for c in ("hello sk", "-sec", "ret-99 and sk-", "other")]
    out.append(stream.flush())
    assert "".join(out) == "hello [secret:K] and sk-other"
    assert out[0] == "hello " and out[1] == ""  # "sk" and "sk-sec" could start the secret
    plain = StreamRedactor(Redactor({}))
    assert plain.feed("anything") == "anything"


def test_tool_output_is_redacted_before_the_cut():
    secret = "s3cr3t-value-xyz"
    t = Translator(redact=Redactor({"S": secret}))
    tool = ToolExecution(tool_call_id="c", tool_name="x", tool_args={})
    t.feed(ToolCallStartedEvent(tool=tool))
    tool.result = "a" * (16 * 1024 - 5) + secret
    out = t.feed(ToolCallCompletedEvent(tool=tool))[0].data["output"]
    assert "s3cr" not in out
    tool.result = {"text": "é " + secret}
    assert "[secret:S]" in t.feed(ToolCallCompletedEvent(tool=tool))[0].data["output"]


def test_containerfile_quotes_packages_and_image_is_strict():
    text = containerfile("bobos-sandbox-native:0.1.0", {"pip": ["requests>=2"], "apt": ["jq"]})
    assert "pip install --no-cache-dir 'requests>=2'" in text
    for bad in ("x\nRUN rm -rf /", "x y", "-x", "x:tag\tRUN"):
        with pytest.raises(ApiError):
            normalize({"name": "e", "image": bad})
    with pytest.raises(ValueError):
        containerfile("x\nRUN id", {})


async def test_cancelled_engine_command_is_killed(tmp_path):
    import asyncio
    import os
    import time

    from bobos_server import engine as eng

    pidfile = tmp_path / "pid"
    task = asyncio.create_task(eng.run("sh", "-c", f"echo $$ > {pidfile}; exec sleep 30", timeout=60))
    await asyncio.sleep(0.5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    pid = int(pidfile.read_text())
    time.sleep(0.2)
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_usage_never_goes_down():
    u = _usage({"total_cost": 1.5}, {"cost": 0.0, "total_cost": 0.0, "num_turns": 0})
    assert u["total_cost"] == 1.5 and u["last_turn_cost"] == 0.0
    u = _usage({"total_cost": 1.5}, {"cost": 0.25, "total_cost": 0.0})
    assert u["total_cost"] == 1.75


def test_redactor_bytes():
    assert Redactor({"K": "abcd1234"}).bytes(b"\xff abcd1234 \xfe") == b"\xff [secret:K] \xfe"


def test_storable_replaces_what_postgres_refuses_in_values_and_keys():
    from bobos_server.sessions import storable

    data = {"out\x00": ["a\x00b", {"k": "\x00\x00"}, ("\ud800",)], "n": 3, "none": None, "ok": "a\U0001F600\x01b"}
    assert storable(data) == {"out\ufffd": ["a\ufffdb", {"k": "\ufffd\ufffd"}, ["\ufffd"]], "n": 3, "none": None,
                              "ok": "a\U0001F600\x01b"}
    assert storable("plain") == "plain" and storable(None) is None


def test_native_runner_passes_the_redactor_to_the_agent():
    from bobos_server.config import Settings
    from bobos_server.runner import NativeRunner, TurnRequest

    settings = Settings(database_url="x", api_token="t", vault_key="k", sandbox_image="img", checkpoint_dir="/tmp",
                        project="bobos-dev-unit")
    redact = Redactor({"K": "abcd1234"}).text
    request = TurnRequest(session_id="sesn_x", run_id="r", agent_id="a", agent_version=1,
                          definition={"name": "a", "instructions": "x"}, image="img", env={}, input="",
                          metadata={}, redact=redact)
    agent = NativeRunner(settings, None, "podman")._agent(request)
    assert agent.redact is redact


async def test_native_runner_clear_releases_a_stale_claim_and_removes_the_containers():
    from bobos_server.config import Settings
    from bobos_server.runner import NativeRunner, TurnRequest

    settings = Settings(database_url="x", api_token="t", vault_key="k", sandbox_image="img", checkpoint_dir="/tmp",
                        project="bobos-dev-unit")
    request = TurnRequest(session_id="sesn_clear", run_id="new-run", agent_id="a", agent_version=1,
                          definition={"name": "a", "instructions": "x"}, image="img", env={}, input="", metadata={})
    removed = []

    class Manager:
        async def containers(self, session_id):
            return ["sbx-sesn_clear-1-infra", "sbx-sesn_clear-1"] if session_id == "sesn_clear" else []

        async def remove_container(self, name):
            removed.append(name)
            return True

    runner = NativeRunner(settings, None, "podman")
    runner._manager = Manager
    # The claim of a run whose stream nobody reads any more (a failed turn of an older server).
    runner._agent(request)._sessions_in_flight["sesn_clear"] = "stale-run"
    assert await runner.clear(request) == ["stale-run"]
    assert "sesn_clear" not in runner._agent(request)._sessions_in_flight
    assert removed == ["sbx-sesn_clear-1", "sbx-sesn_clear-1-infra"]


def test_git_proxy_events_become_session_events():
    from bobos_server.eventmap import Translator

    data = {"refs": [{"ref": "refs/heads/fix", "old": "0" * 40, "new": "1" * 40, "created": True}],
            "repository": "https://github.com/acme/app", "turn": 2}
    event = {"event": "CustomEvent", "name": "bobos_git",
             "metadata": {"name": "bobos_git", "type": "repository.pushed", "data": data}}
    assert [(o.type, o.data) for o in Translator().feed(event)] == [("repository.pushed", data)]
    other = {"event": "CustomEvent", "name": "bobos_git", "metadata": {"name": "bobos_git", "type": "session.state", "data": {}}}
    assert Translator().feed(other) == []


def test_subagent_work_becomes_linked_events_and_never_the_answer():
    link = {"name": "helper", "call_id": "spawn-1", "at": "2026-11-16T20:56:20Z"}

    def sub(event):
        return CustomEvent(name="bob_subagent", metadata={"name": "bob_subagent", "event": event})

    t = Translator(redact=Redactor({"S": "s3cr3t-value"}))
    outs = t.feed(RunContentEvent(content="I start the helper."))
    outs += t.feed(sub({"type": "tool_call", "tool_call_id": "c1", "tool": "execute_command",
                        "input": {"command": "ls"}, "subagent": link}))
    outs += t.feed(sub({"type": "tool_result", "tool_call_id": "c1", "tool": "execute_command",
                        "output": "found s3cr3t-value", "is_error": False, "subagent": link}))
    outs += t.feed(RunContentEvent(content="Done."))
    outs += t.feed(sub({"type": "message", "text": "helper is done", "subagent": link}))
    outs += t.feed(sub({"type": "subagent", "subagent": {"name": "helper", "call_id": "spawn-1"},
                        "subagent_id": "x", "stop_reason": "error", "is_error": True, "duration_ms": 5,
                        "num_turns": 2, "num_tool_calls": 1, "cost": 0.1}))
    stored = [(o.type, o.data) for o in outs if o.stored]
    assert [kind for kind, _ in stored] == ["agent.message", "agent.tool_call", "agent.tool_result",
                                             "agent.message", "agent.message", "subagent.completed", "session.error"]
    assert stored[0][1] == {"text": "I start the helper."}
    assert stored[1][1]["subagent"] == link and stored[1][1]["tool"] == "execute_command"
    assert stored[2][1]["output"] == "found [secret:S]"  # the same redaction as the agent's own output
    assert stored[4][1] == {"text": "helper is done", "subagent": link}
    assert stored[5][1]["num_turns"] == 2 and stored[5][1]["subagent"] == {"name": "helper", "call_id": "spawn-1"}
    assert stored[6][1]["subagent"]["name"] == "helper" and "failed (error)" in stored[6][1]["message"]
    _, outcome = t.finish(RunOutput(status=RunStatus.completed, content="I start the helper.Done."))
    assert outcome.content == "Done."  # the agent's last message, not the subagent's


def test_a_subagent_approval_names_the_subagent():
    tool = ToolExecution(tool_call_id="c7", tool_name="execute_command", tool_args={"command": "ls"},
                         requires_confirmation=True)
    event = RunPausedEvent(run_id="run-1", tools=[tool], external_agent_request={
        "tool_call_id": "c7", "native": {"sdk": "bob", "tool_call_id": "c7",
                                         "subagent": {"name": "helper", "call_id": "spawn-1"}}})
    approval = approval_from_paused(event, "run-1")
    assert approval["subagent"] == {"name": "helper", "call_id": "spawn-1"}
    (out,) = Translator(run_id="run-1").feed(event)
    assert out.type == "approval.requested" and out.data["subagent"] == {"name": "helper", "call_id": "spawn-1"}
    plain = RunPausedEvent(run_id="run-1", tools=[tool], external_agent_request={"tool_call_id": "c7"})
    assert "subagent" not in approval_from_paused(plain, "run-1")
