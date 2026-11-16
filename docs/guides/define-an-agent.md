# Define an agent

This guide builds one agent, `my-reviewer`, in four steps. It starts as one file and grows into a code reviewer with a skill, a subagent, a rule, a hook and an MCP server. You apply it after each step and see what changes. Every key has a row in the [agent manifest reference](../reference/agent-manifest.md).

You need a running Bob OS and the `bobos` CLI (see the [Quickstart](../quickstart.md)), and a checkout of this repository for the example files: `git clone https://github.com/Bob-Sandbox/bob-os.git && cd bob-os`. Run every command from the root of the checkout; the guide creates `my-reviewer/` there.

## How an agent is built

An agent is a folder. The file `agent.md` in it is the manifest: a YAML header between two `---` lines, then the instructions in Markdown. The other files use Bob's own formats, the same as in Bob IDE and Bob Shell. `bobos apply` reads the folder, sends it to the server, and the server stores it as a new version of the agent.

The finished folder:

```text
my-reviewer/
  agent.md                          the manifest
  skills/review-checklist/SKILL.md  a skill
  agents/test-runner.md             a subagent
  rules/style.md                    a rule that is always active
  hooks/check-command.sh            a hook script
```

## Step 1: one file

Create the folder and its manifest, `my-reviewer/agent.md`:

```markdown
---
name: my-reviewer
description: Reviews the latest commit and reports risky changes.
---

You are a code reviewer. Read the most recent commit and report at most
five findings, the most serious first. You do not change code.
```

The `name` is the agent's id: lowercase letters, digits and dashes. The body becomes the instructions of the agent's own Bob mode. Bob starts every session in that mode.

See the plan first. This changes nothing:

```bash
bobos apply my-reviewer --dry-run
```

```text
+ agent my-reviewer (create)
```

Create the agent:

```bash
bobos apply my-reviewer --yes
```

```text
Success: Created agent my-reviewer version 1
```

Without `--yes`, `apply` shows the plan and asks before it changes anything. The agent can already run: `bobos sessions start my-reviewer --repo <url> --message "Review the latest commit"`.

## Step 2: tool groups and a skill

Without `groups`, the agent's mode has every tool group. A reviewer needs only some of them. Copy the checklist skill from the example:

```bash
mkdir -p my-reviewer/skills
cp -R examples/pr-reviewer/skills/review-checklist my-reviewer/skills/
```

A skill is a folder with a `SKILL.md`: a header with `name` and `description`, then the instructions. Bob loads the skill when its description fits the task. Add these lines to the header of `agent.md`:

```yaml
groups: [read, execute, skill]

skills:
  - ./skills/review-checklist
```

The groups are `read`, `edit`, `execute`, `mcp`, `skill`, `todo`, `subagent` and `mode`. Without `edit`, Bob cannot change files. Apply again:

```bash
bobos apply my-reviewer --yes
```

```text
~ agent my-reviewer (update: groups, skills)
Success: Updated agent my-reviewer version 2
```

To start the agent in another mode, set `mode` to a built-in mode (`agent`, `plan`, `ask`) or to a mode from a `modes` file in Bob's `custom_modes.yaml` format.

## Step 3: a subagent, a rule and a hook

Copy the three files from the `pr-reviewer` example:

```bash
mkdir -p my-reviewer/agents my-reviewer/rules my-reviewer/hooks
cp examples/pr-reviewer/agents/test-runner.md my-reviewer/agents/
cp examples/pr-reviewer/rules/style.md my-reviewer/rules/
cp examples/pr-reviewer/hooks/check-command.sh my-reviewer/hooks/
```

- **The subagent** `test-runner.md` is a file in Bob's format for `.bob/agents/`: a YAML header, then its instructions. It runs the tests and reports the failures. Its header:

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

  Bob does not accept a `model` key in a subagent: use `modelTier` (`fast`, `premium`, `ultra`, `explorer`) or leave it out. `apply` refuses a subagent file that Bob would drop.
- **The rule** `rules/style.md` is plain Markdown and always active. You do not list rules in the header: `apply` sends every `rules/*.md` file.
- **The hook** `check-command.sh` runs before each `execute_command` call. It reads the call as JSON on stdin (`{"tool_name": ..., "tool_input": {"command": ...}}`). To refuse the call, it prints a `deny` decision; to allow it, it prints nothing:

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

  A script under `hooks/` is executable in the sandbox; you do not need `chmod`. Exit code 2 also blocks the call, with stderr as the reason.

