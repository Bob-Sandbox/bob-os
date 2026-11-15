"""The git proxy (`bobos_sandbox.gitproxy`) with real git against a local git host (`git_upstream.py`).

No container engine is needed: the proxy and the git host run in threads of this process, on
loopback. The proxy speaks plain HTTP upstream here (its test mode); the URL stays https.
"""

from __future__ import annotations

import base64
import functools
import gzip
import shutil
import tempfile
import http.client
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import pytest

from bobos_sandbox import gitproxy
from bobos_sandbox.gitproxy import FLUSH, Proxy, ReportParser, Reader, parse_commands, pkt

sys.path.insert(0, str(Path(__file__).parent))
from git_upstream import GIT_ENV, Upstream, make_repo  # noqa: E402

TOKEN = "ghp_test-token-value-1234"
ZERO = "0" * 40


@functools.cache
def template() -> str:
    """The test repository, made once and copied for every test."""
    root = tempfile.mkdtemp(prefix="gitproxy-template-")
    make_repo(root, "acme/app")
    return root


def repository(root: Path) -> None:
    shutil.copytree(template(), root)


class Rig:
    """A git host and a proxy in front of it, and git commands that go through the proxy."""

    def __init__(self, tmp: Path, push: str = "branches", token: Optional[str] = TOKEN, ref: Optional[str] = None,
                 require_token: Optional[str] = None, github: bool = True, path: str = "acme/app",
                 addresses: Optional[Dict[str, List[str]]] = None) -> None:
        self.tmp = tmp
        repository(tmp / "srv")
        self.upstream = Upstream(("127.0.0.1", 0), str(tmp / "srv"), require_token=require_token, github=github)
        self.uport = self.upstream.server_address[1]
        self.events: List[Dict[str, Any]] = []
        self.url = f"https://127.0.0.1:{self.uport}/{path}"
        config = {"url": self.url, "push": push, "ref": ref, "session_branch": "bobos/abc12345", "addresses": addresses}
        self.proxy = Proxy(config, token, "x-access-token", insecure=True, emit=self.events.append)
        self.server = gitproxy.serve(self.proxy, 0)
        self.pport = self.server.server_address[1]
        for server in (self.upstream, self.server):
            threading.Thread(target=server.serve_forever, daemon=True).start()
        base = self.url.removesuffix(".git")
        self.rewrite = [f"url.http://127.0.0.1:{self.pport}/127.0.0.1:{self.uport}/{path.removesuffix('.git')}.insteadOf={base}"]

    def git(self, *args: str, cwd: Optional[Path] = None, check: bool = True, config: tuple = ()) -> subprocess.CompletedProcess:
        command = ["git"]
        for item in [*self.rewrite, *config]:
            command += ["-c", item]
        env = {**os.environ, **GIT_ENV, "GIT_TERMINAL_PROMPT": "0", "GIT_AUTHOR_NAME": "b", "GIT_AUTHOR_EMAIL": "b@b",
               "GIT_COMMITTER_NAME": "b", "GIT_COMMITTER_EMAIL": "b@b"}
        result = subprocess.run([*command, *args], cwd=cwd or self.tmp, env=env, capture_output=True, text=True, timeout=120)
        if check and result.returncode != 0:
            raise AssertionError(f"git {args} failed: {result.stderr}")
        return result

    def clone(self) -> Path:
        target = self.tmp / "work"
        self.git("clone", "--quiet", self.url + ".git", str(target))
        return target

    def commit(self, work: Path, name: str = "change.txt") -> None:
        (work / name).write_text(name)
        self.git("add", name, cwd=work)
        self.git("commit", "--quiet", "-m", name, cwd=work)

    def heads(self) -> str:
        return self.git("ls-remote", self.url).stdout

    def raw(self, method: str, path: str, body: Optional[bytes] = None, headers: Optional[Dict[str, str]] = None) -> http.client.HTTPResponse:
        conn = http.client.HTTPConnection("127.0.0.1", self.pport, timeout=30)
        conn.request(method, path, body=body, headers=headers or {})
        return conn.getresponse()

    def close(self) -> None:
        for server in (self.server, self.upstream):
            server.shutdown()
            server.server_close()


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[Any]:
    made: List[Rig] = []

    def build(**kwargs: Any) -> Rig:
        r = Rig(tmp_path / str(len(made)), **kwargs)
        made.append(r)
        return r

    yield build
    for r in made:
        r.close()


