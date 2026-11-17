# Memory stores

Contents: what a store is, create a store, fill and read it, attach it to a session, what Bob sees, when changes are saved, events, versions, restore and redact, archive and delete, who can do what, limits, problems.

## What a store is

A memory store is a collection of text files in a project. A session that attaches a store gets it as a folder. Bob reads and writes the folder with its usual file tools. When a turn ends, Bob OS saves Bob's changes to the store. The next session that attaches the store sees them. Use a store for what an agent learns: the conventions of a repository, the preferences of a team, mistakes not to make again.

Each memory has a path such as `/conventions/testing.md`. The leading `/` is optional on the command line.

## Create a store

A store is a file `memory/<name>.yaml` with `name` and an optional `description` (at most 2,000 characters). Any other key is an error. Bob reads the description in each session that attaches the store, so say there what the store holds and how to use it.

```yaml
name: team-notes
description: Conventions and lessons that agents learn about our repositories. Keep each note short.
```

```bash
bobos apply memory/team-notes.yaml --dry-run -o json
bobos apply memory/team-notes.yaml --yes
```

```text
+ memory store team-notes (create)
Success: Created memory store team-notes
```

The file must be in a folder named `memory`; otherwise `bobos apply` reads a `.yaml` file as an environment. In a project folder, `bobos apply` applies `memory/*.yaml` first, with the environments, before agents and deployments. Applying again changes only the description. An archived store cannot be applied again.

`bobos memory list` lists the stores (`--all` adds archived ones). `bobos memory get <store>` shows one, with its number of memories and size.

## Fill and read a store

| Command | Does |
|---|---|
| `bobos memory import <store> <folder>` | Puts every text file of the folder into the store, at `/<path in the folder>`. Replaces memories with the same path; deletes nothing. Dot files are left out. Links, files that are not UTF-8 text, files over 100 KB and invalid names are skipped: `Warning: skipped <path>: <reason>` on stderr, or the `skipped` list in the JSON result. |
| `bobos memory put <store> <path> --file <file>` | Creates or replaces one memory. Without `--file`, it reads stdin: from an agent, always use `--file`. `--if-sha <sha256>` writes only if the current content still has that sha256. |
| `bobos memory ls <store> [prefix]` | Lists memories under a prefix (default `/`). `--depth 1` lists only the children, with folders. |
| `bobos memory cat <store> <path>` | Prints the content. It prints the raw text also when piped; add `--json` for the memory as JSON (`path`, `content`, `size`, `sha256`, `version`, `updated_at`). |
| `bobos memory rm <store> <path>` | Deletes a memory. Its versions stay. No prompt. |
| `bobos memory export <store> <folder>` | Writes each memory to `<folder>/<path>`. |

```bash
bobos memory import team-notes ./notes
bobos memory put team-notes /conventions/testing.md --file testing.md
bobos memory ls team-notes --depth 1 -o json
```

`import` and `put` report on stderr:

```text
Success: Imported 3 memories into team-notes.
Success: Saved /conventions/testing.md in team-notes (1.2 KB).
```

A write with `put` or `import` is stored as given. Secret values are not removed from it, so never put a secret into a store.

## Attach a store to a session

```bash
bobos sessions start hello --message "..." --memory team-notes --memory style-guide:read_only
```

| Form | Access |
|---|---|
| `--memory <store>` or `--memory <store>:read_write` | Bob reads and writes. Its changes are saved. |
| `--memory <store>:read_only` | Bob reads. Bob's file tools refuse edits in the folder at once; a change made with a shell command is refused at turn end and not saved. |

`--memory` is repeatable, at most 8 stores per session. The stores are fixed for the life of the session: they cannot be added or removed later. The start line names them: `Started session sesn_... (running, memory: team-notes (read_write), style-guide (read_only)).` `bobos sessions get <id>` shows them too.

The CLI cannot give a store per-session instructions. A deployment file can (`memory_stores[].instructions`, schedule-bobos-agent skill), and so can the HTTP API.

## What Bob sees in the sandbox

| Item | Where |
|---|---|
| The store's files | `<workspace>/.bobos/memory/<store>/`. `<workspace>` is `/workspace/repository` with a repository, else `/workspace`. |
| A rule for Bob | Names each store, its folder, its access, its description and its instructions, and asks Bob to read the stores before a task, keep one topic per file, and never write secrets. |
| A marker file | `.bobos-memory-store` in each store folder. Bob must not edit or delete it. |

Git excludes `.bobos/memory/`. Memory files never go into the session branch, the patch or a pull request.

## When changes are saved

- **At the end of each turn.** Bob OS reads the folder of each read-and-write store and saves each new, changed or deleted file as a new version, with the session id. Another session sees the change from its next turn start.
- **At the start of each turn**, the folder is made equal to the store again. A long session thus sees what other sessions saved.
- **A turn that stops before Bob OS collects its changes** (for example, the sandbox died) leaves them in the folder. The next turn of the session keeps them and saves them when it ends, unless the store changed that memory first (a conflict). A read-only store is always reset.
- **The store wins a conflict.** If another writer changed a memory after this session got its copy, Bob OS keeps the store's version, drops Bob's change, and records `memory.conflict`.
- **Secret values are removed.** Bob OS replaces the session's secret values (as in its event log) with `[secret:NAME]` before it saves a change from a session.

