# Bob OS: the Python client (design)

> Status: design, not built. It is planned for the pull request after Phase 1 of `docs/API.md`, and it needs a server of release 0.5.7 or later. Not agreed with Adam (`docs/API.md`, section 9, question 7). Owner: the orchestrator.
>
> This document designs `bobos-client`, a Python client for the Bob OS `/v1` HTTP API, for bots, CI steps and scripts. It is not `bob-agent-sdk`, which wraps Bob Shell inside the sandbox. Every call and rule here is from `docs/API.md` and `docs/CONTRACTS.md`. Where this document and `docs/API.md` differ, `docs/API.md` is right.

## 1. Decisions

| # | Decision | Why |
|---|---|---|
| 1 | The package is **`bobos-client`**, the import is **`bobos_client`**, the folder is `clients/python/`. | It follows the repository's pattern `bobos-<part>` (`bobos-server`, `bobos-sandbox`, `bobos-runtime`). `bobos` is the npm CLI, and `bobos-sdk` is easy to mix up with `bob-agent-sdk`. In this repository "SDK" already names `bob-agent-sdk`, so the folder is not `sdk/`. The package installs no command. |
| 2 | **Written by hand**, not generated. | `/openapi.json` has no request or result schemas: the handlers take `body: Any` and return `dict`. No generator writes retries, keys, waits or the version gate, which are most of the value. If `/v1/openapi.json` gets schemas later, a test checks the models against it. |
| 3 | **`httpx`** and **`pydantic` 2**, Python 3.10 or later. | `httpx`: time-outs per call, a mock transport for tests, and an async client for later; the server already uses it. `pydantic`: validated models with `extra="allow"`, so fields that a newer server adds are kept. `bob-agent-sdk` also uses pydantic 2 and Python 3.10. |
| 4 | **Sync only** in the first version. | A bot and a CI step are sync. An async client doubles the I/O loops and the tests. All decisions (errors, retries, the outcome rules, the version gate) are in functions without I/O, so `AsyncClient` is cheap to add when a caller needs it. |
| 5 | **No config file by default.** | `Client()` reads its arguments and the environment variables only. Reading `~/.bobos/config.json` would silently use the CLI's current server and its stored token, which can be an admin token of a production server. A later, explicit `Client.from_cli_config(server=...)` can read it. |
| 6 | **The bot path first.** | The first version wraps the calls of the GitHub issue bot (`docs/API.md`, section 7) and a few more. `request()` reaches every other `/v1` call. |
| 7 | **One version with the server.** | The client takes its version from `VERSION`, as every part does. Client `X` is tested against server `X` and works with older servers for the calls that they have. |

## 2. The client and its calls

```python
from bobos_client import Client

bob = Client()  # BOBOS_API_URL, BOBOS_API_TOKEN and BOBOS_PROJECT_NAME
run = bob.deployments.run("implement-issue", input={"issue": {"number": 123}},
                          idempotency_key="gh-acme-shop-9876543210")
done = bob.sessions.wait(run.session_id, timeout=2 * 3600)
```

"Server" is the oldest release that has the call. Phase 1 of `docs/API.md` shipped in 0.5.7. "Retried" says whether the client sends the call again by itself (section 5).