def basic(token: str) -> str:
    return "Basic " + base64.b64encode(f"x-access-token:{token}".encode()).decode()


# ------------------------------------------------------------------- git through the proxy


def test_clone_fetch_and_a_branch_push_carry_the_token_upstream_only(rig: Any) -> None:
    r = rig()
    work = r.clone()
    assert all(s["authorization"] == basic(TOKEN) for s in r.upstream.seen)
    r.commit(work)
    out = r.git("push", "-u", "origin", "HEAD:refs/heads/fix/type-error", cwd=work)
    assert "[new branch]" in out.stderr and "fix/type-error" in r.heads()
    assert r.events == [{"type": "repository.pushed", "repository": r.url, "refs": [
        {"ref": "refs/heads/fix/type-error", "old": ZERO, "new": r.git("rev-parse", "HEAD", cwd=work).stdout.strip(),
         "created": True}]}]
    r.git("fetch", "--quiet", "origin", cwd=work)
    assert TOKEN not in out.stderr + out.stdout + json.dumps(r.events)


def test_protocol_v2_fetch_forwards_the_git_protocol_header(rig: Any) -> None:
    r = rig()
    work = r.clone()
    r.upstream.seen.clear()
    r.git("-c", "protocol.version=2", "fetch", "--quiet", "origin", cwd=work)
    assert "version=2" in {s["git_protocol"] for s in r.upstream.seen}


def test_a_large_push_with_a_chunked_body_works(rig: Any) -> None:
    """A body larger than http.postBuffer goes chunked, after git's probe request with an empty command list."""
    r = rig()
    work = r.clone()
    (work / "big.bin").write_bytes(os.urandom(300_000))
    r.git("add", "big.bin", cwd=work)
    r.git("commit", "--quiet", "-m", "big", cwd=work)
    r.git("push", "origin", "HEAD:refs/heads/big", cwd=work, config=("http.postBuffer=1024",))
    assert "refs/heads/big" in r.heads()
    assert [e["refs"][0]["ref"] for e in r.events] == ["refs/heads/big"]


def test_without_a_token_public_clone_works_and_no_authorization_is_sent(rig: Any) -> None:
    r = rig(token=None)
    r.clone()
    assert {s["authorization"] for s in r.upstream.seen} == {None}


def test_a_refused_token_gives_a_bob_os_message(rig: Any) -> None:
    r = rig(token="wrong-token-value", require_token=TOKEN)
    out = r.git("clone", r.url, str(r.tmp / "x"), check=False)
    assert out.returncode != 0
    assert "remote: Bob OS: the git host refused the credentials (HTTP 401)" in out.stderr
    assert "wrong-token-value" not in out.stderr


# -------------------------------------------------------------------------- the push rule


def test_branches_refuses_the_start_branch_deletes_and_tags_with_a_message_git_prints(rig: Any) -> None:
    r = rig(push="branches")
    work = r.clone()
    r.commit(work)
    before = r.heads()
    out = r.git("push", "origin", "HEAD:main", cwd=work, check=False)
    assert out.returncode != 0
    assert "remote: Bob OS: this session cannot push to main, the branch it started from." in out.stderr
    assert "[remote rejected] HEAD -> main (Bob OS: this session cannot push to main" in out.stderr
    out = r.git("push", "origin", ":dev", cwd=work, check=False)
    assert "Bob OS: this session cannot delete a branch (dev)." in out.stderr and out.returncode != 0
    r.git("tag", "v2", cwd=work)
    out = r.git("push", "origin", "v2", cwd=work, check=False)
    assert "Bob OS: this session can push branches only, not the tag v2." in out.stderr and out.returncode != 0
    assert r.heads() == before
    assert [e["type"] for e in r.events] == ["repository.push_refused"] * 3
    assert r.events[0]["refs"][0]["ref"] == "refs/heads/main" and r.events[0]["reason"].startswith("Bob OS:")
    # A push that has one refused ref is refused as a whole.
    out = r.git("push", "origin", "HEAD:main", "HEAD:feature", cwd=work, check=False)
    assert "refused with another ref update" in out.stderr and "feature" not in r.heads()


