---
name: schedule-bobos-agent
description: Runs Bob OS agents on a schedule with deployments. Covers the deployments/<name>.md file (agent, agent_version, environment, repository, cron schedule and time zone, context, memory_stores, and the Markdown body as the first message), bobos apply and the bobos deployments commands (apply, list, get, run, pause, unpause, archive, runs --failed), upcoming fire times, the pinned agent version, the owner whose key and secrets each run uses, missed runs that are not made up, deployments that pause themselves after errors, [secret:NAME] marks, and the console's create and edit panel. Use it when the user mentions a Bob OS deployment, a schedule, a cron expression, a nightly, daily or weekly agent run, run now, or a failed or paused scheduled run. Writing or changing the agent itself belongs to the build-bobos-agent skill. Following, approving and reading the sessions that a run starts belongs to the use-bobos skill.
license: MIT
compatibility: Requires the bobos CLI (Node.js 22 or later) and a Bob OS server that supports deployments.
metadata:
  author: Bob-Sandbox
allowed-tools: Bash(bobos:*) Read Write Edit
---

# Schedule a Bob OS agent

A deployment is a saved session start (an agent version, an environment, an optional repository and a first message) plus a cron schedule. Each time the schedule fires, Bob OS starts a new, ordinary session. The session is followed, approved and read like any other session (use-bobos skill). The agent must already exist (build-bobos-agent skill).

## The model

- **One file per deployment:** `deployments/<name>.md`. The YAML header holds the fields; the Markdown body is the first message of each session.
- **A pinned agent version.** Without `agent_version`, the deployment takes the agent's current version at apply time, and moves only when the deployment is applied again. A new agent version alone does not change a deployment.
- **An owner.** The member who applies the deployment owns it. Each session starts as the owner, with the owner's Bob API key and secrets (member secrets first, then project secrets), and its cost counts for the owner. Applying someone else's deployment makes you the owner: the plan shows `update: owner`.
- **A run** is one firing (`trigger` `schedule`) or one run now (`trigger` `manual`). A run has a session or an error. It says only whether the session started, not whether the agent did the task well.
- **No catch-up.** Firings that fell due while the deployment was paused or the server was down are not made up.
- **Self-pausing.** A run that fails for a reason that the next firing would repeat pauses the deployment. Other failures fail only that run. See [references/runs-and-failures.md](references/runs-and-failures.md).
- **No notifications.** Nobody is told when a run fails or a session waits for approval. Check with `bobos deployments list` and `bobos deployments runs <name> --failed`.

## The file

```markdown
---
name: weekday-hello
description: Asks the hello agent for a short summary of a repository every weekday morning.
agent: hello
environment: default
repository: {url: https://github.com/octocat/Hello-World, push: "off"}
schedule: {cron: "0 9 * * 1-5", timezone: America/Chicago}
context: {audience: new contributors, sentences: 3}
---

Read the README of the repository and summarize what the project is in three sentences.
```

Start from [assets/deployment.md](assets/deployment.md). Every field and rule is in [references/deployment-file.md](references/deployment-file.md). The rules that are easy to get wrong:

- Required: `name`, `agent`, `schedule.cron`, and a non-empty body. Do not put a `message` key in the header.
- `schedule.cron` has five fields (minute, hour, day of month, month, day of week). `schedule.timezone` is an IANA name; the default is `UTC`. The schedule follows the wall clock of that zone.
- Quote the cron expression and `push: "off"`.
- `context` is a mapping that each run adds to the first message as a JSON block.
- `memory_stores` attaches memory stores to each session: a list of `{store, access, instructions}`. Each store must exist and not be archived when you apply. An archived or deleted store fails the run and pauses the deployment.
- The file must be in a folder named `deployments`, or have `schedule` in its header. Otherwise `bobos apply` reads it as an agent manifest.
- Write no secret values in the file. `bobos deployments get` shows any stored secret value as `[secret:NAME]`. Never copy that output back into a file: apply refuses text with a `[secret:NAME]` mark (`redacted_secret`).

## Workflow: create or change a deployment

Copy this checklist and track it:

```text
- [ ] 1. The agent exists and is not archived: bobos agents list
- [ ] 2. The owner's BOB_API_KEY (and GIT_TOKEN for a private repository) is in the vault
- [ ] 3. Write deployments/<name>.md
- [ ] 4. Dry run: bobos apply <path> --dry-run -o wide; fix errors, read warnings
- [ ] 5. Show the plan to the user; apply: bobos apply <path> --yes
- [ ] 6. Check the fire times: bobos deployments get <name> -o wide
- [ ] 7. Test now (with the user's consent): bobos deployments run <name>
- [ ] 8. Wait for the session and read its result (use-bobos skill)
- [ ] 9. Check the runs: bobos deployments runs <name> -o wide
```

