"""A git host for tests: `git http-backend` behind a small HTTP server, and a fake GitHub Enterprise API.

It serves the bare repositories under `root` over plain HTTP, with push enabled. It records the
`Authorization` and `Git-Protocol` headers of every request (`server.seen`), so a test can check
what the git proxy sent. Standard library only, so the safety suite can run it too:

    python3 git_upstream.py --bind 0.0.0.0 --port 8080 --root /srv/git --repo acme/app

`--repo` creates a bare repository with one commit on `main`, the branch `dev` and the tag `v1`.
`/moved/...` answers with a redirect to another host. With `--token T` (or `require_token=T`),
requests without `Basic x-access-token:T` get 401.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional

GIT_ENV = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "HOME": "/nonexistent"}


def git(*args: str, cwd: Optional[str] = None) -> str:
    env = {**os.environ, **GIT_ENV, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout


def make_repo(root: str, name: str) -> str:
    """A bare repository `<root>/<name>.git`: `main` with one commit, `dev`, and the tag `v1`."""
    bare = os.path.join(root, f"{name}.git")
    os.makedirs(os.path.dirname(bare), exist_ok=True)
    git("init", "--quiet", "--bare", "--initial-branch=main", bare)
    git("config", "--file", os.path.join(bare, "config"), "http.receivepack", "true")
    with tempfile.TemporaryDirectory() as work:
        git("init", "--quiet", "--initial-branch=main", work)
        with open(os.path.join(work, "README.md"), "w") as handle:
            handle.write("hello\n")
        git("add", "README.md", cwd=work)
        git("commit", "--quiet", "-m", "start", cwd=work)
        git("branch", "dev", cwd=work)
        git("tag", "v1", cwd=work)
        git("push", "--quiet", bare, "main", "dev", "v1", cwd=work)
    return bare


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def body(self) -> bytes:
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            data = b""
            while True:
                size = int(self.rfile.readline().split(b";")[0].strip(), 16)
                if size == 0:
                    self.rfile.readline()
                    return data
                data += self.rfile.read(size)
                self.rfile.readline()
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def answer(self, status: int, value: Any, headers: Optional[Dict[str, str]] = None) -> None:
        raw = json.dumps(value).encode()
        self.send_response(status)
        for key, item in (headers or {}).items():
            self.send_header(key, item)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        self.serve("GET")

    def do_POST(self) -> None:
        self.serve("POST")

    def serve(self, method: str) -> None:
        server: Upstream = self.server  # type: ignore[assignment]
        body = self.body() if method == "POST" else b""
        server.seen.append({"method": method, "path": self.path, "authorization": self.headers.get("Authorization"),
                            "git_protocol": self.headers.get("Git-Protocol"), "body": body})
        if self.path.startswith("/moved/"):
            self.send_response(301)
            self.send_header("Location", "https://elsewhere.example/acme/app.git" + self.path[len("/moved"):])
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path.startswith("/api/"):
            return self.api(method, body)
        if server.require_token:
            wanted = "Basic " + base64.b64encode(f"x-access-token:{server.require_token}".encode()).decode()
            if self.headers.get("Authorization") != wanted:
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Basic realm="test"')
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        path, _, query = self.path.partition("?")
        env = {
            **os.environ, **GIT_ENV, "GIT_PROJECT_ROOT": server.root, "GIT_HTTP_EXPORT_ALL": "1",
            "PATH_INFO": path, "QUERY_STRING": query, "REQUEST_METHOD": method, "REMOTE_USER": "test",
            "REMOTE_ADDR": "127.0.0.1", "CONTENT_TYPE": self.headers.get("Content-Type") or "",
            "CONTENT_LENGTH": str(len(body)),
        }
        for header, name in (("Content-Encoding", "HTTP_CONTENT_ENCODING"), ("Git-Protocol", "GIT_PROTOCOL")):
            if self.headers.get(header):
                env[name] = self.headers[header]
        out = subprocess.run(["git", "http-backend"], input=body, env=env, capture_output=True).stdout
        head, _, rest = out.partition(b"\r\n\r\n")
        status, headers = 200, []
        for line in head.decode().split("\r\n"):
            key, _, value = line.partition(": ")
            if key.lower() == "status":
                status = int(value.split()[0])
            elif key:
                headers.append((key, value))
        self.send_response(status)
        for key, value in headers:
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(rest)))
        self.end_headers()
        self.wfile.write(rest)

    def api(self, method: str, body: bytes) -> None:
        server: Upstream = self.server  # type: ignore[assignment]
        if not server.github:
            return self.answer(404, {"message": "Not Found"})
        path = self.path.partition("?")[0]
        if path == "/api/v3/meta":
            return self.answer(200, {"installed_version": "3.14.0"})
        base = "/api/v3/repos/acme/app/pulls"
        if path == base and method == "POST":
            data = json.loads(body)
            server.pulls.append(data)
            number = len(server.pulls)
            return self.answer(201, {"number": number, "html_url": f"https://ghe.test/acme/app/pull/{number}",
                                     "title": data["title"], "head": {"ref": data["head"]},
                                     "base": {"ref": data["base"]}, "state": "open"})
        if path == base and method == "GET":
            return self.answer(200, [{"number": i + 1, "title": p["title"], "state": "open",
                                      "html_url": f"https://ghe.test/acme/app/pull/{i + 1}",
                                      "head": {"ref": p["head"]}, "base": {"ref": p["base"]}}
                                     for i, p in enumerate(server.pulls)])
        if path.startswith(base + "/") and method == "GET":
            number = int(path.rsplit("/", 1)[1])
            if 0 < number <= len(server.pulls):
                p = server.pulls[number - 1]
                return self.answer(200, {"number": number, "title": p["title"], "state": "open", "body": p.get("body"),
                                         "html_url": f"https://ghe.test/acme/app/pull/{number}",
                                         "head": {"ref": p["head"]}, "base": {"ref": p["base"]}})
        return self.answer(404, {"message": "Not Found"})


class Upstream(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: Any, root: str, require_token: Optional[str] = None, github: bool = True) -> None:
        super().__init__(address, Handler)
        self.root = root
        self.require_token = require_token
        self.github = github
        self.seen: List[Dict[str, Any]] = []
        self.pulls: List[Dict[str, Any]] = []


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--root", required=True)
    parser.add_argument("--repo", action="append", default=[])
    parser.add_argument("--token")
    args = parser.parse_args()
    for name in args.repo:
        make_repo(args.root, name)
    server = Upstream((args.bind, args.port), args.root, require_token=args.token)
    print(f"serving {args.root} on {args.bind}:{args.port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
