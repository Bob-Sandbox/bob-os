# Use a session from an ACP client (`bobos acp` and acpx)

Contents: what `bobos acp` is, before you start, start a new session, join a session, keep a conversation, read the output, approvals, cancel and disconnect, exit codes and errors, limits.

## What `bobos acp` is

The Agent Client Protocol (ACP) is the open protocol that editors and tools use to talk to a coding agent. `bobos acp` makes a Bob OS session look like an ACP agent: an ACP client starts `bobos acp` as a child process and talks to it on stdin and stdout, and `bobos acp` passes each request to the Bob OS server with the stored login. It is a prototype, so its options and output can still change, and a released `bobos` may not have it yet: check with `bobos acp --help`.

[acpx](https://acpx.sh) is a command-line ACP client. Use it when another agent or a script should give work to a managed Bob session and read the answer, or when one tool should drive Bob OS and other agents the same way. For work that only needs Bob OS, the `bobos sessions` commands in [sessions.md](sessions.md) are simpler.

Bob works in the session's sandbox, not in the folder where acpx runs. `bobos acp` ignores the client's working folder and its MCP servers. The changes leave the sandbox as for any session: `bobos sessions result`, a patch, a pushed branch or a pull request.

## Before you start

- acpx needs Node.js 22.13 or later: `npm install -g acpx@latest`, then `acpx --version`.
- The agent must exist and `BOB_API_KEY` must be in the vault, as for `bobos sessions start`.
- `bobos acp` needs `--session <id>` to join a session, or `--agent <agent>` to start one. Never both.
- Name the server inside the agent command with `--server <name>`, because acpx starts `bobos acp` later and from its own process: `bobos --server local acp ...`.

The agent command is one quoted string after `--agent`. Put acpx's own options before it:

```bash
acpx [--format quiet|json] [--approve-all|--deny-all] --agent '<bobos acp command>' <exec|sessions|cancel|prompt text> ...
```

## Start a new session

With `--agent`, the first prompt is the first message of a new Bob OS session. The other options are those of `bobos sessions start`: `--repo`, `--ref`, `--push`, `--read-only`, `--env`, `--title`, `--agent-version` and `--memory`.

```bash
acpx --format quiet --approve-all \
  --agent 'bobos --server local acp --agent pr-reviewer --repo https://github.com/acme/shop-api --title "PR 42"' \
  exec 'Review pull request 42'
```

`exec` runs one prompt and keeps nothing in acpx. The Bob OS session stays: find its id in the JSON output (see "Read the output") or with `bobos sessions list --mine --json id,title,state`.

## Join a session

With `--session`, acpx talks to a session that exists. The new-session options are not allowed.

```bash
acpx --format quiet --agent 'bobos --server local acp --session sesn_97ae1977298f4d828edea1d5' \
  exec 'In one sentence, what did you change so far?'
```

The session must be idle. While a turn runs, the prompt fails with `The session ... is busy with another turn`.

## Keep a conversation

For several prompts in one Bob OS session, create an acpx session first, then send prompts without `exec`. Use exactly the same agent command each time and run from the same folder, because acpx finds its session by the command string and the folder.

```bash
A='bobos --server local acp --agent acp-writer --title coolness'
acpx --agent "$A" sessions new
acpx --approve-all --agent "$A" 'Write coolness.py that counts the characters of a file'
acpx --format quiet --agent "$A" 'In one sentence, what did you change so far?'
```

A prompt without `exec` and without an earlier `sessions new` fails with `No acpx session found` (exit code 4).

A new session first gets an id that starts with `pending_`, because ACP names a session before its first message and Bob OS starts a session with its first message. The first prompt starts the real session, and `bobos acp` keeps the link in `~/.bobos/acp-sessions.json`. A later acpx run on the same machine continues the same Bob OS session. Another machine cannot: there, join the session with `--session <id>`.

## Read the output

| Format | Content | Use it for |
|---|---|---|
| `--format quiet` | Only Bob's final text. | The answer, in a script or for another agent. |
| `--format json` | One ACP message per line. | Tool calls, the session id, usage, the branch. |
| (default text) | A readable stream. Bob OS events appear as `[client] _bobos/event` lines. | A person at a terminal. |

In JSON output, the answer to the prompt has the stop reason, the real session id and the turn's result:

```bash
acpx --format json --approve-all --agent "$A" exec 'Create hello.txt' \
  | jq -c 'select(.result.stopReason) | {stop: .result.stopReason, session: .result._meta.agentSessionId, usage: .result._meta.bobos.result.usage, branch: .result._meta.bobos.result.workspace.branch}'
```

Other lines to select with `jq`:

| Select | Content |
|---|---|
| `.params.update.sessionUpdate == "agent_message_chunk"` | Bob's text, in `.params.update.content.text`. |
| `.params.update.sessionUpdate == "tool_call"` or `"tool_call_update"` | A tool call: `title`, `kind`, `status`, `rawInput`, `rawOutput`. |
| `.params.update.sessionUpdate == "plan"` | Bob's plan. |
| `.method == "_bobos/event"` | A Bob OS event that ACP has no form for, in `.params._meta.bobos.event`: `repository.pushed`, `repository.pull_request`, `memory.updated`, `session.state` and the others of [sessions.md](sessions.md). |

The stop reason is `end_turn` for a completed turn, `cancelled` for an interrupted or restarted turn, and `max_turn_requests` when the session reached a limit of its agent.

The result has no patch. Get it with `bobos sessions result <id> --patch`.

## Approvals

For an agent with `approval: ask`, `bobos acp` asks the ACP client, and the client's answer is the approval.

| acpx option | Effect |
|---|---|
| `--approve-all` | Allows every request. |
| `--approve-reads` (the default) | Allows read requests. Without a terminal, every other request is denied. |
| `--deny-all` | Denies every request. The tool call fails, Bob continues the turn, and acpx exits with code 5. |

Use `--approve-all` only after the user agrees that Bob may act without a person, as for `approval: auto`. To let a person decide, do not use acpx for that session: start it with `bobos sessions start`, then follow [sessions.md](sessions.md#approvals).

`bobos acp` asks only about approvals that arrive during its own prompt. A session that already waits for an approval must be answered with `bobos sessions approve` or `deny`.

## Cancel and disconnect

- `acpx --agent "$A" cancel`, or Ctrl-C in a running acpx, interrupts the turn. The prompt ends with the stop reason `cancelled`.
- A client that quits or loses its connection does not stop the session. The turn goes on in Bob OS. Follow it with `bobos sessions wait <id>`, or join it again when it is idle.

## Exit codes and errors

These are the exit codes of acpx, not of `bobos`.

| Code | Meaning |
|---|---|
| 0 | The turn ended. Read the stop reason. |
| 1 | An error from Bob OS: a failed turn, a busy session, an unknown agent or session. The message is the Bob OS message. |
| 4 | acpx has no saved session for this command and folder. Use `exec`, or run `sessions new` first. |
| 5 | A permission was denied. The turn itself can still have ended with `end_turn`. |
| 130 | Cancelled with Ctrl-C. |

| Message | Cause |
|---|---|
| `Authentication required: No Bob OS server is selected...` | `bobos acp` found no login. Name the server with `--server`, or the user runs `bobos login`. |
| `Give --session <id> to join a session, or --agent <agent> to start one.` | The agent command has neither option, or both. |
| `The session ... is busy with another turn` | A turn runs. Wait with `bobos sessions wait <id>`. |

## Limits

- No fork, restart, push or archive through ACP. Use the `bobos sessions` commands with the session id.
- A `pending_` id works only on the machine that started the session.
- A client cannot follow a turn that is already running. It gets the busy error; use `bobos sessions wait <id>` or `bobos sessions events <id>`.
- `acpx ... sessions list` shows the caller's Bob OS sessions, but reports the client's folder for each one.
