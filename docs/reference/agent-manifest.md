# Agent manifest reference

An agent is a folder with an `agent.md` file: a YAML header between two `---` lines, then a Markdown body. The body is the agent's instructions. For a step-by-step guide, see [Define an agent](../guides/define-an-agent.md).

## Header keys

The server refuses any other top-level key with the error `unknown manifest key: '<key>'` (HTTP 422, code `unknown_key`).

| Key | Type | Default | Allowed values and rules |
|---|---|---|---|
| `name` | string | required | Lowercase letters, digits and dashes, 1 to 63 characters, starts and ends with a letter or digit. It is the agent's id. |
| `description` | string | `""` | Any text. |
| `groups` | list of strings | all groups | The tool groups of the agent's own Bob mode: `read`, `edit`, `execute`, `mcp`, `skill`, `todo`, `subagent`, `mode`. Duplicates are removed. |
| `mode` | string | the agent's own mode | The mode Bob starts in: a built-in mode (`agent`, `plan`, `ask`) or a slug from the `modes` file. With `mode`, the body may be empty. |
| `skills` | list of paths | `[]` | Skill folders, relative to the agent folder. Each folder needs a `SKILL.md`. A path to the `SKILL.md` file itself also works. |
| `subagents` | list of paths | `[]` | Subagent files (`.md`), relative to the agent folder. Checked on apply, see [Subagent files](#subagent-files). |
| `modes` | path | none | One file in Bob's `custom_modes.yaml` format (a `customModes` list). |
| `mcp_servers` | mapping | `{}` | Server name to a server definition in Bob's `mcp.json` format. See [MCP servers](#mcp-servers). |
| `hooks` | mapping | `{}` | Event name to a list of hooks. See [Hooks](#hooks). |
| `approval` | string | `ask` | `ask`: an approval request waits for a person. `auto`: Bob decides by its own rules, and no person is asked. |
| `limits` | mapping | none | `max_turns` (positive integer: model requests) and `max_cost` (positive number: Bobcoins). Any other key is refused. See [Limits](#limits). |
| `secrets` | list of strings | `[]` | Vault secret names that the sandbox gets as environment variables. Each name matches `[A-Z][A-Z0-9_]*`. |

The body must not be empty unless `mode` is set: `the manifest body (instructions) is empty and no mode is set`.

## Folder layout

| Rule | Detail |
|---|---|
| Required file | `agent.md`. `bobos apply <folder>` reads `<folder>/agent.md`. `bobos apply <file>.md` reads that file and uses its folder. |
| Which files are sent | The files that `skills`, `subagents`, `modes` and hook commands name, every file inside each skill folder, and `rules/*.md`. No other file of the folder is sent. |
| Rules | Every `rules/*.md` file is always active. `rules/bobos-workspace.md` and `rules/bobos-memory.md` are reserved. |
| Paths | Relative to the agent folder. An absolute path, or a path that leaves the folder, is refused. |
| Text only | Every file must be UTF-8 text. A binary file is refused: `<file> is a binary file. An agent folder can contain only text files.` |
| Size | The whole agent, as JSON, must be under 700 KB. The CLI refuses a larger one; the server answers 413 `definition_too_large`. |
| Symbolic links | Followed only when the real target is inside the agent folder. A link to a file outside is refused, so a folder from someone else cannot copy files such as SSH keys into the agent. |
| `.DS_Store` | Skipped. |

## What the server derives

| From | The server derives |
|---|---|
| `skills` paths | Skill names: the last part of each path. Two skills with the same name are refused. |
| `subagents` paths | Subagent names: the file name without `.md`. Two with the same name are refused. |
| The body and `groups` | The agent's own Bob mode. Its slug is the agent `name` (`<name>-agent` when the name is `agent`, `plan` or `ask`). |
| The whole definition | A new version, only when something changed. `bobos apply` shows `=` and `unchanged` otherwise. |

## Where the parts go in the sandbox

| Part | Bob reads it from |
|---|---|
| Own mode and `modes` file | `$HOME/.bob/settings/custom_modes.yaml` |
| Skills | `$HOME/.bob/skills/<name>/` |
| Rules | `$HOME/.bob/rules/<file>.md` |
| Subagents | `<workspace>/.bob/agents/<name>.md`, added to `.git/info/exclude`, so they never appear in the changes |
| The whole agent folder | `$HOME/.bobos/agent/`. Hook commands that start with `./` run from here. |
| MCP servers | Session options in memory, after `${NAME}` is replaced. Never written to disk. |

## Subagent files

Subagents use Bob's format for `.bob/agents/*.md`. Bob drops a file it cannot read without a message, so `bobos apply` checks each file first.

| Check | Error when it fails |
|---|---|
| Starts with a `---` header | `agents/<name>.md has no front matter: it must start with a '---' block` |
| No `model` key | `agents/<name>.md uses 'model', which Bob does not accept; use 'modelTier' (fast, premium, ultra, explorer) or leave it out` |
| `modelTier` is `fast`, `premium`, `ultra` or `explorer` | `agents/<name>.md has modelTier '<value>'; Bob accepts fast, premium, ultra, explorer` |
| `name`, if set, equals the file name | `agents/<name>.md declares name '<value>'; Bob registers the subagent under that name` |
| `groups`, `allowTools`, `denyTools` are YAML lists | `agents/<name>.md: <key> must be a YAML list with one '  - item' per line` |

Other keys of Bob's format, such as `description`, `maxTurns` and `allowForkContext`, pass as they are. The text after `## Output Constraints` in the body says what the subagent returns.

## Skills

A skill is a folder with a `SKILL.md`: a YAML header with `name` and `description`, then the instructions. Bob loads the skill when the description fits the task. Bob OS checks only that `SKILL.md` exists.

## Modes

The `modes` file is Bob's `custom_modes.yaml`: a `customModes` list, each mode with a `slug`. A mode must not use the slug of the agent's own mode. When `mode` names a slug that is neither in the file nor a built-in mode, `apply` refuses the agent with HTTP 422 and lists the valid modes.

## MCP servers

| Field | Meaning |
|---|---|
| `url` | An HTTP server. `type` may be absent, `http`, `streamable-http` or `streamableHttp`. Other types are refused when the turn starts. |
| `headers` | HTTP headers. |
| `command`, `args`, `env` | A stdio server that runs in the sandbox. |
| `disabled: true` | The server is left out. |

`${NAME}` in any value is replaced in the sandbox with the environment variable `NAME`. List the secret in `secrets`, or `apply` warns: `mcp_servers uses ${NAME}, which is not in secrets; the sandbox must get it from the environment`. A missing variable fails the turn.

## Hooks

```yaml
hooks:
  PreToolUse:
    - matcher: execute_command
      command: ./hooks/check-command.sh
```

| Field | Meaning |
|---|---|
| Event name | `SessionStart`, `UserPromptSubmit`, `PreCompact`, `PostCompact`, `PreToolUse`, `PostToolUse`, `PermissionRequest`, `PermissionResolved`, `Notification`, `Stop`, `SessionEnd`. |
| `matcher` | The Bob tool name, for example `execute_command`. |
| `command` | A shell command. A first word that starts with `./` is a file in the agent folder, and `apply` sends it. In the sandbox, files under `hooks/` and files that start with `#!` are executable. A missing file is a warning. |
| `timeout` | Seconds the hook may run: more than 0 and at most 600. Default 60. |

The hook gets the event as JSON on stdin, with `tool_name` and `tool_input`. What the hook does decides the result:

| Hook result | Effect |
|---|---|
| Prints nothing, exit 0 | The action goes on. |
| Exit code 2 | Blocks the action. Stderr is the reason. |
| Prints another JSON object | Bob gets it as the hook's reply. |
| Prints `{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"..."}}` | Denies the tool call (`PreToolUse`). A top-level `decision: block` does not block a `PreToolUse` call. |
| Runs longer than its `timeout` (default 60 seconds) | The hook is stopped. Denies the action for `PreToolUse` and `PermissionRequest`; other events go on. |

## Limits

| Key | Counts | When it is reached |
|---|---|---|
| `max_turns` | Model requests | The turn stops with stop reason `max_turns`, and the session becomes `idle` with reason `limit`. |
| `max_cost` | Bobcoins | The turn stops with stop reason `max_cost`, and the session becomes `idle` with reason `limit`. |

Bob Shell has its own limit for one shell command: Bob gives each command a `timeout_seconds`, 30 by default and at most 270 (Bob Shell 2.1.0). A command that takes longer must run in the background. If the agent runs slow builds or test suites, say how long they take in the instructions. See [A long command stops with `[TIMED OUT after <n>s]`](../troubleshooting.md#a-long-command-stops-with-timed-out-after-ns).

Each limit is for the whole session: every turn adds to the session's totals, and a turn gets only what the earlier turns left. When the session has used up a limit, a new message does not start Bob: the turn ends at once with the stop reason of that limit, the session becomes `idle` with reason `limit`, and Bob's answer says that the session reached its limit. Start a new session to go on. `bobos sessions get <id>` shows the totals under `usage` (`num_turns`, `total_cost`).

## Validation errors

All are HTTP 422 with the code in brackets, shown by `bobos apply` as `Error: agent <name> (<path>): <message>`.

| Message | Cause |
|---|---|
| `unknown manifest key: '<key>'` (`unknown_key`) | A header key, `limits.<key>` or `hooks.<event>[i].<key>` that does not exist. A common case is `model`. |
| `name is required: lowercase letters, digits and dashes, at most 63 characters` | Bad or missing `name`. |
| `groups: unknown group '<g>'; known groups: ...` | A group name that Bob does not have. |
| `skills: '<path>' has no SKILL.md in files` (`missing_file`) | The skill folder has no `SKILL.md`. |
| `subagents: '<path>' must be a Markdown file` | A subagent path that does not end in `.md`. |
| `subagents: ...` (`invalid_subagent`) | A subagent file fails a check in [Subagent files](#subagent-files). |
| `modes: the file must be Bob's custom_modes.yaml format (a customModes list)` | The modes file has no `customModes` list. |
| `mode '<slug>' is not a mode of this agent; valid modes: agent, plan, ask, ...` (`unknown_mode`) | `mode` is not a built-in mode of Bob Shell (`agent`, `plan`, `ask`), not a slug from the `modes` file, and not the agent's own mode. Bob Shell has no `code`, `advanced` or `orchestrator` mode. |
| `approval must be 'ask' or 'auto'` | Another value. |
| `hooks.<event>[i].timeout must be a number of seconds, more than 0 and at most 600` | `0`, a negative number, text, or more than 600. |
| `limits.max_turns must be a positive integer` | `0`, a negative number or text. |
| `limits.max_cost must be a positive number` | `0`, a negative number or text. |
| `secrets: '<name>' must match [A-Z][A-Z0-9_]*` | A lowercase or otherwise invalid secret name. |
| `<path> points outside the agent folder` | A path with `..` that leaves the folder. |
