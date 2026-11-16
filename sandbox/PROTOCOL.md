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
  | turn ------------------------------->  |
  | memory_file (one per memory) ------->  | (memory stores only) checks the firewall, then starts the turn
  | ping (every 5 s) ------------------->  |
  |  <------------------------------------ | session_data, text, plan, tool_call, tool_result, usage ...
  |  <------------------------------------ | approval_request        (approval: ask)
  | approval --------------------------->  |
  |  <------------------------------------ | ... more events
  |  <------------------------------------ | memory_change (one per changed memory)
  |  <------------------------------------ | result
  | close stdin                            | exits; the engine removes the container
```

A container runs exactly one turn. The runner exits after it writes `result`.

For a session with a repository, the host starts the git proxy (`bobos_sandbox.gitproxy`, container `<turn>-git`) after the firewall and before the turn container. It joins the infra network namespace, listens on `127.0.0.1:7801`, and holds the git token; the turn container gets only `BOBOS_GIT_PROXY=http://127.0.0.1:7801`. The firewall lets only the proxy's uid (64000) reach the git host. In network modes `none` and named there is no firewall and no proxy. The proxy writes one JSON line per event on its own stdout (`ready`, `repository.pushed`, `repository.push_refused`, `repository.pull_request`); the host reads them, adds the turn number, and passes them to Agno as a `CustomEvent` named `bobos_git` (`metadata: {"name", "type", "data"}`), before the next runner message and, at the result, after it removed the proxy. These are not protocol lines of the runner.

## Host to runner

| `type` | Fields | Meaning |
|---|---|---|
| `turn` | `protocol` (1), `session_id`, `run_id`, `agent_id`, `input`, `definition`, `metadata`, `session_data`, `heartbeat_timeout`, `max_seconds`, and optionally `egress` and `memory` | The first message, sent once. `definition` is the compiled agent definition of CONTRACTS section 2. `metadata` is the run metadata; its `bobos` key holds the per-session input (`repository`: `url`, `ref`, `push`). `session_data` is the host's copy of the session's own record (see below). |
| `approval` | `id`, `allow` (bool) | The decision for the `approval_request` with that `id`. |
| `interrupt` | | Stop the turn now. The runner stops Bob, commits the work so far, and sends `result` with status `cancelled`. |
| `ping` | | The host is alive. |
| `memory_file` | `store_id`, `path`, `content` | One memory of a store that `turn.memory` names. See "Memory stores". |

`heartbeat_timeout` (seconds, 0 turns it off): when no message arrives for this long, the runner acts as if `interrupt` came and the host is gone. The host sends `ping` every 5 seconds and uses 120 seconds by default. `max_seconds` (0 turns it off): the runner stops the turn after this long, approvals included, with a warning in the output.

`egress` (optional, added after the first version; a runner without it ignores it): `{"mode": "isolated" | "restricted"}`. The host sends it when it has set the container's firewall. Before it starts the turn, the runner checks from inside the container that the firewall drops packets to private addresses and to the default gateway, and in `restricted` mode also to a public address that is not allowed. The check sends one UDP datagram to each address; a drop by the container's own netfilter rules makes `sendto()` fail with EPERM, which nothing else causes. If any address is not dropped, the runner sends `result` with status `error`, does not start Bob, and exits with code 2.

`memory` (optional; absent or `[]` without memory stores): `[{"store_id", "name", "access", "description", "instructions", "files"}]`, at most 8 stores. `name` matches `^[a-z0-9][a-z0-9-]{0,62}$`, `access` is `read_write` or `read_only`, `description` (at most 2,000 characters) and `instructions` (at most 4,096) are text or null, and `files` is the number of `memory_file` messages that follow for that store (0 to 2,000). Names and store ids are unique.

When stdin closes (end of file) or the container gets SIGTERM, the runner also stops the turn the same way. This is how a dead host, `stop` and `rm -f` end a turn.

## Runner to host

