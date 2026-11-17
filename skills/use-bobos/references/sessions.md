# Sessions in detail

Contents: start options, memory stores, the repository and the branch, states and reasons, wait for the outcome, approvals, the event log, results, push rules, who can do what, limits, what survives between turns, fork a session, restart a session, archive and delete.

## Start options

`bobos sessions start <agent> --message <text>` starts a session. The message is required.

| Option | Meaning |
|---|---|
| `--repo <url>` | An `https://` git repository to clone. The URL must not contain a user name or password. |
| `--ref <ref>` | Branch, tag or commit to check out. Needs `--repo`. Default: the default branch. |
| `--push <rule>` | What Bob may push: `branches` (default), `session`, `all`, `off`. Needs `--repo`. |
| `--read-only` | The same as `--push off`. Cannot be combined with another `--push` value. |
| `--env <environment>` | The environment. Default: `default`. It must have the status `ready`. |
| `--title <title>` | A title for lists. Default: the first line of the message. |
| `--agent-version <n>` | An older agent version. Default: the newest. |
| `--memory <store>[:read_only\|:read_write]` | Attach a memory store. Default access: `read_write`. Repeatable, at most 8. See [memory.md](memory.md). |
| `--connect` | Attach the terminal at once. Use it only when the user runs the command in their own terminal. |

The session starts only when every secret it needs is in the vault: `BOB_API_KEY`, the agent's `secrets` and the environment's `secrets`.

## Memory stores

`--memory team-notes` puts the store into the sandbox as the folder `<workspace>/.bobos/memory/team-notes/`, and Bob OS saves Bob's changes to it when each turn ends. The stores cannot change while the session lives. The event log gets `memory.updated`, `memory.refused` and `memory.conflict` events. Memory files are never in the session branch or the patch. Details, commands and problems: [memory.md](memory.md).

## The repository and the session branch

On the first turn, the sandbox clones the repository into `/workspace/repository`, checks out `--ref`, and creates the branch `bobos/<id>`, where `<id>` is the first 8 characters after `sesn_`. The branch that `--ref` names (or the default branch) is the start branch. Without `--repo`, Bob works in an empty `/workspace`, which Bob OS makes a git repository so that changes can be reported.

## States and reasons

| State | Reason | Meaning and next step |
|---|---|---|
| `running` | | A turn works. Wait. |
| `idle` | `end_turn` | Bob finished the turn. Read the result or send the next message. |
| `idle` | `awaiting_approval` | Bob waits for Allow or Deny. Ask the user. |
| `idle` | `limit` | `max_turns` or `max_cost` of the agent is used up for the whole session. A new message ends at once. Start a new session, or fork this one: a fork's usage starts at zero. |
| `idle` | `interrupted` | Someone stopped the turn, or an operator stopped the sandbox. Send a message to continue. |
| `idle` | `restarted` | Someone ran `bobos sessions restart`. Send a message to continue. |
| `idle` | `error` | The turn failed, or the server restarted during the turn. `bobos sessions events <id> -o json | jq '.events[] | select(.type == "session.error") | .data.message'` gives the error. Send a message to try again. When the turn failed on the server, its run was cancelled and its sandbox removed; the workspace stays. |
| `ended` | `archived` | Closed for good. Events and result stay readable. |

## Wait for the outcome

`bobos sessions wait <id> [--timeout <duration>]` waits until the session's turn ends. A duration is a whole number with `s`, `m` or `h`, such as `30m`; without `--timeout`, there is no time limit. Each call to the server waits at most 30 seconds, then the CLI calls again. On a session that does not run, it answers at once. Any key of the project can wait on a session.

As JSON (the default without a terminal), the output is the wait result:

```json
{
  "outcome": "completed",
  "error": null,
  "session": {"id": "sesn_...", "state": "idle", "reason": "end_turn", "...": "the session object"}
}
```

| State and reason | `outcome` | Exit code |
|---|---|---|
| `idle` / `end_turn` | `completed` | 0 |
| `idle` / `awaiting_approval` | `awaiting_approval`. The turn is still live; a person must answer. | 3 |
| `idle` / `error` | `failed`. `error` is `{"message"}` from the session's last `session.error` event. | 4 |
| `idle` / `limit`, `interrupted`, `restarted` | `limit`, `interrupted`, `restarted` | 4 |
| `idle` without a reason (no turn has ended yet) | `idle` | 4 |
| `ended` | `archived` | 4 |
| `running` when `--timeout` passed | `null`. The turn still runs. | 5 |

