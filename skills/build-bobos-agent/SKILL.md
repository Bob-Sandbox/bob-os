---
name: build-bobos-agent
description: Creates and changes Bob OS agents and environments. Covers the agent folder and its agent.md manifest (header keys, instructions, tool groups, skills, rules, hooks, subagents, modes, MCP servers, secrets, approval and limits), instructions for agents that use a memory store, environment YAML files (packages, variables, secrets, network rules, custom base images), bobos apply with a dry run first, agent versions, and testing an agent with a session and fixing it. Use it when the user wants to build, write, edit, debug or test a Bob agent, a managed agent, an agent.md file, a Bob OS environment, sandbox packages or sandbox network rules. Operating sessions, secrets, servers and the local stack belongs to the use-bobos skill. Running an agent on a schedule (deployments, cron) belongs to the schedule-bobos-agent skill.
license: MIT
compatibility: Requires the bobos CLI (Node.js 22 or later) and a Bob OS server.
metadata:
  author: Bob-Sandbox
allowed-tools: Bash(bobos:*) Bash(jq:*) Read Write Edit
---

# Build a Bob OS agent

An agent is a folder of text files. `bobos apply` reads the folder, sends it to the server, and the server stores it as a new agent version. An environment is one YAML file that says what the sandbox contains and what it can reach. The folder is the source of truth: keep it in git.

To run sessions, manage secrets or start the stack, use the use-bobos skill. To run an agent on a schedule, use the schedule-bobos-agent skill.

## The agent folder

```text
my-reviewer/
  agent.md                          the manifest (required)
  skills/review-checklist/SKILL.md  a skill (every file in the folder is sent)
  agents/test-runner.md             a subagent
  rules/style.md                    a rule: every rules/*.md is always active
  hooks/check-command.sh            a hook script
```

`agent.md` is a YAML header between two `---` lines, then the instructions in Markdown. The body becomes the instructions of the agent's own Bob mode, and Bob starts every session in that mode. The other files use Bob's own formats, the same as in Bob IDE and Bob Shell.

A minimal manifest:

```markdown
---
name: my-reviewer
description: Reviews the latest commit and reports risky changes.
groups: [read, execute]
approval: ask
limits:
  max_turns: 50
  max_cost: 20
---

You are a code reviewer. Read the most recent commit and report at most
five findings, the most serious first. You do not change code.
```

Start from [assets/agent.md](assets/agent.md). Every header key, the file rules and the validation errors are in [references/agent-manifest.md](references/agent-manifest.md).

## Rules that are easy to get wrong

- **The header accepts only known keys.** `name`, `description`, `groups`, `mode`, `skills`, `subagents`, `modes`, `mcp_servers`, `hooks`, `approval`, `limits`, `secrets`. Anything else fails with `unknown manifest key`. The main agent has no `model` key: Bob selects the model.
- **A subagent file must not use `model`.** Use `modelTier` (`fast`, `premium`, `ultra`, `explorer`) or leave it out. Its `groups`, `allowTools` and `denyTools` must be YAML lists.
- **Without `groups`, the agent has every tool group.** The groups are `read`, `edit`, `execute`, `mcp`, `skill`, `todo`, `subagent`, `mode`. Without `edit`, Bob cannot change files. Add `skill`, `subagent` or `mcp` when the agent uses skills, subagents or MCP servers.
- **Only named files are sent.** `bobos apply` sends the files that `skills`, `subagents`, `modes` and hook commands name, every file inside each skill folder, and `rules/*.md`. Put a data file that a hook reads inside a skill folder.
- **Paths are relative to the agent folder** and must stay inside it. A symbolic link to a file outside is refused. Every file must be UTF-8 text. The whole agent must be under 700 KB.
- **No credential in the manifest.** Write `${NAME}` in an MCP server value, list `NAME` under `secrets`, and have the user store the value with `bobos secrets set NAME`.
- **`approval: ask` (default) waits for a person** before actions that Bob wants approved. Use `approval: auto` only for an agent that must finish alone, and say so to the user.
- **`limits` count for the whole session**, over all turns: `max_turns` (model requests) and `max_cost` (Bobcoins). Set both on every agent.
- **Long commands time out.** Bob Shell ends a shell command after 30 seconds by default, at most 270. If the agent runs slow builds or tests, say in the instructions how long they take, or tell Bob to run them in the background and read the output file.
- **A hook denies a `PreToolUse` call** by printing the `permissionDecision: "deny"` JSON or by exiting with code 2. A top-level `decision: block` does not block it.