def test_branches_protects_the_ref_the_session_started_from(rig: Any) -> None:
    r = rig(push="branches", ref="dev")
    work = r.clone()
    r.commit(work)
    assert "cannot push to dev" in r.git("push", "origin", "HEAD:dev", cwd=work, check=False).stderr
    r.git("push", "origin", "HEAD:main", cwd=work)  # main is not the start branch of this session


def test_session_allows_only_the_session_branch(rig: Any) -> None:
    r = rig(push="session")
    work = r.clone()
    r.commit(work)
    out = r.git("push", "origin", "HEAD:feature", cwd=work, check=False)
    assert "Bob OS: this session can push only its own branch bobos/abc12345, not feature." in out.stderr
    r.git("push", "origin", "HEAD:bobos/abc12345", cwd=work)
    out = r.git("push", "origin", ":bobos/abc12345", cwd=work, check=False)
    assert "cannot delete a branch" in out.stderr


def test_all_allows_what_the_token_permits(rig: Any) -> None:
    r = rig(push="all")
    work = r.clone()
    r.commit(work)
    r.git("push", "origin", "HEAD:main", cwd=work)
    r.git("push", "origin", ":dev", cwd=work)
    r.git("tag", "v2", cwd=work)
    r.git("push", "origin", "v2", cwd=work)
    heads = r.heads()
    assert "refs/tags/v2" in heads and "refs/heads/dev" not in heads
    assert [e["type"] for e in r.events] == ["repository.pushed"] * 3


def test_off_refuses_every_push_before_the_pack_is_sent(rig: Any) -> None:
    r = rig(push="off")
    work = r.clone()
    r.commit(work)
    r.upstream.seen.clear()
    out = r.git("push", "origin", "HEAD:feature", cwd=work, check=False)
    assert out.returncode != 0 and "remote: Bob OS: this session is read-only. It cannot push." in out.stderr
    assert not any("receive-pack" in s["path"] for s in r.upstream.seen)
    assert r.events == [{"type": "repository.push_refused", "repository": r.url, "refs": [],
                         "reason": "Bob OS: this session is read-only. It cannot push."}]


@pytest.mark.parametrize("rule,ref,deleting,allowed", [
    ("branches", "refs/heads/feature", False, True),
    ("branches", "refs/heads/main", False, False),
    ("branches", "refs/heads/feature", True, False),
    ("branches", "refs/tags/v1", False, False),
    ("branches", "refs/notes/commits", False, False),
    ("session", "refs/heads/bobos/abc12345", False, True),
    ("session", "refs/heads/feature", False, False),
    ("session", "refs/heads/bobos/abc12345", True, False),
    ("all", "refs/heads/main", True, True),
    ("all", "refs/tags/v1", False, True),
    ("off", "refs/heads/feature", False, False),
])
def test_push_rule_matrix(rule: str, ref: str, deleting: bool, allowed: bool) -> None:
    proxy = Proxy({"url": "https://github.com/acme/app", "push": rule, "session_branch": "bobos/abc12345"}, None, "")
    proxy._start = "main"  # what the ref advertisement would say
    reason = proxy.refusal(ref, deleting)
    assert (reason is None) is allowed
    assert reason is None or reason.startswith("Bob OS: ")


def test_an_unknown_start_branch_refuses_the_push(rig: Any) -> None:
    r = rig(push="branches", addresses={})  # no address for the git host: the ref list cannot be read
    assert r.proxy.refusal("refs/heads/feature", False).startswith("Bob OS: the push was refused because the start branch is not known")


