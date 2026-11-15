"""The git proxy of one turn: the session repository's git traffic, with the git token, outside the sandbox.

The sandbox never holds `GIT_TOKEN`. For a firewalled turn of a session with a repository, the
manager runs this module in a helper container `<turn>-git` that joins the turn's network
namespace (not its process namespace), as uid 64000, with no capabilities, no volumes and a
read-only root. The token comes in its env file. It listens on 127.0.0.1:7801 in that namespace:

    python -I -m bobos_sandbox.gitproxy '{"url": "https://github.com/acme/app", "push": "branches",
        "ref": "main", "session_branch": "bobos/1a2b3c4d", "addresses": {"github.com": ["140.82.112.3"]}}'

In the turn, `~/.gitconfig` rewrites the repository URL to the proxy
(`url."http://127.0.0.1:7801/github.com/acme/app".insteadOf = https://github.com/acme/app`),
so Bob's plain `git fetch`, `git pull` and `git push` work, and so do the runtime's own clone and push.

What the proxy serves (everything else is 403):

| Request | Upstream |
|---|---|
| `GET /<host>/<repo>[.git]/info/refs?service=git-upload-pack` or `git-receive-pack` | the same on `https://<host>/<repo>` |
| `POST /<host>/<repo>[.git]/git-upload-pack` and `git-receive-pack` | the same |
| `GET /api/info` | none: the repository, the push rule, the start branch, whether pull requests work |
| `GET /api/pulls`, `GET /api/pulls/<n>`, `POST /api/pulls` | the GitHub API of the repository (github.com or GitHub Enterprise) |

It adds `Authorization` upstream (Basic `<GIT_USERNAME>:<GIT_TOKEN>` for git, Bearer for the API),
only to the session repository's host (and `api.github.com` for github.com), over HTTPS with
certificate checks, to the addresses the firewall allows (`addresses`, resolved when the turn
started). It follows no redirect, never puts the token in a response, an event or a log, and
without a token it forwards without `Authorization`.

The push rule (`push`): `branches` (branches only, no deletes, never the start branch), `session`
(only the session branch, no delete), `all` (what the token permits), `off` (no push). The proxy
reads the command list at the start of a receive-pack body before it forwards anything. A refused
push gets a receive-pack report: git prints `remote: Bob OS: ...` and `! [remote rejected]`.

On stdout, one JSON line per event: `ready`, then `repository.pushed`, `repository.push_refused`
and `repository.pull_request`, each only after the git host confirmed what it says. The start
branch is `ref` when that is a branch, else the remote default branch, from the `symref=HEAD:`
capability of the upstream ref advertisement.

Test only: with `BOBOS_TEST_INSECURE_GIT=1` in its environment, the proxy speaks plain HTTP to the
upstream (a local test server). Standard library only.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import re
import signal
import socket
import ssl
import sys
import threading
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Set, Tuple
from urllib.parse import urlsplit

LISTEN = "127.0.0.1"
PORT = 7801
UID = 64000
RULES = ("branches", "session", "all", "off")
INSECURE_ENV = "BOBOS_TEST_INSECURE_GIT"
GIT_ROUTES = ("/info/refs", "/git-upload-pack", "/git-receive-pack")
CHUNK = 65536
TIMEOUT = 300
# The command list of one push, at most; a longer one is refused.
MAX_COMMAND_BYTES = 4 * 1024 * 1024
MAX_API_BODY = 1024 * 1024
_PKT_LENGTH = re.compile(rb"^[0-9a-f]{4}$")
_OID = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_PULL = re.compile(r"^/pulls/([0-9]{1,10})$")
# Request headers that go upstream as the client sent them. Everything else (Authorization,
# Cookie, Host, proxy headers) is dropped.
_FORWARD = ("Content-Type", "Accept", "Git-Protocol", "User-Agent")
# Response headers that come back to the client.
_BACK = ("Content-Type", "Cache-Control", "Expires", "Pragma")


class ProxyError(Exception):
    """A request the proxy answers itself, with a message that starts with `Bob OS:`."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def is_zero(oid: str) -> bool:
    return set(oid) == {"0"}


