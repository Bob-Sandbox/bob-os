# Use Bob OS from an ACP client

Bob OS can show a session to any Agent Client Protocol (ACP) client as an agent. At the end of this guide you have started a Bob OS session from `acpx` and sent it a second prompt. The guide then shows how to hold a longer conversation, and how approvals, cancel and scripted output work. `bobos acp` is a prototype, so its options and output can still change.

## How it works

ACP is the open protocol that editors and tools use to talk to a coding agent. An ACP client starts the agent as a program and exchanges messages with it. [acpx](https://acpx.sh) is an ACP client for the command line, which makes it a simple way for a script, or for another agent, to give work to Bob.

`bobos acp` is the program that the client starts. It translates between ACP and the Bob OS API, with your stored login:

```mermaid
flowchart LR
    C["ACP client<br>(acpx, an editor, another agent)"] -- ACP --> B["bobos acp"]
    B -- "Bob OS API" --> S["Bob OS server"]
    S --> X["Sandbox: Bob works here"]
```

Bob works in the session's sandbox, not in the folder where the client runs. You get the changes as for any session: a patch, a pushed branch or a pull request.

## What you need

- A running Bob OS and a login: `bobos status` answers.
- A `BOB_API_KEY` in the vault: `bobos secrets list` shows it.
- The `hello` example agent. From the root of the Bob OS repository: `bobos apply examples/hello --yes`.
- A `bobos` that has the command: `bobos acp --help` prints its options.
- acpx, which needs Node.js 22.13 or later: `npm install -g acpx@latest`.

## Start a session

Tell acpx to use `bobos acp` as its agent, and give it a task:

```bash
acpx --approve-all --agent 'bobos acp --agent hello' \
    exec 'Write a file named hello.txt that says hello from Bob OS, then tell me what you did in one sentence.'
```

The whole `bobos acp` command is one quoted string after `--agent`. Inside it, `--agent hello` names the Bob OS agent, and the prompt becomes the first message of a new session. `exec` sends this one prompt and returns when the turn ends. `--approve-all` lets acpx allow the file write; see [Approvals](#approvals).

acpx prints Bob's work as it happens and ends with the stop reason:

```text
[tool] write_file /workspace/hello.txt (completed)
  kind: edit
  input: /workspace/hello.txt
  output:
    Created file: hello.txt

I created hello.txt in the workspace root, containing the line "hello from Bob OS".

[done] end_turn
```

The lines `[client] _bobos/event` between them are Bob OS events that ACP has no form for, such as a change of state.

The session is now in Bob OS like any other. Find its id:

```bash
bobos sessions list --mine
```

The newest session is the first row. Its state is `idle` when the turn has ended.

A new session takes the same options as `bobos sessions start`, inside the quoted command: `--repo`, `--ref`, `--push`, `--read-only`, `--env`, `--title`, `--agent-version` and `--memory`. To use a server that is not your current one, write `bobos --server <name> acp ...`.

## Join a session

To talk to a session that exists, give its id with `--session` in place of `--agent`:

```bash
acpx --approve-all --agent 'bobos acp --session <session-id>' \
    exec 'In one sentence, what did you change so far?'
```

Replace `<session-id>` with the id from the list. Bob answers with the earlier turns in mind. The session must be `idle`: while a turn runs, the prompt is refused with `The session ... is busy with another turn`.

## Keep a conversation

With `exec`, acpx does not remember the session, so each later prompt needs the session id. acpx can remember it for you: create an acpx session first, then send prompts without `exec`:

```bash
A='bobos acp --agent hello --title "ACP demo"'
acpx --agent "$A" sessions new
acpx --approve-all --agent "$A" 'Write notes.md with three facts about IBM i'
acpx --approve-all --agent "$A" 'Add a fourth fact'
```

Use the same agent command and the same folder each time, because acpx finds its saved session by both. The first prompt starts the Bob OS session, and each later prompt is a new turn of it.

## Approvals

When the agent's `approval` setting is `ask`, the ACP client answers each approval request.

| acpx option | Effect |
|---|---|
| `--approve-all` | Allows every request. |
| `--approve-reads` (default) | Allows reads. Without a terminal, other requests are denied. |
| `--deny-all` | Denies every request. The action fails and Bob continues the turn. |

To let a person decide each request, start the session with `bobos sessions start` and answer in `bobos sessions connect` or the console. See [Run sessions](run-sessions.md).

## Cancel and disconnect

Ctrl-C in acpx, or `acpx --agent "$A" cancel` from another terminal, interrupts the turn. The session stays available.

A client that quits or loses its connection does not stop the session. The turn continues in Bob OS, and you can follow it with `bobos sessions connect <session-id>`.

## Read the output in a script

| Format | Content |
|---|---|
| `--format quiet` | Only Bob's final text. |
| `--format json` | One ACP message per line. |

The last JSON message of a prompt holds the stop reason, the session id and the turn's result:

```bash
acpx --format json --approve-all --agent 'bobos acp --agent hello' exec 'Create hello.txt' \
    | jq -c 'select(.result.stopReason) | {stop: .result.stopReason, session: .result._meta.agentSessionId, usage: .result._meta.bobos.result.usage}'
```

Bob OS events arrive as messages with the method `_bobos/event`.

## Limits

- A client cannot follow a turn that is already running.
- A client is not asked about an approval that was already waiting when it joined. Answer it with `bobos sessions approve` or `deny`.
- acpx on another machine cannot continue a conversation that `sessions new` started here. Join the session there with `--session <session-id>`.
- Fork, restart, push and archive have no ACP form. Use the `bobos sessions` commands.

## Next steps

- [Run sessions](run-sessions.md): results, patches, push and pull requests.
- [Define an agent](define-an-agent.md): the `approval` setting and limits.
- [CLI reference](../reference/cli.md): every option of `bobos acp`.