# --------------------------------------------------------------------- the receive-pack body


def command_list(*commands: str, caps: str = "report-status side-band-64k") -> bytes:
    lines = [pkt(f"{commands[0]}\0{caps}\n".encode())] + [pkt(f"{c}\n".encode()) for c in commands[1:]]
    return b"".join(lines) + FLUSH


def test_parse_commands_reads_the_list_and_keeps_the_raw_bytes() -> None:
    new = "1" * 40
    data = pkt(b"shallow " + b"2" * 40 + b"\n") + command_list(f"{ZERO} {new} refs/heads/a", f"{new} {ZERO} refs/heads/b")
    pack = b"PACK...."
    reader = Reader(iter([data[:3], data[3:11], data[11:] + pack]))
    raw, commands, caps = parse_commands(reader)
    assert raw == data and b"".join(reader.rest()) == pack
    assert commands == [{"old": ZERO, "new": new, "ref": "refs/heads/a"}, {"old": new, "new": ZERO, "ref": "refs/heads/b"}]
    assert caps == {"report-status", "side-band-64k"}
    assert parse_commands(Reader(iter([FLUSH])))[1] == []  # git's probe request


@pytest.mark.parametrize("body", [b"zzzz", b"0009abc", pkt(b"not a command\n") + FLUSH, b"0003", b"00"])
def test_parse_commands_refuses_what_is_not_a_command_list(body: bytes) -> None:
    with pytest.raises(ValueError):
        parse_commands(Reader(iter([body])))