| `type` | Fields | Meaning |
|---|---|---|
| `ready` | `protocol`, `runner` (version), `fake` (bool) | The runner started. The host checks `protocol`. |
| `text` | `text` | A chunk of Bob's answer. |
| `plan` | `entries`: `[{content, status}]` | Bob's whole current plan. Each one replaces the previous one. |
| `tool_call` | `tool_call_id`, `tool`, `input`, and `subagent` for a subagent's call | Bob started a tool call. |
| `tool_result` | `tool_call_id`, `tool`, `output`, `is_error`, and `subagent` for a subagent's call | The tool call ended. |
| `message` | `text`, `subagent` | A whole message of one of Bob's subagents. |
| `subagent` | `subagent` (`{name, call_id}`), `subagent_id`, `stop_reason`, `is_error`, `duration_ms`, `num_turns`, `num_tool_calls`, `cost` | How a subagent of the turn ended, at the end of the turn. |
| `usage` | `cost` | The cost of the turn, once, at the end. |
| `session_data` | `data` | The session's record changed (the runner sends the whole record). |
| `approval_request` | `id`, `tool`, `input`, `native`, and `subagent` (`{name, call_id}`, either null when unknown) when a subagent asks | Bob asks for approval of a tool call. The runner waits for `approval` with the same `id`. |
| `memory_change` | `store_id`, `path`, `content` | A changed memory of a `read_write` store, after Bob stopped and before `result`. `content` is null for a deleted file. See "Memory stores". |
| `result` | `status`, `error`, `output`, `session_data`, and `memory` with memory stores | The end of the turn. `status` is `completed`, `cancelled` or `error`. `output` is the per-run output of CONTRACTS section 2 (`stop_reason`, `usage`, `workspace`, and `warnings` or `pushed` when they apply). `error` is the message when `status` is `error`. Only the host's `interrupt` gives `cancelled`: when the runner stops the turn itself (no message for `heartbeat_timeout`, `max_seconds`, SIGTERM, stdin closed), `status` is `error`, `error` says why, and `output.usage` still has Bob's usage. The host checks every field (`protocol.check_report`): `output.usage` has `cost`, `total_cost`, `num_turns`, `duration_ms` and `num_tool_calls`, each a finite number of 0 or more and never null; `num_turns` (model requests) and `num_tool_calls` are whole numbers. A result that breaks a rule fails the turn. |

`text`, `plan`, `tool_call`, `tool_result`, `message`, `subagent` and `usage` are the event dicts that `bobos_agent.turn.Turn.events()` yields, unchanged. `subagent` on an event is `{name, call_id, at}`: the subagent's name, the `tool_call_id` of the `spawn_subagent` call that started it, and when Bob recorded the event (ISO 8601 UTC, or null).

The host checks every message the same way (`protocol.check_report`). What it does with a message that breaks a rule depends on the message:

- `text`, `plan`, `tool_call`, `tool_result`, `message` and `subagent` only feed the session log. The host keeps a shortened copy (`protocol.salvage_report`): text is cut at its limit and marked ` [cut by Bob OS]`, a tool call id over its limit becomes `bobos-cut-<digest>` in the call and in its result, and an input that cannot be shown becomes a note. A plan, or text that is not text, is left out. The turn goes on, and `turn.completed` carries a warning for each change (at most 20).
- `usage`, `session_data`, `approval_request` and `result` control the turn. One that breaks a rule fails the turn.

The host maps them to Agno run events: `text` to `RunContentEvent`, `plan` to the `bob_plan` `CustomEvent`, `tool_call` and `tool_result` to `ToolCallStartedEvent` and `ToolCallCompletedEvent`, and `usage` to the run's metrics. A subagent's work (`message`, `subagent`, and `tool_call` or `tool_result` with `subagent`) becomes the `bob_subagent` `CustomEvent` (`metadata: {"name", "event"}`), not a tool call of the run. An `approval_request` pauses the Agno run (`RunPausedEvent`) until a continuation gives the decision.