## Workflow: create or change an agent

**Output.** Read every `bobos` result as JSON: add `-o json`, or `--json <fields>` for top-level fields, and parse nested values with `jq`. Never read results with `-o wide` or `-o table`. Show the user a readable view, not JSON: a Markdown table for a list, a short key-value list for one object. The use-bobos skill has the full rules (see "Show results to the user").

Copy this checklist and track it:

```text
- [ ] 1. Write or edit the folder (start from assets/agent.md)
- [ ] 2. Dry run: bobos apply <folder> --dry-run -o json
- [ ] 3. Fix every error and read every warning; repeat step 2 until clean
- [ ] 4. Show the plan to the user; apply: bobos apply <folder> --yes
- [ ] 5. Make sure every secret in `secrets` is in the vault (the user stores missing ones)
- [ ] 6. Start a test session and wait for it
- [ ] 7. Read the events and the result; compare with the expected behavior
- [ ] 8. Fix the folder, go back to step 2, and test with a new session
```

**Dry run.** The dry run sends the definition to the server, which checks it fully and changes nothing:

```bash
bobos apply my-reviewer --dry-run -o json | jq -c '.plan[] | {kind, name, action, changes, warnings}'
```

```json
{"kind":"agent","name":"my-reviewer","action":"create","changes":["name","description","instructions"],"warnings":[]}
```

The output is `{"dry_run": true, "plan": [{"kind", "name", "action", "changes", "version", "warnings"}]}`. `action` is `create`, `update` or `unchanged`; `changes` names the changed parts. Show the user the plan as a table of kind, name, action and changes, with every warning. An error prints `Error: agent <name> (<path>): <message>` and exits with code 1. Find the message in the validation error table of [references/agent-manifest.md](references/agent-manifest.md).

**Apply.** Without a terminal, `bobos apply` needs `--yes`. Each real change makes a new version; an apply without changes makes none.

```bash
bobos apply my-reviewer --yes
```

```text
~ agent my-reviewer (update: groups, skills)
Success: Updated agent my-reviewer version 2
```

**Test.** Give the agent a task that uses each new part. A new session uses the newest version.

```bash
bobos sessions start my-reviewer --repo https://github.com/octocat/Hello-World \
    --message "Review the most recent commit" --json id
bobos sessions connect sesn_df958710ef114d35bb85453a < /dev/null
bobos sessions events sesn_df958710ef114d35bb85453a -o json \
    | jq -c '.events[] | select(.type == "agent.tool_call" or .type == "session.error") | {seq, type, data}'
bobos sessions result sesn_df958710ef114d35bb85453a -o json | jq '{answer, files: .workspace.changed_files}'
```

`bobos sessions connect` with stdin closed returns when the turn ends or an approval waits, always with exit code 0. Then check `bobos sessions get <id> --json state,reason,pending_approvals`. To wait without the event log, `bobos sessions wait <id> --timeout 10m` gives the outcome in its exit code: 0 completed, 3 awaiting approval, 4 another end, 5 timed out. In the events, look for a tool call that loads each skill, one that starts each subagent, and hook refusals. Ask the user before you answer an approval. The use-bobos skill has the full session workflow.

**Iterate.** After a fix, apply again and start a new session: each session records the agent version it started with.

## Versions

| Command | Does |
|---|---|
| `bobos agents list` | Agents with their newest version. `--all` includes archived agents. |
| `bobos agents versions my-reviewer` | Lists the versions. |
| `bobos agents get my-reviewer --version 2` | Shows a version and its compiled definition. |
| `bobos sessions start my-reviewer --agent-version 2 --message "..."` | Runs an older version. |
| `bobos agents archive my-reviewer` | Hides the agent and stops new sessions. No prompt: confirm with the user first. `bobos apply` brings it back. |