def pkt(data: bytes) -> bytes:
    return b"%04x" % (len(data) + 4) + data


FLUSH = b"0000"


class Reader:
    """Reads exact amounts from an iterator of byte chunks; `rest()` yields what is left."""

    def __init__(self, chunks: Iterator[bytes]) -> None:
        self._chunks = chunks
        self._buffer = b""

    def read(self, size: int) -> bytes:
        while len(self._buffer) < size:
            chunk = next(self._chunks, None)
            if chunk is None:
                break
            self._buffer += chunk
        data, self._buffer = self._buffer[:size], self._buffer[size:]
        return data

    def rest(self) -> Iterator[bytes]:
        if self._buffer:
            data, self._buffer = self._buffer, b""
            yield data
        yield from self._chunks


def read_pkt(reader: Reader) -> Tuple[bytes, Optional[bytes]]:
    """One pkt-line: (its raw bytes, its payload), payload None for a flush, delimiter or end packet.

    A caller that needs to tell them apart looks at the raw bytes."""
    head = reader.read(4)
    if not _PKT_LENGTH.match(head):
        raise ValueError("The request body is not a git pkt-line stream")
    size = int(head, 16)
    if size < 4:
        if size == 3:
            raise ValueError("Invalid pkt-line length")
        return head, None
    payload = reader.read(size - 4)
    if len(payload) != size - 4:
        raise ValueError("The request body ends inside a pkt-line")
    return head + payload, payload


def parse_commands(reader: Reader) -> Tuple[bytes, List[Dict[str, str]], Set[str]]:
    """The command list at the start of a receive-pack body: (its raw bytes, the commands, the capabilities).

    It reads each line as git's receive-pack does (`read_head_info`): the trailing newline is
    removed, then the line ends at its first NUL, on every line; only the first line's text after
    the NUL is the capabilities. A ref name that git could read differently (a control character,
    a space, DEL, not UTF-8) refuses the push, and only a flush packet ends the list.
    `shallow` lines are kept in the raw bytes and skipped. A signed push (`push-cert`) is refused.
    """
    raw = bytearray()
    commands: List[Dict[str, str]] = []
    caps: Set[str] = set()
    while True:
        chunk, payload = read_pkt(reader)
        raw += chunk
        if len(raw) > MAX_COMMAND_BYTES:
            raise ValueError("The push has too many ref updates")
        if payload is None:
            if chunk != FLUSH:
                raise ValueError("A delimiter packet inside the push's command list")
            return bytes(raw), commands, caps
        line = payload[:-1] if payload.endswith(b"\n") else payload
        line, nul, listed = line.partition(b"\0")
        if line.startswith(b"shallow "):
            continue
        if line.startswith(b"push-cert"):
            raise ProxyError(403, "Bob OS: signed pushes (git push --signed) are not supported.")
        if nul and not commands:
            caps = set(listed.decode("utf-8", "replace").split())
        parts = line.split(b" ", 2)
        if len(parts) != 3 or not _OID.match(parts[0].decode("ascii", "replace")) \
                or not _OID.match(parts[1].decode("ascii", "replace")):
            raise ValueError("Invalid ref update in the push")
        ref = parts[2]
        try:
            name = ref.decode("utf-8")
        except UnicodeDecodeError:
            name = ""
        if not name or any(b <= 0x20 or b == 0x7F for b in ref):
            raise ProxyError(403, "Bob OS: the push names a ref with a control character, a space or bytes that "
                                  "are not UTF-8; it was refused.")
        commands.append({"old": parts[0].decode(), "new": parts[1].decode(), "ref": name})


def pkt_lines(data: bytes) -> Tuple[List[Optional[bytes]], bytes]:
    """Complete pkt-lines in `data` (None for flush), and the incomplete rest."""
    lines: List[Optional[bytes]] = []
    while len(data) >= 4:
        if not _PKT_LENGTH.match(data[:4]):
            raise ValueError("Not a pkt-line stream")
        size = int(data[:4], 16)
        if size < 4:
            lines.append(None)
            data = data[4:]
            continue
        if len(data) < size:
            break
        lines.append(data[4:size])
        data = data[size:]
    return lines, data


