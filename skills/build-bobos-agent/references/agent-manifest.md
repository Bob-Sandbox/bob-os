# Agent manifest reference

Contents: header keys, folder rules, what the server derives, where the parts go in the sandbox, skills, subagents, modes, MCP servers, hooks, limits, validation errors.

## Header keys

Any other top-level key fails with `unknown manifest key: '<key>'` (HTTP 422, code `unknown_key`).

| Key | Type | Default | Rules |
|---|---|---|---|
| `name` | string | required | Lowercase letters, digits and dashes, 1 to 63 characters, starts and ends with a letter or digit. It is the agent's id. |
| `description` | string | `""` | Any text. |
| `groups` | list | all groups | Tool groups of the agent's own Bob mode: `read`, `edit`, `execute`, `mcp`, `skill`, `todo`, `subagent`, `mode`. |
| `mode` | string | the agent's own mode | The mode Bob starts in: `agent`, `plan`, `ask`, or a slug from the `modes` file. With `mode`, the body may be empty. |
| `skills` | list of paths | `[]` | Skill folders. Each needs a `SKILL.md`. A path to the `SKILL.md` itself also works. |
| `subagents` | list of paths | `[]` | Subagent `.md` files. Checked on apply. |
| `modes` | path | none | One file in Bob's `custom_modes.yaml` format (a `customModes` list). |
| `mcp_servers` | mapping | `{}` | Server name to a definition in Bob's `mcp.json` format. |
| `hooks` | mapping | `{}` | Event name to a list of hooks. |
| `approval` | string | `ask` | `ask`: an approval request waits for a person. `auto`: Bob decides by its own rules. |
| `limits` | mapping | none | `max_turns` (positive integer) and `max_cost` (positive number, Bobcoins). No other key. |
| `secrets` | list | `[]` | Vault secret names that the sandbox gets as environment variables. Each matches `[A-Z][A-Z0-9_]*`. |

The body must not be empty unless `mode` is set.

## Folder rules

| Rule | Detail |
|---|---|
| Manifest | `bobos apply <folder>` reads `<folder>/agent.md`. `bobos apply <file>.md` reads that file and uses its folder. |
| Files sent | Files that `skills`, `subagents`, `modes` and hook commands name, every file inside each skill folder, and `rules/*.md`. Nothing else. |
| Rules | Every `rules/*.md` is always active. Do not list rules in the header. `rules/bobos-workspace.md` and `rules/bobos-memory.md` are reserved. |
| Paths | Relative to the agent folder. Absolute paths and paths that leave the folder are refused. |
| Text only | UTF-8 text. A binary file is refused. |
| Size | The whole agent, as JSON, under 700 KB. |
| Symbolic links | Followed only when the real target is inside the agent folder. |
| `.DS_Store` | Skipped. |

## What the server derives

| From | Result |
|---|---|
| `skills` paths | Skill names: the last part of each path. Two skills with the same name are refused. |
| `subagents` paths | Subagent names: the file name without `.md`. Duplicates are refused. |
| Body and `groups` | The agent's own Bob mode, with the agent `name` as its slug (`<name>-agent` when the name is `agent`, `plan` or `ask`). |
| The whole definition | A new version, only when something changed. |

## Where the parts go in the sandbox

| Part | Location |
|---|---|
| Own mode and `modes` file | `$HOME/.bob/settings/custom_modes.yaml` |
| Skills | `$HOME/.bob/skills/<name>/` |
| Rules | `$HOME/.bob/rules/<file>.md` |
| Subagents | `<workspace>/.bob/agents/<name>.md`, excluded from git, so they never appear in the changes |
| The whole agent folder | `$HOME/.bobos/agent/`. Hook commands that start with `./` run from here. |
| MCP servers | Session options in memory, after `${NAME}` is replaced. Never on disk. |

At the start of each turn, Bob OS clears `~/.bob` except Bob's conversation store, so rules, skills, modes and settings are only the agent's.

## Skills

A skill is a folder with a `SKILL.md`: a YAML header with `name` and `description`, then the instructions. Bob loads the skill when its description fits the task. Bob OS checks only that `SKILL.md` exists. Add `skill` to `groups`.

## Subagents

A subagent is a file in Bob's format for `.bob/agents/`: a YAML header, then its instructions. Bob drops a file it cannot read without a message, so `bobos apply` checks each one:

| Check | Error when it fails |
|---|---|
| Starts with a `---` header | `agents/<name>.md has no front matter` |
| No `model` key | `agents/<name>.md uses 'model', which Bob does not accept; use 'modelTier' ...` |
| `modelTier` is `fast`, `premium`, `ultra` or `explorer` | `agents/<name>.md has modelTier '<value>'` |
| `name`, if set, equals the file name | `agents/<name>.md declares name '<value>'` |
| `groups`, `allowTools`, `denyTools` are YAML lists | `agents/<name>.md: <key> must be a YAML list with one '  - item' per line` |

Other keys of Bob's format, such as `description`, `maxTurns` and `allowForkContext`, pass as they are. Example header:

```yaml
---
name: test-runner
description: Finds and runs the test suite of the repository and reports the failures.
maxTurns: 20
groups:
  - read
  - execute
denyTools:
  - write_file
  - apply_diff
allowForkContext: false
---
```

Add `subagent` to the agent's `groups`.

## Modes