def test_parse_commands_refuses_signed_pushes_and_overlong_lists(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(gitproxy.ProxyError):
        parse_commands(Reader(iter([pkt(b"push-cert\0report-status\n") + FLUSH])))
    monkeypatch.setattr(gitproxy, "MAX_COMMAND_BYTES", 100)
    many = command_list(*[f"{ZERO} {'1' * 40} refs/heads/b{i}" for i in range(5)])
    with pytest.raises(ValueError, match="too many"):
        parse_commands(Reader(iter([many])))


@pytest.mark.parametrize("encoding", ["", "gzip"])
def test_a_chunked_or_gzip_receive_pack_body_is_checked_before_anything_is_forwarded(rig: Any, encoding: str) -> None:
    r = rig(push="branches")
    body = command_list(f"{ZERO} {'1' * 40} refs/heads/main") + b"PACK" + os.urandom(2000)
    if encoding:
        body = gzip.compress(body)

    def chunks() -> Iterator[bytes]:
        for i in range(0, len(body), 333):
            yield body[i:i + 333]

    r.upstream.seen.clear()
    headers = {"Content-Type": "application/x-git-receive-pack-request", "Transfer-Encoding": "chunked"}
    if encoding:
        headers["Content-Encoding"] = encoding
    conn = http.client.HTTPConnection("127.0.0.1", r.pport, timeout=30)
    conn.request("POST", f"/127.0.0.1:{r.uport}/acme/app.git/git-receive-pack", body=chunks(), headers=headers,
                 encode_chunked=True)
    response = conn.getresponse()
    data = response.read()
    assert response.status == 200 and response.getheader("Content-Type") == "application/x-git-receive-pack-result"
    assert b"\x02Bob OS: this session cannot push to main" in data
    assert b"ng refs/heads/main Bob OS:" in data
    assert not any("receive-pack" in s["path"] for s in r.upstream.seen)


def test_report_parser_reads_split_sideband_reports() -> None:
    inner = pkt(b"unpack ok\n") + pkt(b"ok refs/heads/a\n") + pkt(b"ng refs/heads/b no\n") + FLUSH
    stream = pkt(b"\x02progress\n") + pkt(b"\x01" + inner[:7]) + pkt(b"\x01" + inner[7:]) + FLUSH
    parser = ReportParser(sideband=True)
    for i in range(0, len(stream), 5):
        parser.feed(stream[i:i + 5])
    assert parser.unpack_ok and parser.ok == {"refs/heads/a"} and not parser.broken
    plain = ReportParser(sideband=False)
    plain.feed(inner)
    assert plain.ok == {"refs/heads/a"}


# ------------------------------------------------------------------------------- routes


@pytest.mark.parametrize("method,path", [
    ("GET", "/{up}/acme/other/info/refs?service=git-upload-pack"),
    ("GET", "/{up}/acme/app-other/info/refs?service=git-upload-pack"),
    ("GET", "/{up}/acme/app/../other/info/refs?service=git-upload-pack"),
    ("GET", "/{up}/acme/app/info/refs?service=git-upload-archive"),
    ("GET", "/{up}/acme/app/info/refs"),
    ("GET", "/{up}/acme/app/objects/info/packs"),
    ("GET", "/{up}/acme/app/HEAD"),
    ("POST", "/{up}/acme/app/info/refs?service=git-upload-pack"),
    ("GET", "/{up}/acme/app/git-upload-pack"),
    ("PUT", "/{up}/acme/app/git-receive-pack"),
    ("DELETE", "/{up}/acme/app/info/refs?service=git-upload-pack"),
    ("GET", "/elsewhere.example/acme/app/info/refs?service=git-upload-pack"),
    ("GET", "http://elsewhere.example/{up}/acme/app/info/refs?service=git-upload-pack"),
    ("GET", "/api/repos"),
    ("DELETE", "/api/pulls/1"),
    ("POST", "/api/pulls/1"),
])
def test_everything_but_the_session_repository_is_403(rig: Any, method: str, path: str) -> None:
    r = rig()
    r.upstream.seen.clear()
    response = r.raw(method, path.format(up=f"127.0.0.1:{r.uport}"))
    response.read()
    assert response.status == 403
    assert r.upstream.seen == []


def test_both_url_forms_reach_the_repository(rig: Any) -> None:
    r = rig()
    for path in ("acme/app", "acme/app.git"):
        response = r.raw("GET", f"/127.0.0.1:{r.uport}/{path}/info/refs?service=git-upload-pack")
        assert response.status == 200 and b"refs/heads/main" in response.read()


def test_a_redirect_is_not_followed(rig: Any) -> None:
    r = rig(path="moved/app")
    r.upstream.seen.clear()
    response = r.raw("GET", f"/127.0.0.1:{r.uport}/moved/app/info/refs?service=git-upload-pack")
    text = response.read().decode()
    assert response.status == 502 and "does not follow redirects" in text and "elsewhere.example" in text
    assert len(r.upstream.seen) == 1  # nothing went to the other host


def test_only_the_pinned_addresses_are_used(rig: Any) -> None:
    r = rig(addresses={"127.0.0.1": ["127.0.0.1"]})
    r.clone()
    r2 = rig(addresses={"other.example": ["127.0.0.1"]})
    response = r2.raw("GET", f"/127.0.0.1:{r2.uport}/acme/app/info/refs?service=git-upload-pack")
    assert response.status == 502 and "did not resolve to a public address" in response.read().decode()


# -------------------------------------------------------------------------- pull requests


def post(r: Rig, value: Any) -> tuple[int, Any]:
    response = r.raw("POST", "/api/pulls", json.dumps(value).encode(), {"Content-Type": "application/json"})
    return response.status, json.loads(response.read())


def test_pull_request_create_list_and_view(rig: Any) -> None:
    r = rig()
    status, made = post(r, {"title": "Fix", "head": "fix/x", "body": "Text", "draft": True, "maintainer_can_modify": False})
    assert status == 201 and made["number"] == 1
    assert r.upstream.pulls == [{"title": "Fix", "head": "fix/x", "base": "main", "body": "Text", "draft": True}]
    assert [s["authorization"] for s in r.upstream.seen if s["path"].endswith("/pulls")] == [f"Bearer {TOKEN}"]
    assert r.events[-1] == {"type": "repository.pull_request", "repository": r.url, "number": 1,
                            "url": "https://ghe.test/acme/app/pull/1", "title": "Fix", "head": "fix/x", "base": "main"}
    listed = r.raw("GET", "/api/pulls?state=open")
    assert listed.status == 200 and json.loads(listed.read())[0]["number"] == 1
    viewed = r.raw("GET", "/api/pulls/1")
    assert viewed.status == 200 and json.loads(viewed.read())["title"] == "Fix"
    info = json.loads(r.raw("GET", "/api/info").read())
    assert info == {"repository": r.url, "push": "branches", "session_branch": "bobos/abc12345",
                    "start_branch": "main", "pull_requests": True}


@pytest.mark.parametrize("rule,head,message", [
    ("branches", "main", "cannot open a pull request from main"),
    ("branches", "someone:fix/x", "must be a branch of this repository"),
    ("session", "fix/x", "can push only its own branch"),
    ("off", "fix/x", "read-only"),
])
def test_pull_request_head_follows_the_push_rule(rig: Any, rule: str, head: str, message: str) -> None:
    r = rig(push=rule)
    status, answer = post(r, {"title": "T", "head": head, "base": "main"})
    assert status == 403 and message in answer["message"] and answer["message"].startswith("Bob OS:")
    assert r.upstream.pulls == [] and r.events == []


def test_pull_request_with_the_owner_prefix_and_a_free_base(rig: Any) -> None:
    r = rig(push="session")
    status, _ = post(r, {"title": "T", "head": "acme:bobos/abc12345", "base": "dev"})
    assert status == 201 and r.upstream.pulls[0]["head"] == "bobos/abc12345" and r.upstream.pulls[0]["base"] == "dev"


def test_pull_requests_on_another_git_host_say_github_only(rig: Any) -> None:
    r = rig(github=False)
    status, answer = post(r, {"title": "T", "head": "fix/x"})
    assert status == 404 and "only for repositories on GitHub" in answer["message"]
    assert json.loads(r.raw("GET", "/api/info").read())["pull_requests"] is False


def test_github_com_uses_the_api_host() -> None:
    proxy = Proxy({"url": "https://github.com/acme/app.git"}, None, "")
    assert proxy.api_base() == ("api.github.com", 443, "/repos/acme/app")
    assert Proxy({"url": "https://github.com/group/sub/app"}, None, "").api_base() is None


# ---------------------------------------------------------------------------- the process


def test_the_process_prints_ready_and_events_and_never_the_token(tmp_path: Path) -> None:
    repository(tmp_path / "srv")
    upstream = Upstream(("127.0.0.1", 0), str(tmp_path / "srv"))
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    port = upstream.server_address[1]
    config = {"url": f"https://127.0.0.1:{port}/acme/app", "push": "off", "session_branch": "bobos/x", "port": 0}
    env = {**os.environ, "GIT_TOKEN": TOKEN, "BOBOS_TEST_INSECURE_GIT": "1"}
    process = subprocess.Popen([sys.executable, "-I", "-m", "bobos_sandbox.gitproxy", json.dumps(config)], env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        ready = json.loads(process.stdout.readline())
        assert ready["type"] == "ready"
        conn = http.client.HTTPConnection("127.0.0.1", ready["port"], timeout=30)
        conn.request("GET", f"/127.0.0.1:{port}/acme/app/info/refs?service=git-upload-pack")
        assert conn.getresponse().read().count(b"refs/heads/") >= 2
        conn = http.client.HTTPConnection("127.0.0.1", ready["port"], timeout=30)
        conn.request("GET", f"/127.0.0.1:{port}/acme/app/info/refs?service=git-receive-pack")
        response = conn.getresponse()
        assert response.status == 403 and TOKEN not in response.read().decode()
        assert upstream.seen[0]["authorization"] == basic(TOKEN)
        event = json.loads(process.stdout.readline())
        assert event["type"] == "repository.push_refused"
    finally:
        process.terminate()
        out, err = process.communicate(timeout=10)
        upstream.shutdown()
        upstream.server_close()
    assert process.returncode == 0
    assert TOKEN not in out + err


def test_https_upstream_needs_no_flag_and_plain_http_needs_the_test_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    secure = Proxy({"url": "https://github.com/acme/app"}, None, "")
    assert isinstance(secure.connection("github.com", 443), http.client.HTTPSConnection)
    with pytest.raises(ValueError):
        Proxy({"url": "http://github.com/acme/app"}, None, "")
    with pytest.raises(ValueError):
        Proxy({"url": "https://user:pw@github.com/acme/app"}, None, "")
    with pytest.raises(ValueError):
        Proxy({"url": "https://github.com/acme/app", "push": "some"}, None, "")


# ------------------------------------------------- the proxy and the git host read the same push


EMPTY_PACK = b"PACK\x00\x00\x00\x02\x00\x00\x00\x00" + bytes.fromhex("029d08823bd8a8eab510ad6ac75c823cfd3ed31e")


def raw_push(r: Rig, *lines: bytes) -> bytes:
    """A hand-built receive-pack request: these pkt-lines, a flush, an empty pack."""
    body = b"".join(pkt(line) for line in lines) + FLUSH + EMPTY_PACK
    response = r.raw("POST", f"/127.0.0.1:{r.uport}/acme/app.git/git-receive-pack", body,
                     {"Content-Type": "application/x-git-receive-pack-request"})
    return response.read()


@pytest.mark.parametrize("rule", ["branches", "session"])
def test_a_nul_in_a_later_ref_update_cannot_hide_the_start_branch(rig: Any, rule: str) -> None:
    """git's receive-pack reads every ref name up to the first NUL, so the proxy must too."""
    r = rig(push=rule)
    work = r.clone()
    r.commit(work)
    allowed = "bobos/abc12345" if rule == "session" else "feature"
    r.git("push", "origin", f"HEAD:refs/heads/{allowed}", cwd=work)
    new = r.git("rev-parse", "HEAD", cwd=work).stdout.strip()
    main = r.git("rev-parse", "origin/main", cwd=work).stdout.strip()
    before = r.heads()
    data = raw_push(r, f"{new} {new} refs/heads/{allowed}\0report-status\n".encode(),
                    f"{main} {new} refs/heads/main\0x\n".encode())
    assert b"ng refs/heads/main Bob OS:" in data
    assert r.heads() == before  # main did not move


def test_ref_names_are_judged_exactly_as_the_git_host_reads_them(rig: Any) -> None:
    new = "1" * 40
    first = parse_commands(Reader(iter([pkt(f"{ZERO} {new} refs/heads/a\0report-status side-band-64k\n".encode())
                                        + pkt(f"{ZERO} {new} refs/heads/b\0ignored\n".encode()) + FLUSH])))
    assert [c["ref"] for c in first[1]] == ["refs/heads/a", "refs/heads/b"] and first[2] == {"report-status", "side-band-64k"}
    for bad in (b"refs/heads/a\x01b", b"refs/heads/a b", b"refs/heads/a\x7f", b"refs/heads/\xff"):
        with pytest.raises(gitproxy.ProxyError) as error:
            parse_commands(Reader(iter([pkt(ZERO.encode() + b" " + new.encode() + b" " + bad + b"\n") + FLUSH])))
        assert error.value.message.startswith("Bob OS:")
    # A delimiter or response-end packet inside the command list is refused, not taken as its end.
    for special in (b"0001", b"0002"):
        with pytest.raises(ValueError):
            parse_commands(Reader(iter([pkt(f"{ZERO} {new} refs/heads/a\n".encode()) + special
                                        + pkt(f"{ZERO} {new} refs/heads/main\n".encode()) + FLUSH])))
    # Through the proxy: a control character in a ref refuses the whole push.
    r = rig()
    response = r.raw("POST", f"/127.0.0.1:{r.uport}/acme/app.git/git-receive-pack",
                     pkt(f"{ZERO} {new} refs/heads/a\x01\0report-status\n".encode()) + FLUSH,
                     {"Content-Type": "application/x-git-receive-pack-request"})
    assert response.status == 403 and response.read().decode().startswith("Bob OS:")
    assert not any("receive-pack" in s["path"] for s in r.upstream.seen)