class ReportParser:
    """Reads the git host's receive-pack report while it streams to the client."""

    def __init__(self, sideband: bool) -> None:
        self.sideband = sideband
        self._outer = b""
        self._inner = b""
        self.unpack_ok = False
        self.ok: Set[str] = set()
        self.broken = False

    def feed(self, data: bytes) -> None:
        if self.broken:
            return
        try:
            if self.sideband:
                lines, self._outer = pkt_lines(self._outer + data)
                for line in lines:
                    if line and line[:1] == b"\x01":
                        self._inner += line[1:]
                self._report(self._inner)
            else:
                self._inner += data
                self._report(self._inner)
        except ValueError:
            self.broken = True

    def _report(self, data: bytes) -> None:
        lines, rest = pkt_lines(data)
        self._inner = rest
        for line in lines:
            if line is None:
                continue
            text = line.decode("utf-8", "replace").rstrip("\n")
            if text == "unpack ok":
                self.unpack_ok = True
            elif text.startswith("ok "):
                self.ok.add(text[3:])


def gunzip(chunks: Iterable[bytes]) -> Iterator[bytes]:
    """A gzip body, decoded as a stream, in pieces of at most CHUNK bytes."""
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    for chunk in chunks:
        data = chunk
        while data:
            out = decoder.decompress(data, CHUNK)
            if out:
                yield out
            data = decoder.unconsumed_tail
    tail = decoder.flush()
    if tail:
        yield tail


