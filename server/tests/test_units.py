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


def test_sandbox_network_adds_repository_and_bob_hosts():
    from bobos_server.environments import BOB_HOSTS, sandbox_network

    assert sandbox_network({"network": {"mode": "open", "allow": []}}, None, {}) == "isolated"
    net = sandbox_network({"network": {"mode": "restricted", "allow": ["pypi.org"]}},
                          {"url": "https://github.com/octocat/Hello-World"},
                          {"BOB_GATEWAY_URL": "https://gw.example.com/x"})
    assert net["mode"] == "restricted"
    assert net["allow"][0] == "pypi.org" and "github.com" in net["allow"] and "gw.example.com" in net["allow"]
    assert set(BOB_HOSTS) <= set(net["allow"]) and len(net["allow"]) == len(set(net["allow"]))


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