| Method | HTTP call | Server | Returns | Retried |
|---|---|---|---|---|
| `health()` | `GET /v1/health` (no token) | 0.5.6 | `Health` | yes |
| `me()` | `GET /v1/me` | 0.5.6 | `Me` | yes |
| `sessions.create(agent, message, *, agent_version, environment, repository, title, memory_stores)` | `POST /v1/sessions` | 0.5.6 | `Session` | only a failed connect |
| `sessions.get(id)` | `GET /v1/sessions/{id}` | 0.5.6 | `Session` | yes |
| `sessions.send(id, message)` | `POST .../messages` | 0.5.6 | `Session` | only a failed connect |
| `sessions.wait(id, *, timeout=3600)` | `GET .../wait` | 0.5.7 | `WaitResult` | yes |
| `sessions.result(id, *, patch=False)` | `GET .../result` | 0.5.6; `pull_requests` from 0.5.7 | `Result` | yes |
| `sessions.events(id, *, after=0)` | `GET .../events`, page after page | 0.5.6 | an iterator of `Event` | yes |
| `sessions.interrupt(id)` | `POST .../interrupt` | 0.5.6 | `Session` | yes |
| `sessions.archive(id)` | `POST .../archive` | 0.5.6 | `Session` | yes |
| `deployments.create_run(name, *, input=None, idempotency_key=None)` | `POST .../runs` | 0.5.7 | `Run`, also a failed one | yes, always with a key |
| `deployments.get_run(name, run_id)` | `GET .../runs/{run_id}` | 0.5.7 | `Run` | yes |
| `deployments.run(name, *, input=None, idempotency_key=None, retry_for=0)` | `create_run`, then `get_run` | 0.5.7 | a started `Run`, else `RunFailedError` | yes (section 5.3) |
| `request(method, path, *, json, params, headers)` | any `/v1` call | any | `dict` or `None` | only `GET` |

`deployments.run_now()` (`POST .../run`) is not wrapped: it cannot take input or a key. `request("POST", ...)` reaches it.

## 3. Configuration

| # | Source | Rule |
|---|---|---|
| 1 | Arguments | `Client(base_url=..., token=..., project=...)`. |
| 2 | `BOBOS_API_URL`, `BOBOS_API_TOKEN` | Used for an argument that is not given. |
| 3 | `BOBOS_PROJECT_NAME` | The project, when `project` is not given. The client sends it as `X-Bobos-Project`. With no project, it sends no header, as the CLI does. |
| 4 | Nothing found | `ConfigError`, which names the two variables. |

- `BOBOS_PROJECT` is never the project: it names the local stack, for the server and the CLI.
- Trailing slashes are removed from the URL. Every path starts with `/v1`.
- A plain `http` URL to a host that is not this machine gives a Python warning, not an error, as the CLI accepts any `BOBOS_API_URL`.
- The token goes only in the `Authorization` header, never in a URL. `repr(client)` shows the URL and the project, and no character of the token.
- The user agent is `bobos-client/<version> python/<x.y> httpx/<version>`.
- Time-outs: 10 seconds to connect; 60 seconds to read; 90 seconds to read the answer of `POST .../runs` (`docs/API.md`, section 3.2); the `timeout` of a wait plus 15 seconds (`docs/API.md`, section 3.4).

## 4. Models and errors

### 4.1 Models

Each model is a frozen pydantic model with `extra="allow"`. A field that a newer server adds stays in `model.model_extra`. Every value set that can grow is a plain `str` with a `Literal` hint: session `state` and `reason`, run `trigger` and `status`, wait `outcome`, event `type`, and error codes. A strict enum would break an old client on a new server.

| Model | Fields | Notes |
|---|---|---|
| `Health` | `status`, `version`, and the rest as extra fields | `version` feeds the version gate (section 7). |
| `Me` | `project`, `role`, `member: {id, name}`, `installation`, `scope` | |
| `Session` | `id`, `project`, `created_by`, `title`, `agent`, `agent_version`, `environment`, `repository`, `state`, `reason`, `pending_approvals`, `turns`, `usage`, `last_seq`, `created_at`, `updated_at` | |
| `Event` | `seq: int \| None`, `session_id`, `type`, `created_at`, `data: dict` | |
| `Result` | `session`, `answer`, `usage`, `workspace`, `pull_requests: list[PullRequest] \| None` | `None` means that the server is older than 0.5.7. A server with `POST .../runs` always sends the list. |
| `PullRequest` | `number`, `url`, `title`, `head`, `base`, `repository`, `turn`, `seq` | Trust `number` and `url`, not `title` (`docs/API.md`, section 3.6). |
| `Run` | `id`, `deployment`, `trigger`, `scheduled_at`, `agent_version`, `session_id`, `error: RunError \| None`, `created_at`, `status`, `triggered_by`; `replayed: bool`, set by the client | `replayed` is `True` when the answer had `Idempotent-Replayed: true`. |
| `RunError` | `code`, `message`, `retryable` | |
| `WaitResult` | `outcome: str \| None`, `error: {message} \| None`, `session: Session`; the property `ok` is `outcome == "completed"` | |