class Proxy:
    """The settings of one turn and what the proxy learned: the start branch, the API."""

    def __init__(self, config: Dict[str, Any], token: Optional[str], username: str, insecure: bool = False,
                 emit: Optional[Callable[[Dict[str, Any]], None]] = None) -> None:
        url = str(config["url"]).strip()
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
            raise ValueError("url must be an https URL without credentials")
        rule = config.get("push") or "branches"
        if rule not in RULES:
            raise ValueError(f"push must be one of {', '.join(RULES)}")
        self.url = url
        self.netloc = parts.netloc
        self.host = parts.hostname
        self.port = parts.port or 443
        self.upstream_path = parts.path.rstrip("/")
        base = self.upstream_path
        self.base = base[:-4] if base.endswith(".git") else base
        self.push = rule
        self.ref = config.get("ref") or None
        self.session_branch = config.get("session_branch") or ""
        # None: resolve names normally (tests). A dict: only these addresses, as the firewall allows.
        addresses = config.get("addresses")
        self.addresses: Optional[Dict[str, List[str]]] = (
            {str(k): [str(a) for a in v] for k, v in addresses.items()} if isinstance(addresses, dict) else None
        )
        if token and not re.fullmatch(r"[\x21-\x7e]+", token):
            raise ValueError("GIT_TOKEN must be printable ASCII without spaces")
        self.token = token
        self.username = username or "x-access-token"
        self.insecure = insecure
        self._tls = ssl.create_default_context()
        self._emit = emit or self.print_event
        self._lock = threading.Lock()
        self._out = threading.Lock()
        self._start: Any = ...
        self._pulls: Any = ...
        segments = [s for s in self.base.split("/") if s]
        self.owner, self.repo = (segments[0], segments[1]) if len(segments) == 2 else ("", "")

    # ----------------------------------------------------------------- events

    def print_event(self, event: Dict[str, Any]) -> None:
        with self._out:
            sys.stdout.write(json.dumps(event, separators=(",", ":")) + "\n")
            sys.stdout.flush()

    def emit(self, kind: str, **data: Any) -> None:
        self._emit({"type": kind, "repository": self.url, **data})

    # --------------------------------------------------------------- upstream

    def connection(self, host: str, port: int) -> http.client.HTTPConnection:
        if self.insecure:
            conn: http.client.HTTPConnection = http.client.HTTPConnection(host, port, timeout=TIMEOUT)
        else:
            conn = http.client.HTTPSConnection(host, port, timeout=TIMEOUT, context=self._tls)
        if self.addresses is not None:
            pinned = self.addresses.get(host) or []
            if not pinned:
                raise ProxyError(502, f"Bob OS: {host} did not resolve to a public address when the turn started.")

            def create(address: Tuple[str, int], timeout: Any = None, source: Any = None) -> socket.socket:
                error: Optional[OSError] = None
                for ip in pinned:
                    try:
                        return socket.create_connection((ip, address[1]), timeout)
                    except OSError as failure:
                        error = failure
                raise error or OSError("no address")

            conn._create_connection = create  # type: ignore[attr-defined]
        return conn

    def request(self, method: str, host: str, port: int, path: str, headers: Dict[str, str],
                body: Optional[Iterable[bytes]] = None, length: Optional[int] = None,
                auth: str = "basic") -> Tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
        """Send one request upstream, the body as it comes (chunked when its length is unknown)."""
        conn = self.connection(host, port)
        conn.putrequest(method, path, skip_accept_encoding=True)
        for key, value in headers.items():
            conn.putheader(key, value)
        conn.putheader("Accept-Encoding", "identity")
        if self.token:
            if auth == "bearer":
                conn.putheader("Authorization", f"Bearer {self.token}")
            else:
                pair = base64.b64encode(f"{self.username}:{self.token}".encode()).decode()
                conn.putheader("Authorization", f"Basic {pair}")
        chunked = body is not None and length is None
        if body is not None:
            conn.putheader(*(("Transfer-Encoding", "chunked") if chunked else ("Content-Length", str(length))))
        conn.endheaders()
        if body is not None:
            for chunk in body:
                if chunk:
                    conn.send(b"%x\r\n%s\r\n" % (len(chunk), chunk) if chunked else chunk)
            if chunked:
                conn.send(b"0\r\n\r\n")
        response = conn.getresponse()
        return conn, response

    def advertised_refs(self) -> Tuple[Set[str], Optional[str]]:
        """The upstream branches and tags, and what HEAD points to (protocol v0 ref advertisement)."""
        conn, response = self.request("GET", self.host, self.port,
                                      f"{self.upstream_path}/info/refs?service=git-upload-pack",
                                      {"User-Agent": "git/2-bobos-gitproxy"})
        try:
            if response.status != 200:
                raise ProxyError(502, f"Bob OS: the git host answered HTTP {response.status} to the ref list.")
            data = response.read(64 * 1024 * 1024)
        finally:
            conn.close()
        lines, _ = pkt_lines(data)
        refs: Set[str] = set()
        head: Optional[str] = None
        for line in lines:
            if not line or line.startswith(b"#"):
                continue
            text, _, caps = line.rstrip(b"\n").partition(b"\0")
            for cap in caps.decode("utf-8", "replace").split():
                if cap.startswith("symref=HEAD:"):
                    head = cap[len("symref=HEAD:"):]
            parts = text.decode("utf-8", "replace").split(" ", 1)
            if len(parts) == 2 and parts[1].startswith("refs/") and not is_zero(parts[0]):
                refs.add(parts[1])
        return refs, head

    def start_branch(self) -> Optional[str]:
        """`ref` when the git host has it as a branch, else the remote default branch.

        None for an empty repository without `ref`: then no branch is the start branch."""
        with self._lock:
            if self._start is ...:
                refs, head = self.advertised_refs()
                if self.ref and f"refs/heads/{self.ref}" in refs:
                    start: Optional[str] = self.ref
                elif head and head.startswith("refs/heads/"):
                    start = head[len("refs/heads/"):]
                elif not refs:
                    start = self.ref
                else:
                    raise ProxyError(502, "Bob OS: the git host did not say which branch is its default branch.")
                self._start = start
            return self._start

    def api_base(self) -> Optional[Tuple[str, int, str]]:
        """(host, port, path) of the repository in the GitHub API, or None for another git host."""
        with self._lock:
            if self._pulls is ...:
                self._pulls = self._find_api()
            return self._pulls

    def _find_api(self) -> Optional[Tuple[str, int, str]]:
        if not self.owner:
            return None
        if self.host == "github.com":
            return "api.github.com", 443, f"/repos/{self.owner}/{self.repo}"
        # GitHub Enterprise Server answers /api/v3/meta with its version.
        try:
            conn, response = self.request("GET", self.host, self.port, "/api/v3/meta",
                                          {"Accept": "application/vnd.github+json", "User-Agent": "bobos-gitproxy"},
                                          auth="bearer")
            try:
                meta = json.loads(response.read(MAX_API_BODY)) if response.status == 200 else None
            finally:
                conn.close()
        except (OSError, ValueError, http.client.HTTPException, ProxyError):
            return None
        if isinstance(meta, dict) and "installed_version" in meta:
            return self.host, self.port, f"/api/v3/repos/{self.owner}/{self.repo}"
        return None

    # ------------------------------------------------------------- push rule

    def refusal(self, ref: str, deleting: bool) -> Optional[str]:
        """Why the push rule refuses this ref update, or None when it allows it."""
        if self.push == "all":
            return None
        if self.push == "off":
            return "Bob OS: this session is read-only. It cannot push."
        if not ref.startswith("refs/heads/"):
            what = f"the tag {ref[len('refs/tags/'):]}" if ref.startswith("refs/tags/") else ref
            return f"Bob OS: this session can push branches only, not {what}."
        branch = ref[len("refs/heads/"):]
        if deleting:
            return f"Bob OS: this session cannot delete a branch ({branch})."
        if self.push == "session":
            if branch != self.session_branch:
                return f"Bob OS: this session can push only its own branch {self.session_branch}, not {branch}."
            return None
        try:
            start = self.start_branch()
        except ProxyError as error:
            return f"Bob OS: the push was refused because the start branch is not known ({error.message})."
        except (OSError, ValueError, http.client.HTTPException) as error:
            return f"Bob OS: the push was refused because the start branch is not known ({type(error).__name__})."
        if start is not None and branch == start:
            return f"Bob OS: this session cannot push to {start}, the branch it started from. Push to a different branch."
        return None

    def info(self) -> Dict[str, Any]:
        try:
            start = self.start_branch()
        except (ProxyError, OSError, ValueError, http.client.HTTPException):
            start = None
        return {"repository": self.url, "push": self.push, "session_branch": self.session_branch,
                "start_branch": start, "pull_requests": self.api_base() is not None}