## Events

| Type | `data` | Line in a terminal |
|---|---|---|
| `memory.updated` | `store`, `created`, `updated`, `deleted` (lists of paths) | `· memory team-notes: created /a.md; updated /b.md` |
| `memory.refused` | `store`, `path` (when one file), `reason` | `! memory team-notes: refused /big.log (larger than 100 KB)` |
| `memory.conflict` | `store`, `path` | `! memory team-notes: conflict on /a.md; the store changed first and keeps its version` |

Reasons of `memory.refused`:

| Reason | Meaning |
|---|---|
| `read_only` | A changed file in a read-only or archived store. |
| `larger than 100 KB`, `not UTF-8 text`, `not a regular file`, `invalid path` | The file breaks a rule. Fix or remove it in the next turn. |
| `store_full` | The store would pass 2,000 memories or 20 MB. Delete old memories. |
| `the store folder is missing`, `the marker file is missing` | Bob deleted the folder or its marker. Nothing of that store was saved this turn; the next turn writes the folder again. |
| `the server could not save the changes` | A server error. Read the server log. |

## Versions, restore and redact

Every change makes a version that names the session or the member that made it.

```bash
bobos memory versions team-notes /conventions/testing.md -o json
bobos memory restore team-notes memver_8c1f0e2a
```

| Command | Does |
|---|---|
| `bobos memory versions <store> [path]` | Versions, newest first: `ID`, `PATH`, `OPERATION` (`create`, `update`, `delete`), `BY` (session id or member), `SIZE`, `CREATED`. `--limit <n>` (default 50). |
| `bobos memory restore <store> <version>` | Makes that content current again, as a new version. Fails for a redacted version (`version_redacted`) and for a delete (`version_deleted`). |
| `bobos memory redact <store> <version>` | Removes the content of an old version for good, to remove a secret. Admin only. It asks first; without a terminal it needs `--yes`. The current version cannot be redacted (`version_is_head`): change or delete the memory first, then redact the old version. |

Versions are kept 30 days. The last 10 versions of each memory are always kept.

## Archive and delete

- `bobos memory archive <store>`: the store becomes read only, and new sessions cannot attach it. Running sessions that have it get it read only from their next turn. It cannot be undone, and the name stays taken. No prompt. The store's creator or an admin.
- `bobos memory delete <store>`: removes the store, its memories and its versions for good. Admin only. It asks first; without a terminal it needs `--yes`. It fails with `store_in_use` while a session that is not ended has the store attached: archive those sessions first.

A deployment whose store is archived or deleted fails its next run and pauses itself (schedule-bobos-agent skill).

## Who can do what

| Action | Member | Store creator | Admin |
|---|---|---|---|
| Create, apply, list, read, attach | yes | yes | yes |
| Put, import, rm, restore | yes | yes | yes |
| Archive | no | yes | yes |
| Redact, delete | no | no | yes |

## Limits

| Item | Limit |
|---|---|
| A memory | UTF-8 text, at most 100 KB |
| A store | 2,000 memories and 20 MB |
| A session | 8 stores |
| A store name | lowercase letters, digits and `-`, starting with a letter or digit, at most 63 characters; unique in the project |
| A memory path | starts with `/`; segments of letters, digits, `.`, `_` and `-`; no `.` or `..` segment and none that starts with `.bobos`; at most 16 segments and 512 characters |
| `description` | 2,000 characters |
| `instructions` | 4,096 characters |

## Problems

| Message or symptom | Cause and fix |
|---|---|
| `Memory store '<name>' not found` (`store_not_found`) | The store does not exist in this project. `bobos memory list`, or apply its file. |
| `Memory store '<name>' is archived` (`store_archived`) | An archived store cannot be attached, written or applied again. Create a store with a new name. |
| `memory_unsupported` | The server runs the `agno` sandbox backend. Memory stores need the native backend. Ask the operator. |
| `invalid_memory_stores` | More than 8 stores, a store named twice, or a bad access. |
| `Memory store '<name>' is attached to <n> session(s) that are not ended` (`store_in_use`) | `delete` needs every session with the store archived. Archive them, or archive the store instead. |
| `memory.refused` with `read_only` in the events | Bob changed a read-only store, or the store was archived. The change is lost; the next turn resets the folder. |
| `memory.conflict` in the events | Another session or a member changed the memory first. The store kept its version. Read it with `bobos memory cat`. |
| A memory has `[secret:NAME]` in it | Bob wrote a secret value, and Bob OS removed it before saving. Change the agent's instructions. |
| A secret is in a memory | Change or delete the memory, then an admin redacts each old version that holds it: `bobos memory versions <store> <path>`, then `bobos memory redact <store> <version> --yes`. |
