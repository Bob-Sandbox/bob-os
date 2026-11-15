"""`bobos-pr`: pull requests of the session repository, through the turn's git proxy.

    bobos-pr create --title T [--body B | --body-file F] [--base BRANCH] [--head BRANCH] [--draft]
    bobos-pr list
    bobos-pr view N

It talks only to the git proxy (`BOBOS_GIT_PROXY`, default http://127.0.0.1:7801), which adds
the git token outside the sandbox and allows a pull request only from a branch that the
session's push rule lets it push. The head is the current branch and the base is the branch the
session started from, unless the options name others. Pull requests work for repositories on
GitHub and GitHub Enterprise. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from typing import Any, List, Optional, Tuple

DEFAULT_PROXY = "http://127.0.0.1:7801"
GITHUB_ONLY = "bobos-pr: pull requests are supported only for repositories on GitHub and GitHub Enterprise."


class Failure(Exception):
    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


def call(method: str, path: str, body: Any = None) -> Tuple[int, Any]:
    proxy = (os.environ.get("BOBOS_GIT_PROXY") or DEFAULT_PROXY).rstrip("/")
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(f"{proxy}/api{path}", data=data, method=method,
                                     headers={"Content-Type": "application/json"} if data else {})
    # No HTTP proxy from the environment: the git proxy is on this machine's loopback.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=120) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as error:
        raw = error.read()
        try:
            return error.code, json.loads(raw or b"null")
        except ValueError:
            return error.code, {"message": raw.decode(errors="replace").strip()}
    except (urllib.error.URLError, OSError) as error:
        raise Failure(f"bobos-pr: the git proxy at {proxy} did not answer ({error}). This session has no "
                      "repository, or its sandbox has no git proxy.") from None


def problem(status: int, answer: Any) -> str:
    """The git host's or the proxy's message, with GitHub's error details."""
    if not isinstance(answer, dict):
        return f"HTTP {status}"
    message = str(answer.get("message") or f"HTTP {status}")
    details = [str(e.get("message") or e.get("code")) for e in answer.get("errors") or [] if isinstance(e, dict)]
    return message + (f": {'; '.join(details)}" if details else "")


def current_branch() -> str:
    result = subprocess.run(["git", "symbolic-ref", "--quiet", "--short", "HEAD"], capture_output=True, text=True)
    branch = result.stdout.strip()
    if result.returncode != 0 or not branch:
        raise Failure("bobos-pr: no current branch (run it in the repository, on a branch, or add --head)", 2)
    return branch


def info() -> dict:
    status, answer = call("GET", "/info")
    if status != 200 or not isinstance(answer, dict):
        raise Failure(f"bobos-pr: {problem(status, answer)}")
    if not answer.get("pull_requests"):
        raise Failure(GITHUB_ONLY, 2)
    return answer


def create(args: argparse.Namespace) -> None:
    about = info()
    body: Optional[str] = args.body
    if args.body_file:
        with (sys.stdin if args.body_file == "-" else open(args.body_file, encoding="utf-8")) as handle:
            body = handle.read()
    head = args.head or current_branch()
    base = args.base or about.get("start_branch")
    if not base:
        raise Failure("bobos-pr: the start branch is not known; add --base <branch>", 2)
    request = {"title": args.title, "head": head, "base": base, "draft": args.draft}
    if body is not None:
        request["body"] = body
    status, answer = call("POST", "/pulls", request)
    if status != 201 or not isinstance(answer, dict):
        raise Failure(f"bobos-pr: the pull request was not created: {problem(status, answer)}")
    print(answer.get("html_url") or f"Pull request #{answer.get('number')}")


def show_list(_: argparse.Namespace) -> None:
    info()
    status, answer = call("GET", "/pulls?state=open&per_page=100")
    if status != 200 or not isinstance(answer, list):
        raise Failure(f"bobos-pr: {problem(status, answer)}")
    if not answer:
        print("No open pull requests.")
    for pull in answer:
        head, base = (pull.get("head") or {}).get("ref"), (pull.get("base") or {}).get("ref")
        print(f"#{pull.get('number')}\t{pull.get('title')}\t{head} -> {base}\t{pull.get('html_url')}")


def view(args: argparse.Namespace) -> None:
    info()
    status, answer = call("GET", f"/pulls/{args.number}")
    if status != 200 or not isinstance(answer, dict):
        raise Failure(f"bobos-pr: {problem(status, answer)}")
    head, base = (answer.get("head") or {}).get("ref"), (answer.get("base") or {}).get("ref")
    print(f"#{answer.get('number')} {answer.get('title')}")
    print(f"State: {'draft' if answer.get('draft') else answer.get('state')}   {head} -> {base}")
    print(f"URL: {answer.get('html_url')}")
    if answer.get("body"):
        print()
        print(answer["body"])


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="bobos-pr", description="Pull requests of the session repository.")
    commands = top.add_subparsers(dest="command", required=True)
    make = commands.add_parser("create", help="open a pull request and print its URL")
    make.add_argument("--title", required=True)
    text = make.add_mutually_exclusive_group()
    text.add_argument("--body")
    text.add_argument("--body-file", help="a file with the description, or - for standard input")
    make.add_argument("--base", help="the branch to merge into (default: the branch the session started from)")
    make.add_argument("--head", help="the branch with the changes (default: the current branch)")
    make.add_argument("--draft", action="store_true")
    make.set_defaults(run=create)
    commands.add_parser("list", help="the open pull requests").set_defaults(run=show_list)
    one = commands.add_parser("view", help="one pull request")
    one.add_argument("number", type=int)
    one.set_defaults(run=view)
    return top


def main(argv: Optional[List[str]] = None) -> int:
    args = parser().parse_args(argv)
    try:
        args.run(args)
    except Failure as failure:
        print(str(failure), file=sys.stderr)
        return failure.code
    except OSError as error:
        print(f"bobos-pr: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
