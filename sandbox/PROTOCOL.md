# Native sandbox protocol, version 1

The host (`NativeBobAgent` in the Bob OS server) and the runner (`python -m bobos_sandbox.runner`, the process of a turn's container) talk in JSON lines: one JSON object per line, UTF-8, at most 16 MB per line. The host writes to the runner's stdin. The runner writes to its stdout. Every object has a `type`. `bobos_sandbox/protocol.py` builds and checks every message.

The runner's stdout carries protocol lines only. The runner moves its own stdout to stderr at start, so output from Bob, git or a library goes to stderr. The host keeps the last lines of stderr for error messages.

## One turn

```
host                                   runner (container)
  | infra container, then its firewall     |
  | git proxy (a session with a repository)|
  | start the turn container inside the    |
  | infra namespace (run -i --rm)          |
  |  <------------------------------------ | ready
  | turn ------------------------------->  | checks the firewall, then starts the turn
  | ping (every 5 s) ------------------->  |
  |  <------------------------------------ | session_data, text, plan, tool_call, tool_result, usage ...
  |  <------------------------------------ | approval_request        (approval: ask)
  | approval --------------------------->  |
  |  <------------------------------------ | ... more events
  |  <------------------------------------ | result
  | close stdin                            | exits; the engine removes the container
```

A container runs exactly one turn. The runner exits after it writes `result`.

For a session with a repository, the host starts the git proxy (`bobos_sandbox.gitproxy`, container `<turn>-git`) after the firewall and before the turn container. It joins the infra network namespace, listens on `127.0.0.1:7801`, and holds the git token; the turn container gets only `BOBOS_GIT_PROXY=http://127.0.0.1:7801`. The firewall lets only the proxy's uid (64000) reach the git host. In network modes `none` and named there is no firewall and no proxy. The proxy writes one JSON line per event on its own stdout (`ready`, `repository.pushed`, `repository.push_refused`, `repository.pull_request`); the host reads them, adds the turn number, and passes them to Agno as a `CustomEvent` named `bobos_git` (`metadata: {"name", "type", "data"}`), before the next runner message and, at the result, after it removed the proxy. These are not protocol lines of the runner.

## Host to runner

| `type` | Fields | Meaning |
|---|---|---|
| `turn` | `protocol` (1), `session_id`, `run_id`, `agent_id`, `input`, `definition`, `metadata`, `session_data`, `heartbeat_timeout`, `max_seconds`, and optionally `egress` | The first message, sent once. `definition` is the compiled agent definition of CONTRACTS section 2. `metadata` is the run metadata; its `bobos` key holds the per-session input (`repository`: `url`, `ref`, `push`). `session_data` is the host's copy of the session's own record (see below). |
| `approval` | `id`, `allow` (bool) | The decision for the `approval_request` with that `id`. |
| `interrupt` | | Stop the turn now. The runner stops Bob, commits the work so far, and sends `result` with status `cancelled`. |
| `ping` | | The host is alive. |

`heartbeat_timeout` (seconds, 0 turns it off): when no message arrives for this long, the runner acts as if `interrupt` came and the host is gone. The host sends `ping` every 5 seconds and uses 120 seconds by default. `max_seconds` (0 turns it off): the runner stops the turn after this long, approvals included, with a warning in the output.

`egress` (optional, added after the first version; a runner without it ignores it): `{"mode": "isolated" | "restricted"}`. The host sends it when it has set the container's firewall. Before it starts the turn, the runner checks from inside the container that the firewall drops packets to private addresses and to the default gateway, and in `restricted` mode also to a public address that is not allowed. The check sends one UDP datagram to each address; a drop by the container's own netfilter rules makes `sendto()` fail with EPERM, which nothing else causes. If any address is not dropped, the runner sends `result` with status `error`, does not start Bob, and exits with code 2.

When stdin closes (end of file) or the container gets SIGTERM, the runner also stops the turn the same way. This is how a dead host, `stop` and `rm -f` end a turn.

## Runner to host

| `type` | Fields | Meaning |
|---|---|---|
| `ready` | `protocol`, `runner` (version), `fake` (bool) | The runner started. The host checks `protocol`. |
| `text` | `text` | A chunk of Bob's answer. |
| `plan` | `entries`: `[{content, status}]` | Bob's whole current plan. Each one replaces the previous one. |
| `tool_call` | `tool_call_id`, `tool`, `input` | Bob started a tool call. |
| `tool_result` | `tool_call_id`, `tool`, `output`, `is_error` | The tool call ended. |
| `usage` | `cost` | The cost of the turn, once, at the end. |
| `session_data` | `data` | The session's record changed (the runner sends the whole record). |
| `approval_request` | `id`, `tool`, `input`, `native` | Bob asks for approval of a tool call. The runner waits for `approval` with the same `id`. |
| `result` | `status`, `error`, `output`, `session_data` | The end of the turn. `status` is `completed`, `cancelled` or `error`. `output` is the per-run output of CONTRACTS section 2 (`stop_reason`, `usage`, `workspace`, and `warnings` or `pushed` when they apply). `error` is the message when `status` is `error`. Only the host's `interrupt` gives `cancelled`: when the runner stops the turn itself (no message for `heartbeat_timeout`, `max_seconds`, SIGTERM, stdin closed), `status` is `error`, `error` says why, and `output.usage` still has Bob's usage. The host checks every field (`protocol.check_report`): `output.usage` has `cost`, `total_cost`, `num_turns`, `duration_ms` and `num_tool_calls`, each a finite number of 0 or more and never null; `num_turns` (model requests) and `num_tool_calls` are whole numbers. A result that breaks a rule fails the turn. |

`text`, `plan`, `tool_call`, `tool_result` and `usage` are the event dicts that `bobos_agent.turn.Turn.events()` yields, unchanged.

The host checks every message the same way (`protocol.check_report`). What it does with a message that breaks a rule depends on the message:

- `text`, `plan`, `tool_call` and `tool_result` only feed the session log. The host keeps a shortened copy (`protocol.salvage_report`): text is cut at its limit and marked ` [cut by Bob OS]`, a tool call id over its limit becomes `bobos-cut-<digest>` in the call and in its result, and an input that cannot be shown becomes a note. A plan, or text that is not text, is left out. The turn goes on, and `turn.completed` carries a warning for each change (at most 20).
- `usage`, `session_data`, `approval_request` and `result` control the turn. One that breaks a rule fails the turn.

The host maps them to Agno run events: `text` to `RunContentEvent`, `plan` to the `bob_plan` `CustomEvent`, `tool_call` and `tool_result` to `ToolCallStartedEvent` and `ToolCallCompletedEvent`, and `usage` to the run's metrics. An `approval_request` pauses the Agno run (`RunPausedEvent`) until a continuation gives the decision.

## The session record

`session_data` holds these keys, the same ones `bobos_agent.BobAgent` keeps in the Agno session (`bobos_agent.turn.SESSION_DATA_KEYS`):

| Key | Meaning |
|---|---|
| `bob_session_id` | Bob's conversation, which the next turn resumes. |
| `bob_session_cwd` | The directory where that conversation started (`/workspace` or `/workspace/repository`). Bob resumes a session only there. |
| `bobos` | The workspace: `repository`, `branch`, `base_commit`, `path`, and `start_branch` (the branch the clone started from, for Bob's git rule). |
| `bobos_usage` | The session's running totals for its limits (`num_turns`, `cost`), kept only when no server sends a budget. The Bob OS server sends what the session has left in the run metadata, `bobos.budget` (`{"max_turns", "max_cost"}`, null for no limit); the turn then uses that and never these totals. The host drops this key from every report. |

The runner also writes the record to the home volume, in `$HOME/.bobos/native-session.json`, every time it changes. At the start of a turn it uses the host's record, and takes from the volume's copy only the keys the host's record lacks or leaves empty. That is what a turn needs when the host never received the first turn's result (for example, the server died during that turn). The agent can write the volume, so its copy never overrides the host's.

## Errors

- A first line that is not a valid `turn` gives `result` with status `error`, and the runner exits with code 2.
- A definition that `bobos_agent` refuses gives `result` with status `error`, and exit code 2.
- A firewall that the `egress` check cannot confirm gives `result` with status `error` ("The sandbox network isolation could not be verified: ..."), and exit code 2. Bob does not start.
- A failed turn (Bob, git, the fake's `FAIL`) gives `result` with status `error`. The output still holds the workspace report.
- A bad control line after the turn request is written to stderr and ignored.
- Limits: one line is at most 16 MB. The runner cuts a tool output to 64 KB and shortens large tool inputs. It caps `changed_files` at 2,000 entries and then adds `changed_files_truncated: true` and `changed_files_total`. If a message still cannot be encoded, an event is dropped (and written to stderr). A result is replaced by a small `result` with status `error` that keeps `stop_reason`, `usage` and the branch and commits, so the host always gets a result. A lone surrogate in a string is sent as `?`.
- If the runner ends without `result`, the host fails the run with the last lines of the container's stderr.