Add `subagent` to the groups, and add the subagent and the hook to the header:

```yaml
groups: [read, execute, skill, subagent]

subagents:
  - ./agents/test-runner.md

hooks:
  PreToolUse:
    - matcher: execute_command
      command: ./hooks/check-command.sh
```

```bash
bobos apply my-reviewer --yes
```

```text
~ agent my-reviewer (update: groups, subagents, hooks, rules)
Success: Updated agent my-reviewer version 3
```

`apply` sends only the files that the header names, the files inside each skill folder, and `rules/*.md`. Put a data file that a hook script reads inside a skill folder, or it does not reach the sandbox.

## Step 4: an MCP server, approval and limits

Use a real MCP server here; `mcp.example.com` below is a placeholder that does not answer. An MCP server definition uses Bob's `mcp.json` format: `url` and `headers` for an HTTP server, or `command`, `args` and `env` for a server that runs in the sandbox. A credential never goes in the manifest: write `${NAME}` in any value, list `NAME` under `secrets`, and store the value in the vault, Bob OS's encrypted store for secrets. Bob OS replaces `${NAME}` inside the sandbox.

Add `mcp` to the groups, and add these keys:

```yaml
mcp_servers:
  docs:
    url: https://mcp.example.com/docs
    headers:
      Authorization: Bearer ${DOCS_TOKEN}

secrets: [DOCS_TOKEN]

approval: ask

limits:
  max_turns: 50
  max_cost: 20
```

- `approval: ask` (the default) makes Bob wait for a person when it needs approval. `approval: auto` lets Bob decide by its own rules.
- `max_turns` counts model requests and `max_cost` counts Bobcoins, Bob's unit of cost. Both are limits for the whole session, over all its turns. When a limit is reached, the turn stops and the session becomes idle with the reason `limit`.

```bash
bobos apply my-reviewer --yes
```

```text
~ agent my-reviewer (update: groups, mcp_servers, max_turns, max_cost, secrets)
Success: Updated agent my-reviewer version 4
```

Store the secret before you start a session. Without it, the session does not start:

```text
Error: Secrets not in the vault: DOCS_TOKEN. Run: bobos secrets set DOCS_TOKEN
```

`bobos secrets set DOCS_TOKEN` asks for the value with a hidden prompt and stores it. See [Secrets](secrets.md).

## Check that the parts work

Start a review and attach to it:

```bash
bobos sessions start my-reviewer --repo https://github.com/octocat/Hello-World \
    --message "Review the most recent commit" --connect
```

In the event lines, look for a tool call that loads `review-checklist` (the skill) and one that starts `test-runner` (the subagent). Answer `y` to the approval requests. Then type `Run the command: git push` at the `you>` prompt and allow it: the hook refuses it, and Bob says that it was blocked. If you kept the placeholder `mcp.example.com` of step 4, replace it with a real server, or remove `mcp_servers` and `secrets` and apply again, before you run this check.

## Versions

Every change to the definition makes a new version. An apply with no change makes none and shows `=`:

```bash
bobos agents versions my-reviewer
```

```text
  VERSION   CREATED
 ────────────────────
  1         just now
  2         just now
  3         just now
  4         just now
```

A new session uses the newest version. `bobos sessions start my-reviewer --agent-version 2 ...` uses an older one. `bobos agents get my-reviewer --version 2` shows it. Each session records the version it used.

`bobos agents archive my-reviewer` hides the agent and stops new sessions. Its sessions stay readable. `bobos apply` brings it back.

## Edit in the console

The console can do the same. Open **Agents**, choose the agent, and click **Edit**. **Form** shows the header keys as fields; **agent.md** shows `agent.md` and each file of the agent in its own tab. A dry run after each edit shows the plan, the same as `--dry-run`. **Save** stores a new version. **Create agent** makes a new agent with the same form, or from an example or a file. The console and `bobos apply` change the same stored agent, so copy console edits back into your folder if the folder is in git. See [The console](console.md).

## Next steps

- [Agent manifest reference](../reference/agent-manifest.md): every key, the file rules and the errors.
- [Configure an environment](configure-an-environment.md): packages and network rules for the sandbox.
- [Run sessions](run-sessions.md): approvals, results and pushing the branch.