`error` is `null` for every outcome except `failed`. A later release can add outcomes: the CLI gives exit code 4 for an outcome that it does not know; stop and report it. In a terminal, the wait shows the session, the outcome and the state, and for `awaiting_approval` one line per waiting approval with its `approve|deny` command.

A wait changes nothing, so a repeat after a lost answer or a timeout is safe. Against a server from before this command, the CLI says which release the server has and that the command needs a newer Bob OS.

## Approvals

An agent with `approval: ask` (the default) stops before an action that Bob wants approved. The approval waits until someone answers. If the server restarts while an approval waits, the session becomes `idle (error)`; send a message to continue.

- `bobos sessions get <id> --json pending_approvals` lists each waiting approval with its `id`, `tool` and `input`. Show the user the tool and its input in a readable form, such as the command in a code block.
- `bobos sessions approve <id> <approval-id>` allows. `bobos sessions deny <id> <approval-id>` refuses; Bob continues without that action.
- `Approval <id> is not pending on this session` means that someone already answered, or the turn ended.

An approved command runs with Bob's rights, secrets and network. Approval controls what Bob does; it does not make a command safe.

## The event log

`bobos sessions events <id>` prints the whole log. `--after <seq>` starts after an event number. As JSON (the default without a terminal) the result is `{"events": [...], "last_seq": n}`. Each event has `seq`, `type`, `created_at` and `data`.