def client_body(handler: BaseHTTPRequestHandler, limit: Optional[int] = None) -> Iterator[bytes]:
    """The request body, Content-Length or chunked, as it arrives (transfer coding removed)."""
    rfile = handler.rfile
    total = 0

    def count(size: int) -> None:
        nonlocal total
        total += size
        if limit is not None and total > limit:
            raise ProxyError(413, "Bob OS: the request body is too large.")

    if "chunked" in (handler.headers.get("Transfer-Encoding") or "").lower():
        while True:
            line = rfile.readline(1024)
            size_text = line.split(b";", 1)[0].strip()
            if not re.fullmatch(rb"[0-9a-fA-F]{1,8}", size_text):
                raise ValueError("Invalid chunked request body")
            size = int(size_text, 16)
            if size == 0:
                while rfile.readline(1024) not in (b"\r\n", b"\n", b""):
                    pass
                return
            count(size)
            left = size
            while left:
                data = rfile.read(min(left, CHUNK))
                if not data:
                    raise ValueError("The request body ended early")
                left -= len(data)
                yield data
            rfile.readline(1024)
    else:
        text = handler.headers.get("Content-Length") or "0"
        if not text.isdigit():
            raise ValueError("Invalid Content-Length")
        left = int(text)
        count(left)
        while left:
            data = rfile.read(min(left, CHUNK))
            if not data:
                raise ValueError("The request body ended early")
            left -= len(data)
            yield data