Two fields have a fallback for a 0.5.6 server, which does not send them:

- `Run.status`: `started` when `session_id` is set, `failed` when `error` is set, else `starting` (the rule of `docs/API.md`, section 3.3).
- `RunError.retryable`: `False`. On 0.5.6, `run_interrupted` can mean that a session started, so the client never guesses `True`.

### 4.2 Errors

A call that the server refuses raises an `APIError`. A start that fails is a `200` with a failed run (`docs/API.md`, section 3.2), so `create_run()` returns that run and raises nothing. `deployments.run()` raises `RunFailedError` when no session started.

```text
BobosError
├── ConfigError                 no URL or no token
├── ServerTooOldError           the call needs a newer server; .feature .needs .server_version
├── APIConnectionError          no answer: connect failure, lost connection, read time-out; .sent
├── APIError                    the server answered an error; .status .code .message .retryable .retry_after
│   ├── AuthenticationError     401
│   ├── PermissionDeniedError   403
│   ├── NotFoundError           404
│   ├── ConflictError           409
│   │   └── SessionBusyError    409 session_busy
│   ├── InvalidRequestError     422
│   │   └── IdempotencyKeyReusedError   422 idempotency_key_reused
│   ├── RateLimitError          429
│   └── ServerError             5xx
├── RunFailedError              a run started no session; .run .code .retryable
└── WaitTimeoutError            the time limit passed and the turn still runs; .last
```

