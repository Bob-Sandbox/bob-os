# Run sessions

A session gives an agent one task. This guide starts a review session with the `pr-reviewer` example, follows it, answers an approval, reads the result and pushes the branch. Every option is in the [CLI reference](../reference/cli.md).

You need a running Bob OS, the `bobos` CLI, a `BOB_API_KEY` in the vault, and the `pr-reviewer` agent: `bobos apply examples/pr-reviewer --yes`. In a [project](projects-and-members.md) with several members, store your own key with `bobos secrets set BOB_API_KEY --mine`: your sessions then run with it.

## Start a session

Start the review and attach your terminal to it:

```bash
bobos sessions start pr-reviewer \
    --repo https://github.com/octocat/Hello-World \
    --title "Review the latest commit" \
    --message "Review the most recent commit" \
    --connect
```

| Option | Meaning |
|---|---|
| `-m, --message <text>` | The first message: the task. Required. |
| `--repo <url>` | An HTTPS git repository to clone into the workspace. Only `https://` URLs are accepted, so that a `GIT_TOKEN` never travels unencrypted. The URL must not contain a user name or password. |
| `--ref <ref>` | The branch, tag or commit to check out. Needs `--repo`. Default: the repository's default branch. |
| `--push <rule>` | What Bob may push: `branches` (default), `session`, `all` or `off`. Needs `--repo`. See [Push and pull requests](#push-and-pull-requests). |
| `--read-only` | The same as `--push off`. |
| `--env <environment>` | The environment. Default: `default`. |
| `--title <title>` | A title for lists. Default: the first line of the message. |
| `--agent-version <n>` | An older version of the agent. Default: the newest. |
| `--memory <store>[:read_only]` | Attach a memory store, so that Bob keeps what it learns for later sessions. Read and write by default. Repeatable, at most 8. See [Memory stores](memory.md). |
| `--connect` | Attach to the session at once. |

Without `--connect`, the command prints the session id and returns:

```text
Success: Started session sesn_df958710ef114d35bb85453a (running).

  bobos sessions connect sesn_df958710ef114d35bb85453a    follow it, talk to it, approve actions
  bobos sessions result sesn_df958710ef114d35bb85453a     the answer and the changes
```

The session runs on the server. You can close the terminal at any time.

### The repository and the session branch

On the first turn, the sandbox clones the repository into `/workspace/repository`, checks out `--ref`, and creates the branch `bobos/<id>`, where `<id>` is the first 8 characters of the session id after `sesn_`. Bob works on that branch. The branch that `--ref` names (or the default branch) is the session's start branch. Without `--repo`, Bob works in an empty `/workspace`, which Bob OS makes a git repository so that the changes can be reported.

## Follow and talk: `connect`

`bobos sessions connect <session-id>` replays the event log, then follows new events as they come. Bob's text, its plan, each tool call and each state change get one line. A session that waits for an approval looks like this (the commands Bob runs vary):

```text
you> Review the most recent commit
· running
plan:
  [~] Read the latest commit
  [ ] Report the findings
? approval apr_561c5a05649f2d11: execute_command <command>
Allow execute_command <command> (apr_561c5a05649f2d11) ? [y/n]
```

| You see or type | What it does |
|---|---|
| `you>` prompt | The session is idle. Type the next message. |
| `? [y/n]` | Bob waits for an approval. Answer `y` to allow, `n` to refuse. |
| `/interrupt` | Stops the current turn. The session stays. |
| `/result` | Shows the result. |
| `/detach` or Ctrl-C | Leaves. The session continues on the server. |
| `/help` | Lists the commands. |

If the connection drops, `connect` connects again from the last event it saw. Without a terminal, `connect` prints plain lines, sends each line of stdin as a message when the session is idle, and returns when the session is idle and stdin has ended.

## Use a session from an ACP client

`bobos acp` lets an Agent Client Protocol (ACP) client, such as `acpx` or an editor, start or join a session. The client starts `bobos acp` as its agent and talks to it on stdin and stdout, and `bobos acp` passes everything on to the server with your stored login.

```bash
# Join a session that exists
acpx --agent 'bobos acp --session <session-id>' exec 'What did you change so far?'

# Start a new session: the first prompt is its first message
acpx --agent 'bobos acp --agent pr-reviewer --repo https://github.com/acme/shop-api' exec 'Review pull request 42'
```

The client sees Bob's text, plan and tool calls as they happen. It answers approvals, so `acpx --approve-all` allows each one and `acpx --deny-all` refuses each one. A cancel in the client interrupts the turn, but a client that quits does not: the session goes on. Events that ACP has no form for, such as a pushed branch, reach the client as `_bobos/event` notifications, and the answer to each prompt carries the turn's result under `_meta.bobos`.

Bob works in the session's sandbox, not in the client's folder. ACP names a session before its first message, so a new session first gets an id that starts with `pending_`. Its first prompt starts the real session, and `bobos acp` keeps the link in `~/.bobos/acp-sessions.json`, so the client can use the same id again later on this machine.

## Send a message without connecting

`bobos sessions send <session-id> "<text>"` sends one message to an idle session. Bob keeps the earlier turns. While a turn runs, the message is refused with `The session is working on a turn`.

## Who can send messages

A turn runs with the Bob API key of the member who started the session. For this reason only that member can send a message to the session or push its branch. Another member, an admin and the installation key are refused:

```text
Error: Only eve, who started this session, can send messages to it: a turn uses that member's Bob API key.
```

Every member of the project can see the session, its events and its result. The starter and every admin can interrupt it, answer its approvals and archive it. See [Projects and members](projects-and-members.md#who-can-do-what).

`bobos sessions list` shows who started each session in the column `BY`. `bobos sessions list --mine` shows only the sessions that you started.

## Approvals

An agent with `approval: ask` (the default) stops before an action that Bob wants approved. The session becomes `idle` with the reason `awaiting_approval`. The approval waits until someone answers.

Answer in `connect` with `y` or `n`, or by id. `bobos sessions get` shows the pending id:

```bash
bobos sessions get sesn_df958710ef114d35bb85453a
```

```text
State:        idle (awaiting_approval)
...
approval apr_561c5a05649f2d11: execute_command {"command":"echo approved"}
```

```bash
bobos sessions approve sesn_df958710ef114d35bb85453a apr_561c5a05649f2d11
```

```text
Success: Allowed apr_561c5a05649f2d11. Session sesn_df958710ef114d35bb85453a is running.
```

`bobos sessions deny <session-id> <approval-id>` refuses. Bob continues without that action. In the console, **Allow** and **Deny** appear on the Home page and in the session view.

## Stop a turn

```bash
bobos sessions interrupt <session-id>
```

The turn stops and the session becomes `idle` with the reason `interrupted`. The workspace keeps what Bob changed until then. Send a new message to continue.

## Restart a session

Restart a session that is stuck or that failed, or move it to a newer agent version. It stays the same session:

```bash
bobos sessions restart <session-id> --agent-version latest --message "Go on with the review"
```

- A running turn is interrupted first.
- Bob OS clears what a failed turn left behind: a run that is still held, and leftover sandbox containers. The workspace and Bob's conversation stay.
- With `--agent-version` (a number or `latest`), the session uses that version from the next turn. The event log records the change. Bob keeps the conversation, and the new version's instructions and tools apply from the next turn.
- The session becomes `idle` with the reason `restarted`. With `--message`, a turn starts at once.

The member who started the session or an admin can restart it. Only the member who started it can add `--message`, because the turn spends that member's Bob API key. An archived session cannot be restarted: its workspace is gone.

## The event log

`bobos sessions events <session-id>` prints the whole log in order: your messages, Bob's messages and plan, tool calls and results, approvals, state changes and the usage of each turn. `--after <seq>` starts after an event number. `--follow` keeps printing new events; when piped, it prints one JSON event per line.

## The result and the patch

```bash
bobos sessions result <session-id> --patch
```

```text
session sesn_df958710ef114d35bb85453a: idle (end_turn)
Answer:
<Bob's last message>

Usage: total $0.00, 1 model turn, 2 tool calls, 79.8s
Branch: bobos/df958710 at 64b1691b7900
Changes: 2 files
  A approved-1.txt
  A fake-1.txt

diff --git a/approved-1.txt b/approved-1.txt
...
```

- **Answer** is Bob's last message.
- **Changes** are all changes since the session started, not only the last turn. Bob OS commits them on the session branch after each turn.
- **The patch** is the git diff from the start of the session. It is cut at 256 KB.

Save the patch and apply it to your own clone with `git apply`.

## Push and pull requests

Bob pushes its work itself, with a plain `git push`, and opens a pull request on GitHub with `bobos-pr create`. Ask for it in the message, for example "Fix the type error, commit it to a new branch, push it and open a pull request". Store a git token that can push to the repository once:

```bash
bobos secrets set GIT_TOKEN
```

The token stays outside the sandbox: a git proxy beside each turn adds it to the session repository's requests. The push rule of the session says what Bob may push:

| `--push` | Bob may push |
|---|---|
| `branches` (default) | Any branch except the start branch. No tags, no deletes. |
| `session` | Only the session branch `bobos/<id>`. No delete. |
| `all` | Whatever the token permits. |
| `off` (`--read-only`) | Nothing. No pull requests either. |

A refused push fails in git with a message that starts with `Bob OS:`, so Bob can push to another branch instead:

```text
remote: Bob OS: this session cannot push to main, the branch it started from. Push to a different branch.
 ! [remote rejected] HEAD -> main (Bob OS: this session cannot push to main, the branch it started from. Push to a different branch.)
```

`bobos-pr create --title <title> [--body-file <file>] [--base <branch>] [--head <branch>] [--draft]` opens a pull request from a branch the rule allows (default: the current branch into the start branch) and prints its URL; `bobos-pr list` and `bobos-pr view <n>` show pull requests. Pull requests work on github.com and GitHub Enterprise. The session log shows each push (`pushed`, with a compare link for a new GitHub branch), each refused push and each pull request.

`bobos sessions push <session-id>` commits pending changes and pushes the session branch through the same proxy, without asking Bob. It fails for a read-only session (`push_not_allowed`) and for a session without a repository (`The session has no repository to push to`).

## Fork a session

Fork a session to go on from where it is in a new session, and keep the original as it is. For example, try a newer agent version, or try another approach:

```bash
bobos sessions fork <session-id> --agent-version latest --message "Try again with the new checklist"
```

The new session gets:

- The same agent, environment, repository, push rule and memory stores. `--agent-version` (a number or `latest`) and `--env` change the agent version and the environment. By default the fork uses the original's version.
- A copy of the workspace, with every change and every uncommitted file. The fork works on its own branch, `bobos/<first 8 characters of its id>`, which starts where the original's branch is.
- A copy of Bob's conversation, so Bob remembers the earlier turns. With `--empty`, Bob starts a new conversation on the copied workspace.
- An event log of its own. Its first event says which session it was forked from. The original's log gets an event that names the fork, unless the original is archived: then `ended` stays its last event.
- Usage and limits from zero.

Memory stores are attached, not copied: both sessions read and write the same stores.

Without `--message`, the fork is `idle` and waits for your first message. With `--connect`, the CLI attaches to it.

You can fork a session that is `idle`, but not one that is running or that waits for an approval. You can also fork an archived session while its workspace still exists. Archiving normally deletes the workspace, so this is rare.

Any member of the project can fork a session, also one that another member started. The fork is your session: it uses your secrets and your `BOB_API_KEY`.

Bob OS copies no secret from the vault. The copied workspace and conversation can still contain a secret value that Bob saw in the original session, for example in the output of a command. The fork's event log and patch hide the member secrets of everyone who started a session in the chain of forks. Bob in the fork can still read such a value from a copied file or from the copied conversation.

## Archive a session

```bash
bobos sessions archive <session-id>
```

The session becomes `ended` with the reason `archived`. Its two volumes are deleted, so the workspace is gone. The event log and the result stay readable.

## Delete a session

Delete a session to remove it completely, for example a test session or one that logged something it should not have:

```bash
bobos sessions delete <session-id>
```

The CLI asks you to confirm; `--yes` skips the question. A session that is still working is archived first. Then its workspace, its event log, its result and Bob's stored conversation are removed, and the session no longer appears in `bobos sessions list`. This cannot be undone. The usage report keeps the session's count, turns and cost, without any of its content. The branch that the session pushed to your repository stays there.

Only the member who started the session or an admin can delete it.

## States and reasons

| State | Reason | Meaning |
|---|---|---|
| `running` | | A turn is working. |
| `idle` | `end_turn` | Bob finished the turn. |
| `idle` | `awaiting_approval` | Bob waits for an Allow or Deny. |
| `idle` | `limit` | A `max_turns` or `max_cost` limit stopped the turn. |
| `idle` | `interrupted` | You stopped the turn, or an operator stopped the sandbox. |
| `idle` | `restarted` | You restarted the session (`bobos sessions restart`). Send a message to continue. |
| `idle` | `error` | The turn failed, or the server restarted during the turn or while an approval waited (`The server restarted during the turn; send a message to continue`). `bobos sessions events` shows the error. Send a message to try again. |
| `ended` | `archived` | The session is closed for good. |

## Limits

The agent's `limits` stop a turn that uses too many model requests (`max_turns`) or too many Bobcoins (`max_cost`). The session becomes `idle` with the reason `limit`, and the event log says which limit. Each limit is for the whole session, not for one turn: every turn adds to the session's totals. When a session has used up a limit, the next message ends at once with the reason `limit`, and Bob does not start. Start a new session to go on. `bobos sessions get <id>` shows the totals under `usage`.

## What survives between turns

Each turn runs in a new container. Two volumes carry the session from turn to turn:

| Kept | Lost |
|---|---|
| The workspace, `/workspace`, with the repository and every change | Software that Bob installed outside the workspace, for example with `apt-get` |
| Bob's home folder, with Bob's own record of the conversation | Files in `/tmp` and other folders outside the two volumes |
| The event log, in the database | Running processes, such as a dev server Bob started |

Put tools that Bob needs in every turn into the [environment](configure-an-environment.md).

## Next steps

- [Memory stores](memory.md): let an agent keep what it learns from one session to the next.
- [Secrets](secrets.md): `BOB_API_KEY`, `GIT_TOKEN` and redaction.
- [Projects and members](projects-and-members.md): give a team its own project, and a key to each member.
- [The console](console.md): follow sessions and answer approvals in the browser.
- [CLI reference](../reference/cli.md): every command and option.