## Memory stores

CONTRACTS section 6 describes the stores; `bobos_agent.memory` places and reads them.

Host to runner. Right after `turn`, the host sends one `memory_file` message for each memory of each store in `turn.memory`: `{"type": "memory_file", "store_id", "path", "content"}`. `path` starts with `/` and has segments of `[A-Za-z0-9._-]+`, no segment `.` or `..` and none that starts with `.bobos`, at most 512 characters and 16 segments. `content` is UTF-8 text of at most 100 KB (102,400 bytes). The runner reads them all before it checks the firewall and starts Bob. `ping` and `approval` messages can come between them and are ignored. `interrupt` gives `result` with status `cancelled` and exit code 0; end of input, or no message for `heartbeat_timeout`, ends the runner with exit code 0 and no result. A `memory_file` that breaks a rule (an unknown store, a bad path or content, a path twice, more files than `files` says) gives `result` with status `error` ("The memory stores could not be received: ...") and exit code 2. Bob does not start.

In the sandbox, each store is the folder `<workspace>/.bobos/memory/<name>/`, with the marker `.bobos-memory-store` (`{"store_id", "access", "given": {path: sha256}}`) and the rule `$HOME/.bob/rules/bobos-memory.md`. `.git/info/exclude` lists `.bobos/memory/`, and the runtime's commit leaves the folder out also when Bob removed that line or staged it, so memory is never in the session branch, `changed_files` or `patch`. At turn start a change that an earlier turn left is kept when the store still has the old content of that path; else the store wins and the path is a conflict. A file that already holds the store's content is no conflict. A read-only store is always reset to the store. During the turn, a built-in PreToolUse hook refuses Bob's edit tools on a path in a read-only store folder or on a marker file. After the runner has sent a store's `memory_change` messages (and the host is not gone: stdin closed, no message for `heartbeat_timeout`, SIGTERM), it puts them in that store's marker `given` (the sha256 of the content as sent; a deleted path is dropped). The store's content at the next turn start then wins without a conflict, also when the server saved something else (it redacted or refused the change). A turn that ends before it reports leaves the marker as it was, so its changes stay left changes.

Runner to host. After Bob stops (also after an error or an interrupt), the runner sends one `memory_change` for each changed path of a `read_write` store, then `result` with `memory`: `{"conflicts": [{"store_id", "path"}], "refused": [{"store_id", "path", "reason"}], "skipped": [{"store_id", "reason"}]}`. A changed path is one whose content differs from what the host sent, is new, or is gone. The runner reads only regular files, opened with `O_NOFOLLOW`, and never follows a link. Reasons for a refused file: `not a regular file`, `larger than 100 KB`, `not UTF-8 text`, `invalid path`, `read_only` (any changed file in a read-only store; no content is sent), and `store_full` (more than 2,000 new or changed files in one store, or more than 20,000 entries in the folder; then the path is `/` and no file counts as deleted). A store whose folder or marker is missing is skipped (`the store folder is missing`, `the marker file is missing`). Limits: at most 100 refused files per store (the rest are not listed), 2,000 conflicts in all, and a refused path is cut at 1,024 characters.

The host checks every `memory_change` (`protocol.check_report`): a valid path, content within the limits or null, a store the turn has, a path at most once, a deleted path only if the host sent that file, at most 2,000 new or changed files per store. One that breaks a rule fails the turn. The run output still has `memory` with the changes that passed: the runner counts every change it sent as saved. `NativeBobAgent` returns the changes and the notes in the run output (metadata `bobos`) beside `workspace`: `memory: {"changes": [{"store_id", "path", "content"}], "conflicts", "refused", "skipped"}`, with `redact` applied as to the rest of the output. Without memory stores, the turn has no `memory`, no `memory_file` or `memory_change` is sent, and neither the result nor the output has `memory`.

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