The `modes` file is Bob's `custom_modes.yaml`: a `customModes` list, each mode with a `slug`. A mode must not use the slug of the agent's own mode. `mode` must be `agent`, `plan`, `ask`, a slug from the file, or the agent's own mode. Bob Shell has no `code`, `advanced` or `orchestrator` mode.

## MCP servers

| Field | Meaning |
|---|---|
| `url` | An HTTP server. `type` may be absent, `http`, `streamable-http` or `streamableHttp`. Other types fail when the turn starts. |
| `headers` | HTTP headers. |
| `command`, `args`, `env` | A stdio server that runs in the sandbox. |
| `disabled: true` | The server is left out. |

`${NAME}` in any value is replaced in the sandbox with the environment variable `NAME`. List the secret in `secrets`, or `bobos apply` warns. A missing variable fails the turn.

```yaml
groups: [read, mcp]
mcp_servers:
  docs:
    url: https://mcp.example.com/docs
    headers:
      Authorization: Bearer ${DOCS_TOKEN}
secrets: [DOCS_TOKEN]
```

In a restricted environment, the MCP server's host must be in `network.allow`.

## Hooks

```yaml
hooks:
  PreToolUse:
    - matcher: execute_command
      command: ./hooks/check-command.sh
      timeout: 30
```

| Field | Meaning |
|---|---|
| Event | `SessionStart`, `UserPromptSubmit`, `PreCompact`, `PostCompact`, `PreToolUse`, `PostToolUse`, `PermissionRequest`, `PermissionResolved`, `Notification`, `Stop`, `SessionEnd`. |
| `matcher` | The Bob tool name, for example `execute_command`. |
| `command` | A shell command. A first word that starts with `./` is a file in the agent folder, and `bobos apply` sends it. Files under `hooks/` and files that start with `#!` are executable in the sandbox; no `chmod` needed. |
| `timeout` | Seconds, more than 0 and at most 600. Default 60. |

The hook gets the event as JSON on stdin, with `tool_name` and `tool_input`.

| Hook result | Effect |
|---|---|
| Prints nothing, exit 0 | The action goes on. |
| Exit code 2 | Blocks the action. Stderr is the reason. |
| Prints `{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"..."}}` | Denies the `PreToolUse` call. |
| Prints another JSON object | Bob gets it as the hook's reply. A top-level `decision: block` does not block a `PreToolUse` call. |
| Runs longer than `timeout` | Stopped. Denies the action for `PreToolUse` and `PermissionRequest`; other events go on. |

A hook script that refuses `git push`:

```sh
#!/bin/sh
event=$(cat)
case "$event" in
  *'git push'*)
    printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"%s"}}\n' \
      "The reviewer does not push."
    exit 0 ;;
esac
exit 0
```

## Limits

| Key | Counts | When reached |
|---|---|---|
| `max_turns` | Model requests | The turn stops (stop reason `max_turns`); the session becomes `idle (limit)`. |
| `max_cost` | Bobcoins | The turn stops (stop reason `max_cost`); the session becomes `idle (limit)`. |

Each limit is for the whole session. When a limit is used up, the next message ends at once. Start a new session to go on.

## Validation errors

All are HTTP 422. `bobos apply` shows them as `Error: agent <name> (<path>): <message>`, with exit code 1.

| Message | Fix |
|---|---|
| `unknown manifest key: '<key>'` | Remove the key. Often `model`. Also for unknown keys under `limits` or in a hook. |
| `name is required: lowercase letters, digits and dashes, at most 63 characters` | Fix `name`. |
| `groups: unknown group '<g>'` | Use only the eight groups. |
| `skills: '<path>' has no SKILL.md in files` | Add `SKILL.md` to the skill folder. |
| `subagents: '<path>' must be a Markdown file` | Use a `.md` path. |
| `subagents: ...` (`invalid_subagent`) | See the subagent checks above. |
| `modes: the file must be Bob's custom_modes.yaml format (a customModes list)` | Fix the modes file. |
| `mode '<slug>' is not a mode of this agent; valid modes: ...` | Use a listed mode. |
| `approval must be 'ask' or 'auto'` | Fix `approval`. |
| `hooks.<event>[i].timeout must be a number of seconds, more than 0 and at most 600` | Fix `timeout`. |
| `limits.max_turns must be a positive integer` | Use a whole number above 0. |
| `limits.max_cost must be a positive number` | Use a number above 0. |
| `secrets: '<name>' must match [A-Z][A-Z0-9_]*` | Use capital letters. |
| `the manifest body (instructions) is empty and no mode is set` | Write instructions, or set `mode`. |
| `<path> points outside the agent folder` | Keep paths inside the folder. |

The CLI itself refuses some folders before it calls the server:

| Message | Fix |
|---|---|
| `has no YAML header. It must start with a line "---".` | Start `agent.md` with `---`. |
| `needs a "name" in its YAML header.` | Add `name`. |
| `Skill "<path>" not found` or `has no SKILL.md` | Fix the skill path. |
| `Hook command "<path>" (hooks.<event>) not found` | Create the script, or fix the path. |
| `is a symbolic link to <path>, outside the agent folder` | Copy the file into the folder. |
| `is a binary file` or `is not UTF-8 text` | Remove the file, or do not reference it. |
| `Agent "<name>" is <n> KB. The limit is 700 KB.` | Remove large files. |