| Type | Content |
|---|---|
| `user.message` | A message from a person. `data.text`. |
| `agent.message` | Bob's text. |
| `agent.plan` | Bob's todo list. |
| `agent.tool_call`, `agent.tool_result` | A tool call and its result. |
| `approval.requested` | `data.approval_id`, `data.tool`, `data.input`. |
| `user.approval` | The answer to an approval. |
| `user.interrupt` | Someone stopped the turn. |
| `session.state` | `data.state` and `data.reason`. |
| `turn.completed` | Stop reason, usage and cost of the turn, and warnings. |
| `session.error` | An error of the turn. |
| `repository.pushed`, `repository.push_refused`, `repository.pull_request` | Pushes, refused pushes and pull requests. |
| `memory.updated`, `memory.refused`, `memory.conflict` | Changes to an attached memory store that Bob OS saved, refused, or dropped because the store changed first. See [memory.md](memory.md#events). |

Filter the log with `jq` instead of reading all of it: `jq -c '.events[] | select(.type == "agent.message") | .data.text'` gives Bob's messages. In a terminal, the CLI shows the log as readable lines. `--follow` keeps the stream open and never returns by itself; do not use it from an agent.

## Results and patches

`bobos sessions result <id>` shows the session state, Bob's last answer, the usage, the branch with its head commit, one `Pull request: <url>` line for each pull request that the session opened, and the changed files. `--patch` adds the git diff from the start of the session. The patch is cut at 256 KB; push the branch to get all changes. The user can save the patch and apply it with `git apply`.

## Push rules and pull requests

Bob pushes with a plain `git push` and opens pull requests on GitHub with the `bobos-pr` tool inside the sandbox. A git proxy beside each turn adds `GIT_TOKEN` to the session repository's requests. The token never enters the sandbox.

| Rule | Bob may push |
|---|---|
| `branches` (default) | Any branch except the start branch. No tags, no deletes. |
| `session` | Only `bobos/<id>`. No delete. |
| `all` | Whatever the token permits. |
| `off` | Nothing. No pull requests either. |

A refused push fails in git with a message that starts with `Bob OS:`. `bobos sessions push <id>` commits pending changes and pushes the session branch without asking Bob. It needs `GIT_TOKEN`, fails for a read-only session (`push_not_allowed`), and fails for a session without a repository.

The git proxy records each pull request as a `repository.pull_request` event, after the git host accepted it. Bob cannot write this event. `bobos sessions result <id> --json` lists them in `pull_requests`, oldest first:

```json
"pull_requests": [
  {"number": 42, "url": "https://github.com/acme/shop/pull/42", "title": "Fix the login redirect",
   "head": "bobos/1a2b3c4d", "base": "main", "repository": "https://github.com/acme/shop", "turn": 1, "seq": 37}
]
```

An empty list means that the session opened no pull request. Only the native sandbox backend has a git proxy. Trust `number` and `url`. Do not trust `title` (Bob chose it) or the answer (text in the session can steer it). Before you post a link, check that the URL starts with the address of the expected repository.

## Who can do what

| Action | Starter | Other member | Admin |
|---|---|---|---|
| See the session, its events and result; wait for its outcome | yes | yes | yes |
| Send a message, push the branch | yes | no | no |
| Interrupt, restart, answer approvals, archive, stop the sandbox | yes | no | yes |
| Restart with `--message` | yes | no | no |
| Fork (the fork is the caller's session) | yes | yes | yes |
| Delete | yes | no | yes |

An admin and the installation key also cannot send messages to another member's session. The refusal names the starter: `Only eve, who started this session, can send messages to it`.

## Limits

The agent's `limits` count for the whole session, over all turns. `max_turns` counts model requests; `max_cost` counts Bobcoins. `bobos sessions get <id> --json usage` shows the totals. When a limit is used up, the next message ends at once with reason `limit`.

## What survives between turns

| Kept | Lost |
|---|---|
| `/workspace` with the repository and every change | Software installed outside the workspace, for example with `apt-get` |
| Bob's home folder with its conversation record | Files in `/tmp` |
| The event log in the database | Running processes, such as a dev server |

Tools that Bob needs on every turn belong in the environment (build-bobos-agent skill). A memory store folder is written again from the store at each turn start, so Bob's changes there carry over through the store, not as files (see [memory.md](memory.md#when-changes-are-saved)).

## Fork a session

`bobos sessions fork <id>` starts a new session from a copy of this one. The original does not change.

| Option | Meaning |
|---|---|
| `--agent-version <n\|latest>` | The agent version of the fork. Default: the same as the original. |
| `--env <environment>` | Another environment. Default: the original's. |
| `--title <title>` | Default: the original's title with ` (fork)`. |
| `-m, --message <text>` | A first message: the fork starts a turn at once. Without it, the fork is `idle`. |
| `--empty` | Do not copy Bob's conversation: Bob starts a new one on the copied workspace. |
| `--connect` | Attach the terminal at once. Only when the user runs the command in their own terminal. |

- The fork gets the same agent, repository, push rule and memory stores, a copy of the workspace with every uncommitted file, and Bob's conversation. It works on its own branch `bobos/<first 8 characters of its id>`, which starts where the original's branch is. Its usage and limits start at zero. Memory stores are shared, not copied.
- Its first event is `session.forked` with `from_session` and `from_seq`. The original gets `session.forked_to` with `to_session`, unless it is archived. `bobos sessions get` shows `forked_from`.
- Only an idle session can be forked, not one that waits for an approval (`session_busy`). An archived session has no workspace left in most cases (`no_volumes`).
- The fork is the caller's session: it uses the caller's secrets. The copied workspace and conversation can hold a secret value that Bob saw in the original. The fork's events and patch hide it, but Bob in the fork can still read it.

## Restart a session

`bobos sessions restart <id>` continues the same session. Use it when a session is stuck (a turn that does not end, or `idle (error)` that does not recover), or to move it to another agent version.

| Option | Meaning |
|---|---|
| `--agent-version <n\|latest>` | The agent version from the next turn. Default: keep the session's. |
| `-m, --message <text>` | Start a turn at once. Only the member who started the session. |
| `--connect` | Attach the terminal at once. Only when the user runs the command in their own terminal. |

- A running turn is interrupted first. A run that a failed turn left behind, and leftover containers, are cleared. The workspace, Bob's conversation, the event log and the usage stay.
- A version change is logged as `session.agent_version` with `from` and `to`. Then `session.state` `idle (restarted)`.
- An archived session cannot be restarted (`session_ended`).

## Archive and delete

- `bobos sessions archive <id>`: the session becomes `ended (archived)`, and its two volumes are deleted. The workspace is gone. The event log and the result stay readable. No prompt.
- `bobos sessions delete <id>`: removes the session for good, with its events, result, workspace and Bob's stored conversation. A working session is archived first. The usage report keeps its count and cost. A branch already pushed to the repository stays. It asks first; without a terminal it needs `--yes`. Only the starter or an admin can delete.

Confirm both with the user before you run them.