A deployment, with or without a schedule, stays on its agent version until the deployment is applied again. If the agent has deployments, tell the user (schedule-bobos-agent skill).

## Environments

An environment is a YAML file: packages on top of the base image, variables, vault secrets, and network rules. A session names it with `--env`; without it, the session uses `default`. Every member of the project can apply, rebuild and archive environments.

```yaml
name: node-tools
description: Node tools, restricted network.
packages:
  npm: [prettier]
env:
  CI: "1"
network:
  mode: restricted
  allow: [registry.npmjs.org]
```

Start from [assets/environment.yaml](assets/environment.yaml). Every key, the statuses and the network rules are in [references/environment.md](references/environment.md).

Workflow:

```text
- [ ] 1. Write the YAML file
- [ ] 2. Dry run: bobos apply node-tools.yaml --dry-run -o json
- [ ] 3. Apply and wait for the image: bobos apply node-tools.yaml --yes --wait
- [ ] 4. If the build fails, read the build log, fix the file, apply again
- [ ] 5. Test: start a session with --env node-tools
```

With `--wait`, a failed build exits with code 1 and prints the end of the build log. `bobos environments get node-tools -o json | jq '{status, build_log}'` gives the status and, for a failed build, the full log. A session can use an environment only when its status is `ready`. Each turn uses the environment as it is at that moment, so a change applies to the next turn of every session that uses it.

## Agents that use a memory store

A memory store keeps files from one session to the next (use-bobos skill, `references/memory.md`). The agent does not name a store: `agent.md` has no memory key. A session attaches stores with `bobos sessions start --memory <store>[:read_only]`, and a deployment with `memory_stores`. Bob OS then writes a rule for Bob that names each store, its folder (`.bobos/memory/<store>/` in the workspace), its access, the store's `description`, and the deployment's per-store `instructions`.

Write the instructions so that they work with or without a store:

- **Say what to keep.** For example: conventions of the repository, commands that work, mistakes not to repeat. Say what not to keep: task output, long logs, anything the repository already says.
- **Say how to name files.** One topic per file, with a stable path such as `/conventions/testing.md` or `/repos/<repo>/build.md`. Tell Bob to update the file for a topic, not to add a new one each session.
- **Never secrets.** Tell Bob never to write a token, password or key into memory. Bob OS removes known secret values from saved changes, but not a changed form of one.
- **Read before work.** Tell Bob to read the store first and to keep each file short. A memory is at most 100 KB; files that break the rules are refused.
- **Use read-only stores for reference material.** Text that Bob reads can steer it. A read-and-write store that untrusted input reaches (an issue, a pull request, a web page) can carry an injected instruction into every later session. Attach shared reference stores with `:read_only`, and give write access only to the agent that curates the store.

The store's `description` (in `memory/<name>.yaml`) reaches every session that attaches it: put there what the store holds and how to use it. Put agent-specific guidance in the agent's instructions, or in the deployment's `instructions` for that store.

## Apply a whole project folder

`bobos apply <folder>` also takes a project folder. It applies `memory/*.yaml` and `environments/*.yaml` first, then `agents/<name>/agent.md` and `<name>/agent.md`, then `deployments/*.md`. Use a dry run first: it also shows deployments that move to a new agent version.

## The console

The console's agent editor and environment editor change the same stored definitions, with **Preview changes** (the dry run) and **Apply**. A console edit does not change the user's folder. If the folder is in git, tell the user to copy console edits back.

## Safety rules

- Run `bobos apply <path> --dry-run` before every real apply, and show the plan to the user. Apply with `--yes` only after the user agrees.
- Confirm before `bobos agents archive`, `bobos environments archive` and `bobos environments rebuild`. They run without a prompt.
- Never write a token, password or key into `agent.md`, an environment file, a skill, a hook or a rule. Use `secrets` and `${NAME}`, and give the user the `bobos secrets set NAME` command to type.
- Do not copy files from outside the agent folder by symbolic link. Copy the file into the folder.
- Prefer `approval: ask` and a `PreToolUse` hook that refuses dangerous commands for agents that work on code the user cares about. Prefer `network.mode: restricted` for environments with valuable secrets.