**Dry run.** It changes nothing. A missing agent or environment is only a warning in the dry run, but the real apply then fails. Treat such a warning as an error unless the same apply creates that agent.

```bash
bobos apply deployments/weekday-hello.md --dry-run -o wide
```

```text
+ deployment weekday-hello (create)
```

**Apply.** `bobos apply` takes a single file, a `deployments` folder, or a project folder with the agent and its deployments; it applies memory stores, environments and agents before deployments. `bobos deployments apply <path>` applies only the deployment files at the path, with the same `--dry-run` and `--yes`.

```bash
bobos apply deployments/weekday-hello.md --yes
```

```text
Success: Created deployment weekday-hello (agent version 1)
```

**Fire times.** `bobos deployments get <name>` shows the state, the agent version, the schedule, the owner, the next five fire times and the message. The fire times are in UTC: `2026-11-16T15:00:00Z` is 9:00 in Chicago in winter. Convert them for the user. `bobos deployments list` shows `NEXT RUN` as a relative time.

**Run now.** `bobos deployments run <name>` starts a session at once with the stored message, as the owner. It works while the deployment is paused. It prints the session id, or the error and exit code 1. It starts a real session that costs Bob credits and may change the repository, so ask the user first.

## Day-to-day commands

| Command | Does |
|---|---|
| `bobos deployments list` | Name, state, agent and version, schedule, next run, owner. `--all` includes archived ones. |
| `bobos deployments get <name>` | Details, next five fire times, message and context. |
| `bobos deployments runs <name>` | Runs, newest first, with session or error. `--failed` shows only runs that could not start a session. `--limit <n>` (default 50). |
| `bobos deployments run <name>` | Run now. |
| `bobos deployments pause <name>` | Stops the scheduled runs. Running sessions go on. |
| `bobos deployments unpause <name>` | Runs again from the next fire time. Missed firings are not made up. |
| `bobos deployments archive <name>` | Stops it for good. It cannot be unpaused, run or applied again, and its name stays taken. |

Pause, unpause, run now and archive need the owner or an admin. Only the owner can send messages to a deployment's sessions. Without a terminal, output is JSON; add `-o wide` to read it, or `--json name,state,next_run_at` for some fields.

## When a run fails or a session waits

1. `bobos deployments list -o wide`: a deployment that paused itself shows `paused (<code>)`.
2. `bobos deployments runs <name> --failed -o wide`: each failed run shows `<code>: <message>`.
3. Fix the cause (see [references/runs-and-failures.md](references/runs-and-failures.md)), then ask the user before `bobos deployments unpause <name>`. A self-paused deployment stays paused until then.
4. For a run that started, read its session: `bobos sessions result <session-id> -o wide`.

An agent with `approval: ask` stops before actions that need approval, and nobody watches a scheduled session. The session waits `idle (awaiting_approval)` until the owner or an admin answers. `bobos status -o wide` counts the sessions that await approval. For a deployment that must finish alone, the agent needs `approval: auto` (build-bobos-agent skill); tell the user what that means.

## The console

The console's **Deployments** page lists deployments with an **Enabled** switch (pause and unpause), the schedule with its time zone offset, the agent version, the next run and the last change. **Create deployment** opens a panel: name, cron expression or a preset, agent, environment, first message, optional context (a JSON object), memory stores with their access, description and time zone. It shows the next three runs, or the server's reason why the deployment cannot apply. **Advanced configuration** holds the agent version (default: the latest), the repository, its branch and the push rule. **Edit** opens the same panel for the owner and admins; the name cannot change. Before saving, the panel lists the changes, and says when the person saving becomes the owner. **Create** and **Save** do what `bobos apply` does with the file. A console change does not update the user's file: tell them to copy it back if the file is in git.

## Safety rules

- Run a dry run and show the plan before every apply. Apply with `--yes` only after the user agrees. Look for `update: owner` in the plan: applying makes you the owner, and the runs then spend your Bob credits and use your secrets.
- Ask before `bobos deployments run <name>`: it starts a real, billed session at once.
- Ask before `bobos deployments archive <name>`: it cannot be undone. Prefer `bobos deployments pause <name>` when the user only wants to stop it for a while. These commands run without a prompt.
- Never write a token or secret value into a deployment file. Never copy `[secret:NAME]` marks from `bobos deployments get` into a file.
- Never answer an approval of a scheduled session for the user.