class Handler(BaseHTTPRequestHandler):
    server_version = "bobos-gitproxy"
    sys_version = ""
    timeout = TIMEOUT

    @property
    def proxy(self) -> Proxy:
        return self.server.proxy  # type: ignore[attr-defined]

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - no access log
        return

    def do_GET(self) -> None:
        self.route("GET")

    def do_POST(self) -> None:
        self.route("POST")

    def deny(self) -> None:
        self.text(403, "Bob OS: the git proxy serves only git and pull requests of the session repository.")

    do_HEAD = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = deny

    # --------------------------------------------------------------- answers

    def text(self, status: int, message: str) -> None:
        """A plain text answer: git prints each line of it as `remote: ...`."""
        body = (message.rstrip("\n") + "\n").encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def json(self, status: int, value: Any) -> None:
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def relay(self, conn: http.client.HTTPConnection, response: http.client.HTTPResponse,
              watch: Optional[Callable[[bytes], None]] = None) -> None:
        try:
            if 300 <= response.status < 400:
                where = urlsplit(response.getheader("Location") or "")
                raise ProxyError(502, "Bob OS: the git host answered with a redirect"
                                 + (f" to {where.netloc}{where.path}" if where.netloc else "")
                                 + ". Bob OS does not follow redirects; start a session with the repository's current URL.")
            if response.status == 401:
                raise ProxyError(403, "Bob OS: the git host refused the credentials (HTTP 401). The vault secret "
                                 "GIT_TOKEN is missing or cannot access this repository.")
            self.send_response(response.status)
            for name in _BACK:
                value = response.getheader(name)
                if value:
                    self.send_header(name, value)
            length = response.getheader("Content-Length")
            if length and length.isdigit():
                self.send_header("Content-Length", length)
            self.end_headers()
            while True:
                data = response.read1(CHUNK)
                if not data:
                    break
                if watch is not None:
                    watch(data)
                self.wfile.write(data)
                self.wfile.flush()
        finally:
            conn.close()

    # ---------------------------------------------------------------- routes

    def route(self, method: str) -> None:
        try:
            if not self.path.startswith("/"):
                return self.deny()
            target = urlsplit(self.path)
            if target.path.startswith("/api/"):
                return self.api(method, target.path[len("/api"):], target.query)
            rest = self.match(target.path)
            if rest == "/info/refs" and method == "GET":
                return self.info_refs(target.query)
            if rest == "/git-upload-pack" and method == "POST":
                return self.upload_pack()
            if rest == "/git-receive-pack" and method == "POST":
                return self.receive_pack()
            return self.deny()
        except ProxyError as error:
            self.text(error.status, error.message)
        except (ValueError, UnicodeDecodeError) as error:
            self.text(400, f"Bob OS: the git proxy could not read the request: {error}")
        except (OSError, http.client.HTTPException) as error:
            try:
                self.text(502, f"Bob OS: the git proxy could not reach the git host ({type(error).__name__}).")
            except OSError:
                pass

    def match(self, path: str) -> Optional[str]:
        """The git route after the session repository's path, or None for another path."""
        prefix = f"/{self.proxy.netloc}{self.proxy.base}"
        if not path.startswith(prefix):
            return None
        rest = path[len(prefix):]
        if rest.startswith(".git/"):
            rest = rest[len(".git"):]
        return rest if rest in GIT_ROUTES else None

    def forward_headers(self, *extra: str) -> Dict[str, str]:
        return {name: self.headers[name] for name in (*_FORWARD, *extra) if self.headers.get(name)}

    def info_refs(self, query: str) -> None:
        if query not in ("service=git-upload-pack", "service=git-receive-pack"):
            return self.deny()
        proxy = self.proxy
        if query.endswith("receive-pack") and proxy.push == "off":
            reason = proxy.refusal("", False) or ""
            proxy.emit("repository.push_refused", refs=[], reason=reason)
            raise ProxyError(403, reason)
        conn, response = proxy.request("GET", proxy.host, proxy.port, f"{proxy.upstream_path}/info/refs?{query}",
                                       self.forward_headers())
        self.relay(conn, response)

    def upload_pack(self) -> None:
        proxy = self.proxy
        length = self.headers.get("Content-Length")
        chunked = "chunked" in (self.headers.get("Transfer-Encoding") or "").lower()
        conn, response = proxy.request(
            "POST", proxy.host, proxy.port, f"{proxy.upstream_path}/git-upload-pack",
            self.forward_headers("Content-Encoding"), body=client_body(self),
            length=int(length) if length and length.isdigit() and not chunked else None,
        )
        self.relay(conn, response)

    def receive_pack(self) -> None:
        proxy = self.proxy
        encoding = (self.headers.get("Content-Encoding") or "").lower()
        if encoding not in ("", "identity", "gzip", "x-gzip"):
            raise ProxyError(415, f"Bob OS: the content encoding {encoding} is not supported.")
        chunks: Iterator[bytes] = client_body(self)
        length = self.headers.get("Content-Length")
        known = int(length) if length and length.isdigit() and "chunked" not in (self.headers.get("Transfer-Encoding") or "").lower() else None
        if encoding in ("gzip", "x-gzip"):
            chunks, known = gunzip(chunks), None
        reader = Reader(chunks)
        try:
            raw, commands, caps = parse_commands(reader)
        except ProxyError:
            for _ in reader.rest():
                pass
            raise
        refs = [{"ref": c["ref"], "old": c["old"], "new": c["new"], "created": is_zero(c["old"])} for c in commands]
        reasons = {c["ref"]: proxy.refusal(c["ref"], is_zero(c["new"])) for c in commands}
        refused = {ref: reason for ref, reason in reasons.items() if reason}
        if refused:
            for _ in reader.rest():  # read the pack the client still sends, then answer
                pass
            first = next(iter(refused.values()))
            proxy.emit("repository.push_refused", refs=refs, reason=first)
            return self.report(commands, refused, caps)

        def body() -> Iterator[bytes]:
            yield raw
            yield from reader.rest()

        headers = self.forward_headers()
        conn, response = proxy.request("POST", proxy.host, proxy.port, f"{proxy.upstream_path}/git-receive-pack",
                                       headers, body=body(), length=known)
        parser = ReportParser(sideband=bool(caps & {"side-band-64k", "side-band"}))
        self.relay(conn, response, watch=parser.feed)
        if commands and response.status == 200 and parser.unpack_ok and not parser.broken:
            pushed = [r for r in refs if r["ref"] in parser.ok]
            if pushed:
                proxy.emit("repository.pushed", refs=pushed)

    def report(self, commands: List[Dict[str, str]], refused: Dict[str, str], caps: Set[str]) -> None:
        """A receive-pack report that rejects every ref update of the push, as git shows it."""
        status = [pkt(b"unpack ok\n")]
        for command in commands:
            reason = refused.get(command["ref"]) or "Bob OS: refused with another ref update of this push."
            status.append(pkt(f"ng {command['ref']} {reason}\n".encode()))
        status.append(FLUSH)
        body = b"".join(status)
        if caps & {"side-band-64k", "side-band"}:
            size = 65515 if "side-band-64k" in caps else 995
            out = [pkt(b"\x02" + f"{m}\n".encode()) for m in dict.fromkeys(refused.values())]
            out += [pkt(b"\x01" + body[i:i + size]) for i in range(0, len(body), size)]
            body = b"".join(out) + FLUSH
        self.send_response(200)
        self.send_header("Content-Type", "application/x-git-receive-pack-result")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # ------------------------------------------------------------- the API

    def api(self, method: str, path: str, query: str) -> None:
        proxy = self.proxy
        if path == "/info" and method == "GET":
            return self.json(200, proxy.info())
        pull = _PULL.match(path)
        if not (path == "/pulls" and method in ("GET", "POST") or pull and method == "GET"):
            return self.json(403, {"message": "Bob OS: the git proxy serves only pull requests of the session repository."})
        base = proxy.api_base()
        if base is None:
            return self.json(404, {"message": "Bob OS: pull requests are supported only for repositories on GitHub "
                                              "and GitHub Enterprise."})
        host, port, root = base
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                   "User-Agent": "bobos-gitproxy"}
        if method == "GET":
            target = root + path + (f"?{query}" if query else "")
            conn, response = proxy.request("GET", host, port, target, headers, auth="bearer")
            return self.api_relay(conn, response)
        self.create_pull(host, port, root, headers)

    def create_pull(self, host: str, port: int, root: str, headers: Dict[str, str]) -> None:
        proxy = self.proxy
        try:
            data = json.loads(b"".join(client_body(self, MAX_API_BODY)) or b"null")
        except ValueError:
            return self.json(422, {"message": "Bob OS: the pull request must be a JSON object."})
        if not isinstance(data, dict) or not isinstance(data.get("title"), str) or not isinstance(data.get("head"), str):
            return self.json(422, {"message": "Bob OS: a pull request needs a title and a head branch."})
        if proxy.push == "off":
            return self.json(403, {"message": "Bob OS: this session is read-only. It cannot open pull requests."})
        owner, _, branch = data["head"].rpartition(":")
        if owner and owner.lower() != proxy.owner.lower():
            return self.json(403, {"message": "Bob OS: the head of the pull request must be a branch of this repository."})
        reason = proxy.refusal(f"refs/heads/{branch}", False) if branch else "Bob OS: the head branch is empty."
        if reason:
            detail = reason.removeprefix("Bob OS: ")
            return self.json(403, {"message": f"Bob OS: this session cannot open a pull request from {branch}. "
                                              + detail[:1].upper() + detail[1:]})
        base = data.get("base")
        if base is None:
            try:
                base = proxy.start_branch()
            except (ProxyError, OSError, ValueError, http.client.HTTPException):
                base = None
        if not isinstance(base, str) or not base:
            return self.json(422, {"message": "Bob OS: name the base branch of the pull request."})
        payload: Dict[str, Any] = {"title": data["title"], "head": branch, "base": base}
        if isinstance(data.get("body"), str):
            payload["body"] = data["body"]
        if isinstance(data.get("draft"), bool):
            payload["draft"] = data["draft"]
        body = json.dumps(payload).encode()
        conn, response = proxy.request("POST", host, port, root + "/pulls",
                                       {**headers, "Content-Type": "application/json"}, body=[body],
                                       length=len(body), auth="bearer")
        try:
            raw = response.read(16 * 1024 * 1024)
        finally:
            conn.close()
        if response.status == 201:
            try:
                made = json.loads(raw)
                proxy.emit("repository.pull_request", number=made.get("number"), url=made.get("html_url"),
                           title=made.get("title"), head=(made.get("head") or {}).get("ref"),
                           base=(made.get("base") or {}).get("ref"))
            except (ValueError, AttributeError):
                pass
        self.api_answer(response.status, response.getheader("Content-Type"), raw)

    def api_relay(self, conn: http.client.HTTPConnection, response: http.client.HTTPResponse) -> None:
        try:
            raw = response.read(16 * 1024 * 1024)
        finally:
            conn.close()
        if 300 <= response.status < 400:
            return self.json(502, {"message": "Bob OS: the GitHub API answered with a redirect, which Bob OS does not follow."})
        self.api_answer(response.status, response.getheader("Content-Type"), raw, response.getheader("Link"))

    def api_answer(self, status: int, kind: Optional[str], raw: bytes, link: Optional[str] = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind or "application/json")
        if link:
            self.send_header("Link", link)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def serve(proxy: Proxy, port: int = PORT) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((LISTEN, port), Handler)
    server.daemon_threads = True
    server.proxy = proxy  # type: ignore[attr-defined]
    return server


def main(argv: List[str]) -> int:
    config = json.loads(argv[1])
    token = os.environ.pop("GIT_TOKEN", "") or None
    username = os.environ.pop("GIT_USERNAME", "") or "x-access-token"
    proxy = Proxy(config, token, username, insecure=os.environ.get(INSECURE_ENV) == "1")
    server = serve(proxy, int(config.get("port", PORT)))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    proxy.print_event({"type": "ready", "port": server.server_address[1]})
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
