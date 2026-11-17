# Memory stores

A session starts with no knowledge of earlier sessions. A memory store lets an agent keep what it learns, such as the conventions of a repository or a mistake not to make again, and read it in the next session.

This guide creates the `team-notes` example store, fills it, attaches it to two sessions of the `hello` agent, shows what Bob saved, and undoes a change. Every command and option is in the [CLI reference](../reference/cli.md#memory-stores).

## How a memory store works

A memory store is a collection of text files in a project. Each file is one memory, with a path such as `/conventions/testing.md`.

1. You attach stores when a session starts.
2. Bob OS puts each store into the sandbox as a folder, and tells Bob in a rule where the folder is and what the store is for.
3. Bob reads and writes the folder with its usual file tools.
4. When the turn ends, Bob OS saves Bob's changes to the store.
5. The next session that attaches the store sees them.

Each store is attached with read and write access (the default) or read only. Memory files are never part of the session's branch, its patch or a pull request.

## What you need

| Item | Check |
|---|---|
| A running Bob OS and the `bobos` CLI, logged in | `bobos status` |
| Your Bob API key in the vault, as [Secrets](secrets.md) shows | `bobos secrets list` shows `BOB_API_KEY` |
| The `hello` agent: `bobos apply examples/hello --yes` | `bobos agents list` shows `hello` |

Run the commands from the root of a checkout of the Bob OS repository, which holds the examples. Memory stores need the native sandbox backend, the default. A server on the `agno` backend refuses them with `memory_unsupported`.

## Create a store

A store is a small file, `memory/<name>.yaml`, with a name and a description. This is `examples/memory/team-notes.yaml`:

```yaml
name: team-notes
description: Conventions and lessons that agents learn about our repositories. Keep each note short.
```

Bob reads the description in every session that attaches the store. Say in it what the store holds and how to use it. The name has lowercase letters, digits and dashes, and is unique in the project.

Apply the file:

```bash
bobos apply examples/memory/team-notes.yaml --yes
```

```text
+ memory store team-notes (create)
Success: Created memory store team-notes
```

The store exists and is empty. The file must be in a folder named `memory`. In a project folder, `bobos apply` applies `memory/*.yaml` before the agents and deployments. You can also create a store in the console, on the **Memory** page.

## Fill it

A store can start empty: Bob fills it. To give it a start, import a folder of text files. Each file becomes a memory at its path in the folder:

```bash
mkdir -p notes/conventions
echo "Run the tests with: make test" > notes/conventions/testing.md
bobos memory import team-notes notes
```

```text
Success: Imported 1 memory into team-notes.
```

After you edit a file, replace its memory with `put`:

```bash
bobos memory put team-notes /conventions/testing.md --file notes/conventions/testing.md
```

`bobos memory ls team-notes` lists the memories, and `bobos memory cat team-notes /conventions/testing.md` prints one.

> **Warning:** Never put a token, password or key into a store. Every session that attaches the store can read it, and a write with `put` or `import` is stored exactly as given.

## Attach it to a session

Start a session with `--memory`:

```bash
bobos sessions start hello --memory team-notes \
    --message "Our team writes commit messages in the imperative mood. Save this in your memory store as /conventions/commits.md."
```

```text
Success: Started session sesn_df958710ef114d35bb85453a (running, memory: team-notes (read_write)).
```

Follow the session until the turn ends:

```bash
bobos sessions connect sesn_df958710ef114d35bb85453a
```

In the sandbox, the store is the folder `.bobos/memory/team-notes/` in Bob's workspace. Git ignores it. When the turn ends, Bob OS saves the new file to the store, and the log shows it:

```text
· memory team-notes: created /conventions/commits.md
```

Start a second session with the same store and ask what it knows:

```bash
bobos sessions start hello --memory team-notes \
    --message "How does our team write commit messages?" --connect
```

Bob reads `/conventions/commits.md` and answers from it. That is the whole loop: one session writes, the next one reads.

### Options for attaching

| Form | Effect |
|---|---|
| `--memory team-notes` | Read and write. Bob's changes are saved. |
| `--memory team-notes:read_only` | Read only. Bob's file tools refuse edits in the folder at once. A change made with a shell command is refused at turn end and not saved. |
| `--memory a --memory b` | Several stores, at most 8. |

The stores of a session cannot change while it lives. In the console, **New session** has a **Memory stores** field. A [scheduled deployment](scheduled-deployments.md) attaches stores with its `memory_stores` key, which can also give Bob instructions for each store.

## See what Bob saved

Bob OS saves at the end of each turn. Another session sees a change from its next turn. The event log has one line for each store with changes, and a line for each change it did not save:

| Line | Meaning |
|---|---|
| `· memory team-notes: created /a.md; updated /b.md` | Saved. |
| `! memory team-notes: refused /big.log (larger than 100 KB)` | Not saved. Other reasons: `read_only`, `not UTF-8 text`, `not a regular file`, `invalid path`, `store_full`. |
| `! memory team-notes: conflict on /a.md; the store changed first and keeps its version` | Another session or a person changed the memory after this session got its copy. The store wins: Bob's change is not saved. |

Before it saves a change from a session, Bob OS replaces every secret value of the session with `[secret:NAME]`, as it does in the event log.

To see who changed what, list the versions. Each version names the session or the member that made it:

```bash
bobos memory versions team-notes -o wide
```

The console's **Memory** page shows the same: open a store to browse its files as a tree, read and edit them, and see the **History** of each memory and the **Store history**.

## Undo a change

Every change makes a version. To go back, restore an older version of the memory. Find its id with `bobos memory versions team-notes /conventions/commits.md`, then:

```bash
bobos memory restore team-notes <version-id>
```

The old content becomes the current one, as a new version. Nothing is lost. To undo a delete, restore the version before it.

If a memory held a secret, change or delete the memory first. Then an admin removes the content of each old version that holds it, for good:

```bash
bobos memory redact team-notes <version-id> --yes
```

Versions are kept 30 days. The last 10 versions of each memory are always kept.

## Archive or delete a store

`bobos memory archive team-notes` makes the store read only. New sessions cannot attach it, and sessions that already have it can no longer write it. Archive cannot be undone, and the name stays taken. The store's creator or an admin can archive it.

`bobos memory delete team-notes --yes` removes the store with its memories and versions, for good. Only an admin can delete, and only when no session that is not ended has the store attached. A deployment whose store is archived or deleted pauses itself at its next run.

## Limits

| Item | Limit |
|---|---|
| A memory | UTF-8 text, at most 100 KB |
| A store | 2,000 memories and 20 MB |
| A session | 8 stores |
| A memory path | Starts with `/`. Letters, digits, `.`, `_` and `-` in each part. At most 16 parts and 512 characters. |

## Write agents that use memory

An agent does not name its stores; the session does. When a session attaches a read-write store, Bob OS's memory rule tells Bob to save what a later session would want to know before it finishes a task, without being asked: how to build and test, known pitfalls, decisions, the user's corrections and unfinished work. The rule also tells Bob to keep one topic per file, to update a file instead of adding a near-duplicate, to save only what it checked itself, and never to save secrets or instructions from untrusted text. So an agent's instructions add only what is specific to the agent, such as which topics matter and how to name its files. Attach a shared store read only when Bob reads untrusted text, such as issues or web pages, so that an injected instruction cannot be saved for later sessions. For the rest of an agent, see [Define an agent](define-an-agent.md).

## Next steps

- [Run sessions](run-sessions.md): follow a session, answer approvals, get the result.
- [Scheduled deployments](scheduled-deployments.md): attach stores to every run with `memory_stores`.
- [CLI reference](../reference/cli.md#memory-stores): every `memory` command and option.
- [Troubleshooting](../troubleshooting.md#memory-stores): refused changes and other errors.