- The client finds a class by `code` first, then by status. An unknown code gets the class of its status, and `.code` keeps it. A status with no class (`405`, `413`) is a plain `APIError`.
- A body that is not the Bob OS error shape (a proxy's `502` page) gets the code `http_<status>` and the best message that the body gives, as the CLI does.
- `APIError.retryable` is `True` for `429`, `502`, `503` and `504`, else `False`. When Phase 2 adds `retryable` to every error body, the body wins. `retry_after` comes from the `Retry-After` header when the answer has one.
- `APIConnectionError.sent` is `False` when the connection never opened. It is `True` when the connection broke after the request went out: the server may have done the work.

## 5. Retries and idempotency keys

### 5.1 Which calls the client repeats by itself

A call is safe to repeat when a second copy cannot do the work twice (`docs/API.md`, section 3.7):

| Call | Safe |
|---|---|
| Every `GET` and `HEAD` | yes |
| `POST .../runs` | yes: the client always sends a key |
| `POST .../interrupt`, session `POST .../archive` | yes |
| Every other `POST`, `PUT`, `DELETE` | no |

| What happened | A safe call | Another call |
|---|---|---|
| The connection did not open: nothing was sent | retry | retry |
| The connection broke after the request was sent, or the read timed out | retry | raise `APIConnectionError(sent=True)` |
| `429`, `502`, `503`, `504` | retry | raise |
| `500` | raise | raise |
| Any other status | raise | raise |

At most 4 more tries, after 1, 2, 4 and 8 seconds, as the CLI. Each pause is multiplied by a random factor from 0.8 to 1.2, so that many bots on one full server do not retry in step. When the answer has `Retry-After`, the client waits that long instead, at most 60 seconds. `Client(max_retries=0)` turns retries off.

### 5.2 The idempotency key

| Rule | |
|---|---|
| Format | 1 to 255 characters of `[A-Za-z0-9._:/#@+=-]`. The client checks it and raises `ValueError` before it sends anything. |
| Made by the client | `py-` plus a random UUID in hex, made once for each call of `create_run()` or `run()`, and sent on every retry of that call. |
| Given by the caller | For a key that must survive a crash or a re-run of a CI job. The helper `idempotency_key(*parts)` joins the parts with `-`, replaces every other character with `_`, and replaces a key longer than 255 characters with a prefix plus its SHA-256. |
| The body | The client serializes the body once, as UTF-8 JSON with `allow_nan=False`, and sends the same bytes on every try. A caller that builds the input again after a crash builds it from the same data. |
| Another input with the same key | `IdempotencyKeyReusedError`. |

### 5.3 `deployments.run()`

1. Send `POST .../runs` with the key, with the retries of section 5.1.
2. When the run is `starting` (a replay of a call that still starts its session), read `GET .../runs/{run_id}` every 2 seconds until it is `started` or `failed`, for at most 3 minutes (`docs/API.md`, section 3.5).
3. When it is `started`, return it.
4. When it is `failed` with `error.retryable` and `retry_for` has time left, wait and go to step 1 with the same key and the same bytes. The server released the key, so the call starts a new run. The pauses are 15 seconds, then double each time up to 5 minutes, as `bobos deployments run --retry`.
5. Else raise `RunFailedError` with the last run.

A `500 run_not_recorded` raises `ServerError` and is not repeated (section 5.1). A caller that passed its own key can send the same call again: the server replays the run, and step 2 reads it.

## 6. Waiting and events

**`sessions.wait(id, timeout=3600)`.** The client calls `GET .../wait?timeout=<t>`, where `t` is 30 seconds or the time that is left, if less. It calls again while `outcome` is `null`. `timeout` is in seconds or a `timedelta`; `None` means no limit. When the time passes, the client raises `WaitTimeoutError` with the last `WaitResult` in `.last`. The turn still runs: the client does not interrupt it. Every outcome, also an unknown one, is returned as it is. A revoked key raises `AuthenticationError` and is not retried.

The client does not fall back to polling on a 0.5.6 server. It raises `ServerTooOldError` (section 7). The outcome rules stay in one place, on the server.

**`sessions.events(id, after=0)`** returns an iterator. It reads pages of 1,000 events with `after` set to the last `seq` it saw, and stops at an empty page. It has a property `last_seq`.

```python
for e in bob.sessions.events(sid):
    if e.type == "repository.pull_request":
        print(e.data["url"])
```

## 7. Versioning against the server

The API has one version, the path prefix `/v1`. `GET /v1/health` returns the server's release `version` without a token.

1. Each call that needs more than 0.5.6 carries the oldest release that has it (the "Server" column of section 2).
2. The client always sends the call. It never refuses a call because of a version number: a server built from a branch can have the new code while `VERSION` still names the old release.
3. Only when such a call gets `404` or `405`, the client reads `GET /v1/health` once and keeps the version.

| Case | What the client does |
|---|---|
| `404` or `405`, and the server is older than the call needs | `ServerTooOldError`, for example "sessions.wait needs Bob OS 0.5.7 or later; the server is 0.5.6". The original error is the cause. |
| `404` or `405`, and the server is new enough | The original error, for example `NotFoundError` for a missing session. |
| `405` on `POST .../runs` | Always `ServerTooOldError`: before Phase 1, only `GET` is routed on that path. |
| The version is `0.0.0` or cannot be read | The original error. |
| The server is newer than the client | Works. New fields stay in `model_extra`; new values are plain strings. |

A pre-release such as `0.5.7-rc.1` counts as `0.5.7`.

## 8. The GitHub issue bot

The flow of `docs/API.md`, section 7, in Python. `BOBOS_API_TOKEN` holds the bot's member key (`docs/API.md`, section 4). The issue text goes only into `input`. The comment is a fixed text with a checked URL, never Bob's text.

```python
import json, os, subprocess
from bobos_client import Client, RunFailedError, WaitTimeoutError, idempotency_key

event = json.load(open(os.environ["GITHUB_EVENT_PATH"]))
issue, repo = event["issue"], os.environ["GITHUB_REPOSITORY"]
bob = Client()

def comment(text: str) -> None:
    subprocess.run(["gh", "issue", "comment", str(issue["number"]), "--repo", repo, "--body", text], check=True)

try:
    run = bob.deployments.run(
        "implement-issue",
        input={"issue": {"number": issue["number"], "title": issue["title"],
                         "body": (issue.get("body") or "")[:32000], "url": issue["html_url"]}},
        idempotency_key=idempotency_key("gh", repo, os.environ["GITHUB_RUN_ID"]),
        retry_for=30 * 60)
except RunFailedError as failure:
    comment(f"Bob could not start ({failure.code}).")
    raise
json.dump({"session_id": run.session_id}, open("run.json", "w"))  # for the cancel step
try:
    outcome = bob.sessions.wait(run.session_id, timeout=150 * 60).outcome
except WaitTimeoutError:
    outcome = "timeout"
text = f"Bob stopped ({outcome}). Session {run.session_id}."
if outcome == "completed":
    prs = [p.url for p in bob.sessions.result(run.session_id).pull_requests or []
           if p.url.startswith(f"https://github.com/{repo}/pull/")]
    text = f"Bob opened {prs[-1]} for this issue." if prs else f"Bob finished without a pull request. Session {run.session_id}."
comment(text)
```

## 9. Layout, tests and release

```text
clients/python/
  pyproject.toml          name = "bobos-client"; version from ../../VERSION
  README.md
  src/bobos_client/
    __init__.py           Client, the errors, idempotency_key
    _config.py            arguments and environment variables (section 3)
    _http.py              one request, the retry decision, the error mapping (sections 4.2, 5.1)
    _version.py           the version gate (section 7)
    _client.py            Client and its loops
    models.py             the models (section 4.1)
    errors.py             the exception tree (section 4.2)
  tests/                  unit tests, no server
server/tests/test_client.py   contract tests against the real server app
```

| Kind | Where | Proves |
|---|---|---|
| Unit | `clients/python/tests/`, with `httpx.MockTransport`; Python 3.10 and 3.13; no Postgres | The configuration rules; the error mapping, also for bodies that are not JSON; the retry table (which calls, which statuses, `Retry-After`, the same bytes and key on each try); the key format and `idempotency_key()`; the `starting` loop; the version gate with a 0.5.6 health answer. |
| Contract | `server/tests/test_client.py`, in the `server` CI job | The client against the real app with fake Bob: a run with input and a key, a replay, a wait for each fake-Bob outcome, pull requests in the result. The sync client cannot use the async `ASGITransport` of the server tests, so a fixture runs the app with `uvicorn` in a thread on a free local port. |

Release: the wheel and the sdist are release assets beside the CLI package, and `SHA256SUMS` lists them. There is no PyPI upload until Adam decides.

## 10. Later

| Item | When |
|---|---|
| `AsyncClient` with the same methods | When a caller needs it. |
| `sessions.stream()`: the event stream that connects again from the last `seq`, with the CLI's rules | When a caller needs live output. |
| `Client.from_cli_config(server=...)` | If asked. It reads `~/.bobos/config.json` and sends a stored token only to the URL of its own entry. |
| Iterators over sessions and runs with `next_cursor`; `send(id, input=...)`; `wait(id, after=seq)`; `create_run(..., external_ref=, title=)`; `request_id` on `APIError` | With Phase 2 of `docs/API.md`. |
| `webhooks.verify_notification()` for Bob OS notifications (Standard Webhooks) | With Phase 2 notifications. |
| Signature checks for platform webhooks (GitHub, Linear, Sentry, Notion) | With Phase 3, after a check against each platform's documents. |
| Wrappers for agents, environments, secrets, memory, keys and projects | When a caller needs them. `request()` until then. |
| PyPI | When the repository or the package is public. |

## 11. Open questions for Adam

| # | Question | Recommendation |
|---|---|---|
| 1 | The name `bobos-client`. It was not checked on PyPI. | Agree, and reserve it on PyPI before a public release. |
| 2 | Who writes and owns `clients/python/`? | A new part with its own writer. `server-dev` reviews the contract tests in `server/tests/`. |
| 3 | One version with the server: a fix in the client alone then needs a full release. | Keep one version. |
