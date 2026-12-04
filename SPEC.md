# Bob OS Constitution

> Status: draft, not yet agreed. Source page: Notion, IBM docs, "Bob OS: Bob Managed Agents".
>
> This is the guiding document for a greenfield MVP. Adam and Claude work through it and agree on it. Claude then owns the architecture and the code, and builds against it.

## Purpose

Bob OS, or Bob Managed Agents, is an agent management platform for Bob. It lets anyone who uses Bob define a custom Bob agent and run it as an autonomous agent on infrastructure that they host.

Two platforms are the north star: [Claude Managed Agents](https://platform.claude.com/docs/en/managed-agents/overview) and [Omnara](https://docs.omnara.com/introduction). Bob OS copies their model and their user experience. When a question comes up about how Bob OS should behave, the first answer is what those platforms do.

Today, a person drives Bob from the IDE or from Bob Shell. To run Bob without a person at the keyboard, a team must build everything around it. Bob OS provides those parts as one platform. The user describes the agent. Bob OS runs it.

This document states the principles of Bob OS. Every later section of the spec, and every design and implementation decision, must agree with it.

## Definitions

| Term | Meaning |
|---|---|
| **Agent** | The definition of a custom Bob agent: its instructions, model, tools, and skills. |
| **Environment** | The sandbox where an agent runs. |
| **Session** | One running Bob instance that does one task in an environment. |
| **Event** | Something that occurs in a session: a message, a tool call, or a status change. |
| **Memory store** | A collection of text files that sessions attach, so that an agent keeps what it learns from one session to the next. |

## Principles

### I. The agent is Bob

Bob OS runs Bob. It does not contain a second agent loop, and it is not a general agent framework. A capability that Bob has is available to a managed agent. An improvement to Bob is an improvement to every managed agent.

### II. An agent is a file

A user defines an agent in a manifest: a Markdown file with a YAML header, in the formats that Bob already uses. The manifest and the files beside it are the full definition of the agent. A person can read them, review them, and keep them in version control. No agent depends on configuration that is not in its folder.

### III. Every session runs in a sandbox

A managed agent does its work in an isolated environment, not on the user's machine. Sessions do not share state. Inside its sandbox, Bob can read files, run commands, browse the web, and run code.

### IV. The customer can host all of it

Every part of Bob OS can run on infrastructure that the customer controls. No part requires a service that IBM hosts. The experience is the same on a laptop and in a data center.

### V. One experience on every surface

The `bobos` CLI, the API, and the console work with the same agents, the same sessions, and the same concepts. A task that is possible on one surface is possible on the others. The CLI comes first.

### VI. The agent works alone, and the user stays in control

A session continues without supervision. The user can see everything that the agent does, at the time or afterward. The user can send new instructions, stop the session, and approve or refuse sensitive actions.

### VII. Familiar before new

Bob OS follows the model of Claude Managed Agents and Omnara: agents, environments, sessions, and events. It adds a new concept only when an established one does not fit. A user who knows one of those platforms can use Bob OS.

### VIII. Simple first

A user gets from nothing to a running agent with one file and one command. Each feature must keep that path short.

## Components

| Component | Role |
|---|---|
| **Bob Agent** | Bob Shell, run as an autonomous agent through `bob-agent-sdk`. |
| **Sandbox** | The isolated place where a session runs. |
| **Agent manifest** | The Markdown file with a YAML header that defines an agent. |
| **`bobos` CLI** | The main interface to create agents and to manage sessions and environments. |
| **Vault** | The store for secrets. It shares selected secrets with a sandbox. |
| **Console** | A web UI for the same tasks. |

## Features

Features build on the platform. They are not part of its core, and the MVP does not depend on them.

- **Bob IDE and Bob Desktop integration.** A user builds managed agents, starts sessions, and gets results from inside Bob IDE and Bob Desktop. This keeps Bob OS inside the Bob ecosystem.
- **The ACP surface.** A Bob OS session appears to any ACP client, such as `acpx` or an editor, as an agent. See "The ACP surface".
- **Projects and teams.** One Bob OS installation serves several teams. Each team works in a project with its own agents, sessions, secrets and members, and each member has their own key. Built in a first version. See "Projects and teams".

## The MVP

Agreed at a high level on 2026-11-13.

The MVP is done when one person can do this from start to finish on one machine:

1. Install Bob OS with one command.
2. Write a manifest for a custom Bob agent.
3. Start a session that gives the agent a task on a code repository.
4. Leave, come back, and see what the agent did.
5. Get the result: the agent's answer and its changes.

Everything that this path does not need is outside the MVP.

## The agent manifest

Agreed as a direction on 2026-11-13. The two open points at the end are not settled.

### The idea

A Bob agent is a Bob configuration. Bob already defines each part of that configuration as a file: modes, rules, skills, subagents, MCP servers, and hooks. Bob OS does not invent new formats for these parts. It uses Bob's formats and adds one file that joins them: the manifest.

An agent that works in Bob OS uses the same files that work in Bob IDE and Bob Shell. A user who knows how to configure Bob knows how to write an agent.

### An agent is a folder

```
pr-reviewer/
  agent.md                      the manifest
  skills/
    review-checklist/SKILL.md   a skill
  agents/
    test-runner.md              a subagent
  rules/
    style.md                    a rule that is always active
  hooks/
    check-command.sh            a hook script
```

Only `agent.md` is required. The simplest agent is one file.

### The manifest

The manifest is a Markdown file with a YAML header. This is the format that Bob uses for skills, subagents, and commands. The header lists the parts of the agent. The body is the agent's instructions.

```markdown
---
name: pr-reviewer
description: Reviews pull requests and reports bugs and risky changes.

groups: [read, execute, mcp, skill, subagent]

skills:
  - ./skills/review-checklist

subagents:
  - ./agents/test-runner.md

mcp_servers:
  github:
    url: https://mcp.example.com/github

hooks:
  PreToolUse:
    - matcher: execute_command
      command: ./hooks/check-command.sh

approval: ask

limits:
  max_turns: 50
  max_cost: 20
---

You are a pull request reviewer. You read the changes, run the tests,
and report bugs and risky changes. You do not change code.

Report at most five findings, with the most serious first.
```

### What each part is

| Part | In the manifest | What it is in Bob |
|---|---|---|
| **Identity** | `name`, `description` | The name and purpose of the agent. |
| **Instructions** | The Markdown body | The role and instructions of a custom mode. The agent runs in this mode. |
| **Tool groups** | `groups` | The tool groups that the mode can use: `read`, `edit`, `execute`, `mcp`, `skill`, `todo`, `subagent`, `mode`. |
| **Skills** | `skills` | Skill folders, each with a `SKILL.md`. |
| **Subagents** | `subagents` | Subagent files, in Bob's format for `.bob/agents`. |
| **Extra modes** | `modes` | More custom modes that the agent can switch to, in Bob's custom modes format. |
| **Rules** | The `rules` folder | Markdown rules that are always active. |
| **MCP servers** | `mcp_servers` | Server definitions, in Bob's `mcp.json` format. |
| **Hooks** | `hooks` | Commands that Bob runs at fixed points, such as before a tool call. |
| **Approval** | `approval` | What happens when Bob needs approval for an action: ask a person, or let Bob decide. |
| **Limits** | `limits` | The maximum number of turns and the maximum cost of a session. |

The first nine parts are Bob configuration. Bob OS puts them into the `.bob` folder of the sandbox, and Bob reads them as usual. The last two parts are platform settings. Bob OS applies them.

### What the manifest does not contain

- **Secrets.** The manifest names a secret. Bob OS supplies the value when the session runs.
- **The environment.** A user selects the environment when a session starts. One agent can run in many environments.
- **The task.** A user gives the task when a session starts.

### Open points

- **The model.** Bob selects the model itself, and subagents can select a tier. The draft has no model setting for the main agent.
- **Use of an existing mode.** An agent could name a built-in mode, such as `ask` or `plan`, and have no instructions of its own.

## Environments and the sandbox

Agreed on 2026-11-13.

### Environment and sandbox

- An **environment** is a recipe. It says what a sandbox contains and what it can reach.
- A **sandbox** is one running container, made from an environment, for one session.

In Claude Managed Agents and Omnara, the agent loop runs on the server, and the sandbox only runs tool calls. Bob OS is different. Bob Shell is a complete agent, so Bob runs inside the sandbox, next to the files. The server tells Bob what to do and records what occurs.

### The base image

Bob OS supplies a base image. It contains Bob Shell, the runner that drives Bob Shell, git, and common tools. A new installation has a default environment that uses this image with no changes.

A custom environment builds on the base image. A user adds to it and does not install Bob Shell.

### What an environment configures

| Setting | Meaning |
|---|---|
| **Packages** | Software to add to the base image. |
| **Variables and secrets** | The environment variables that the sandbox gets, and the vault secrets that it can use. |
| **Network** | The hosts that the sandbox can reach. |

An environment does not name a repository. As in Claude Managed Agents, a user attaches the repository when a session starts. One environment then serves many repositories.

### Agent, environment, and session

| Concept | The question it answers | How often it changes |
|---|---|---|
| **Agent** | Who does the work? | Rarely |
| **Environment** | What kind of machine does it run on? | Rarely |
| **Session** | What is the work this time? The task and the repository. | Every run |

A session is one Bob conversation in one workspace. Bob already has this concept: it is the session that Bob Shell creates and can resume. Bob OS adds a sandbox around it and a record of its events.

### The vault

Secrets must be inside the sandbox. Bob calls the model and the MCP servers itself, so the Bob API key and other credentials must be there. This is a known difference from Claude Managed Agents, which keeps secrets outside the sandbox.

Bob OS therefore has a vault:

- A user stores a secret in the vault once, under a name.
- Manifests and environments refer to a secret by name. They never contain the value.
- When a sandbox starts, Bob OS gives it only the secrets that its agent and its environment name.
- Each sandbox gets the Bob API key for its session from the vault in the same way.
- Secret values do not appear in the event log.

Because secrets are inside the sandbox, the network rules of the environment are the main control on where a secret can go.

### Sessions survive the container

A container can stop at any time: when the session is idle, when the machine restarts, or when something fails. A session must not be lost when its container stops.

Bob keeps its own session data in its home folder. Bob OS builds on that data:

- Each session has two volumes that outlive every container: one for the workspace, and one for Bob's home folder with Bob's session data.
- The database holds the event log, the session record, and the id of Bob's session.
- To continue a session, Bob OS starts a new container on the same two volumes, and Bob resumes the conversation.

The volumes and the event log are the durable record of a session. The container can be replaced. Archiving a session removes its volumes.

**Changed in the MVP, to be confirmed by Adam.** The first version of this section said that Bob OS saves Bob's session data in its database. The sandbox that was built keeps it on a volume. On one machine this is as durable, and it avoids an archive and a restore on every turn. A deployment on several machines will need the data in shared storage.

### The life of a sandbox

1. A user starts a session with an agent, an environment, a repository, and a task.
2. Bob OS starts a container from the environment.
3. Bob OS prepares the workspace: it clones the attached repository and puts the agent's files into the `.bob` folder.
4. Bob OS supplies the variables and secrets, and starts Bob with the task.
5. The runner in the sandbox connects outward to the server and sends every event.
6. When Bob finishes a turn, the session goes idle and the container is removed. The two volumes stay.
7. When the user sends a new message, Bob OS starts a new container on the same volumes, and Bob continues.

### Network

- A sandbox can reach the internet. It cannot reach other sandboxes, the Bob OS server, the database, or the machine that it runs on.
- An environment can be restricted to a list of hosts. Bob OS adds the hosts that Bob needs: the repository's host and Bob's own service hosts.
- Before Bob starts, the sandbox checks that these rules are active. If the check fails, the turn ends and Bob does not run.

### In the MVP

- Sandboxes are Podman or Docker containers on one machine. Only Podman is tested.
- The server starts the containers itself, one for each turn.
- A restricted list works by IP address, resolved when a turn starts. DNS stays open.

## Sessions

First draft, not yet agreed.

### What a user can do with a session

- **Start it.** The user names an agent, an environment, a repository, and a first message.
- **Follow it.** The user sees each message, tool call, and status change as it occurs.
- **Talk to it.** The user sends more messages. Bob keeps the earlier turns.
- **Interrupt it.** The user stops the current turn. The session stays available.
- **Restart it.** The user puts a session that is stuck or failed back to a clean idle state, and can move it to a newer agent version. The workspace and Bob's conversation stay.
- **Answer it.** When Bob needs approval for an action, the user approves or refuses.
- **Leave it.** The session continues when the user disconnects. The user connects again later.
- **Get the result.** The user reads Bob's answer and gets the changes that Bob made.
- **Fork it.** The user starts a new session from a copy of this one, for example to try a newer agent version or another approach. The original stays as it is.
- **Archive it.** The user closes the session for good. Its event log stays readable.

### States

A session is in one of three states.

| State | Meaning |
|---|---|
| **Running** | Bob is working on a turn. |
| **Idle** | Bob is not working. The session waits for the user. |
| **Ended** | The session is archived, or it failed and cannot continue. |

Idle is the normal resting state, as in Claude Managed Agents. An idle session is not finished. It always says why it is idle:

- Bob completed its turn.
- Bob waits for an approval.
- The session reached a limit from the manifest.
- The user interrupted the turn.
- The user restarted the session.

### Restart

A restart continues the same session. It is for a session that is stuck or failed, and for moving a session to a newer agent version.

- **What it does.** If a turn is running, Bob OS interrupts it first. Bob OS then clears anything that a failed turn left behind in the runner and the sandbox. The session becomes idle, with the reason that it was restarted. With a message, a new turn starts at once.
- **Agent version.** The user can choose another agent version (a number, or the latest). Bob OS records the change in the event log. The conversation goes on, and the new version's instructions and tools apply from the next turn. A version never changes by itself.
- **What stays.** The session's id, its event log, its workspace, Bob's conversation and its usage.
- **When.** From idle, for any reason, and from running. An archived session cannot be restarted, because its workspace is gone; a fork of a session whose workspace still exists is the way back.
- **Who.** The member who started the session, and admins, as for an interrupt. Only the starter can send a message with the restart, because a turn spends the starter's Bob API key.

### Events

The event log is the record of a session. Every client reads the same log.

| Direction | Events |
|---|---|
| **From the user** | A message, an interrupt, an answer to an approval request. |
| **From the session** | Bob's messages, Bob's plan, tool calls and their results, approval requests, changes of state, and the usage of each turn. |

A client can read the log from the start at any time, and can follow new events as they occur.

### Approvals

The `approval` setting in the manifest decides what happens when Bob needs approval for an action.

- **`ask`:** the session goes idle and adds an approval request to the log. It continues when a user answers.
- **`auto`:** Bob decides by its own safety rules. No person is asked.

### The result

When a turn is complete, the session has:

- **The answer:** Bob's last message.
- **The changes:** the files that Bob changed in the workspace. Bob works on a branch of its own for the session, so the changes are easy to see and to take.
- **The usage:** cost, number of turns, and duration.

The changes leave the sandbox in two ways. The user can download them as a patch at any time. The user can also ask Bob OS to push the session's branch to the repository, and Bob can push branches and open pull requests itself. Both need a git credential in the vault under the name `GIT_TOKEN`. That credential stays outside the sandbox: a git proxy beside the sandbox adds it, and applies the session's push rule.

### Forks

A fork is a new session that starts from a copy of another session.

- **What it copies.** The same agent, environment, repository, push rule and memory stores. The workspace, with every change and every uncommitted file. Bob's conversation, so Bob continues where the original stopped. The user can ask for an empty conversation instead. The rest of Bob's home folder is not copied: Bob OS sets it up again at the next turn.
- **What it changes.** The user can choose another agent version (the default is the original's) and another environment. The fork works on a branch of its own, which starts where the original's branch is.
- **What it does not copy.** The event log: the fork's log starts with a note that names the original and the point it was copied at, and the original's log gets a note that names the fork, unless the original is archived. The usage: the fork's usage and limits start at zero. Memory stores are attached, not copied, so both sessions share them.
- **When.** A session can be forked while it is idle and not waiting for an approval, or after it was archived as long as its workspace still exists. A running session cannot be forked, because a copy taken during a turn is not consistent.
- **Who.** Any member of the project, as for a new session. The fork uses that member's secrets and Bob API key.
- **Secrets.** Bob OS copies no secret from the vault. The copied workspace and conversation can contain a secret value that Bob saw in the original, so the fork's log hides the secrets of everyone who started a session along the chain of forks, as well as the forking member's and the project's. Bob in the fork can still read such a value.

## Deployments

Decided on 2026-11-15: part of the MVP. First version built. The research is in `research/scheduled-deployments.md`.

### The idea

A **deployment** runs an agent on a schedule, as scheduled deployments do in Claude Managed Agents. It is a saved session start plus a schedule: the agent, the environment, an optional repository, the first message, and a cron expression with a time zone. Each time the schedule fires, Bob OS starts a new, ordinary session. The user follows it, talks to it and gets its result like any other session.

A deployment is a file of its own, `deployments/<name>.md`, beside the agents and the environments. The YAML header holds the fields, and the Markdown body is the first message. One agent can have several deployments, each with its own message, repository and schedule, and the agent's folder does not change.

```markdown
---
name: nightly-triage
agent: hello
environment: default
repository: {url: https://github.com/org/repo, push: branches}
schedule: {cron: "0 2 * * *", timezone: America/Chicago}
context: {labels: [bug, p1], team: web}
---

Triage the open issues and write a summary.
```

The optional `context` is a set of keys and values, as the JSON payload of a scheduled run. Each run adds it to the first message, after the message, as a block of JSON.

### Runs

Each firing writes a **deployment run**. It records whether the firing was scheduled or manual, the time it was scheduled for, the agent version, and the session it started or the error that stopped it. A run records whether the session started, not whether the agent's work succeeded: that is in the session.

### Rules

- **The owner.** The member who applies a deployment owns it. Its sessions start as that member, use that member's secrets, and are billed to them. Applying the file again makes the person who applies it the owner.
- **The agent version.** A deployment runs the agent version it names in `agent_version`, or the latest version when it names none. Without `agent_version`, the version is the one that is current when the file is applied, and applying the file again moves it to the latest version.
- **Pause, unpause, run now, archive.** Pause stops the firings, and running sessions continue. Run now starts a session at once, also while the deployment is paused. Archive is final: an archived deployment cannot change again. The owner and every admin can do these four.
- **No backfill.** A firing that was missed while the deployment was paused or the server was down is not made up. After unpause, the schedule continues at its next time.
- **Failures.** An error that can pass, such as a full server, fails the run, and the schedule fires again at its next time. An error that the next firing cannot fix, such as an archived agent or environment or a revoked owner key, fails the run and pauses the deployment, with the reason. The user fixes the cause and unpauses it.
- **Context.** The context is a JSON object of at most 16 KB. Applying the file again replaces it. The API hides secret values in it, as in the message.
- **Hidden secrets.** An edit that sends back the message, the description or the context as the API shows them, with secrets hidden, keeps the stored text. Text that keeps a hidden secret's mark but changes around it is refused: the mark would replace the secret.
- **Approvals.** A scheduled session of an agent with `approval: ask` waits idle for a person, as any session does. The console and the CLI show it as waiting.
- **Time.** The schedule is a five-field cron expression with minute resolution, in an IANA time zone, by the wall clock of that zone. On the day the clocks move forward, a time that does not exist fires at the next valid time: 02:30 fires at 03:00. On the day the clocks move back, a time that occurs twice fires twice. A schedule that never fires, such as 30 February, is refused.

## Memory

First draft, not yet agreed. The plan, with its decisions, is in `research/memory-stores-plan.packed.html`.

### The idea

A session starts with no knowledge of earlier sessions. **Memory stores** let an agent keep what it learns: the conventions of a repository, the preferences of a team, and mistakes not to make again. Bob OS follows the memory stores of Claude Managed Agents.

A memory store is a collection of text files in a project. A user attaches stores when a session starts. Bob OS puts each store into the sandbox as a folder, and Bob reads and writes it with its usual file tools. A rule tells Bob where each store is and what it is for. When a store is read-write, the rule also tells Bob to save, without being asked, what a later session would want to know. When a turn ends, Bob OS saves Bob's changes to the store. The next session that attaches the store sees them.

### What a user can do

- **Create a store.** A store is a small file, `memory/<name>.yaml`, with a name and a description. `bobos apply` creates it, as it creates agents.
- **Fill it.** The user imports a folder of files into a store. The user reads, changes and deletes single memories with the CLI or the API.
- **Attach it.** The user names stores when a session starts, or in a deployment file. Each store is attached with read and write access, the default, or read only. A session has at most 8 stores, and they cannot change while the session lives.
- **Audit it.** Every change to a memory makes a version that names the session or the member that made it. The user can restore an old version, and can redact one to remove a secret.
- **Archive it.** An archived store is read only and cannot be attached to new sessions.

### Rules

- **The server decides what a store keeps.** The sandbox has only a copy. Bob OS refuses changes to a read-only store, links, binary files and files over 100 KB, and removes secret values before it saves a change.
- **The store wins a conflict.** If a memory changed in the store after a session got its copy, Bob OS keeps the store's version and records the conflict in the session's events.
- **Memory is not work.** Memory files never go into the session's branch, its patch or a pull request.
- **Changes save at turn boundaries.** Bob OS saves changes when a turn ends. If a turn fails before it saves, its changes stay in the folder, and the next turn saves them when it ends, unless the store changed first. Another session sees a change after the turn that made it ends.
- **Limits.** A memory is at most 100 KB. A store holds at most 2,000 memories and 20 MB.

### Differences from Claude Managed Agents

- The folder is inside Bob's workspace, at `.bobos/memory/<store>/`, not at `/mnt/memory/`. Bob's file tools refuse paths outside the workspace. A test with real Bob 2.1.0 (`research/memory-probe.sh`, 2026-11-16) showed that Bob lists, searches, reads, writes and edits this folder with no approval, although git excludes it.
- Changes save at turn boundaries, not every 15 seconds.
- A store is smaller: 2,000 memories and 20 MB, not 10,000 memories.

### Open points

- **Later.** Consolidation of a store.

## The `bobos` CLI

First draft, not yet agreed.

The CLI is the main interface to Bob OS. It follows the `ant` CLI of Claude Managed Agents: definitions live in files, one command applies them, and each kind of resource has the same small set of actions.

### The shortest path

```bash
bobos up                                   # start Bob OS on this machine
bobos secrets set BOB_API_KEY              # store the Bob API key in the vault
bobos apply ./pr-reviewer                  # create the agent from its folder
bobos sessions start pr-reviewer \
    --repo https://github.com/acme/shop-api \
    --message "Review pull request 42"
bobos sessions connect <session>           # follow, talk, approve
bobos sessions result <session>            # the answer and the changes
```

### Commands

| Group | Commands | Purpose |
|---|---|---|
| **Platform** | `up`, `down`, `status` | Start, stop, and check Bob OS on this machine. |
| **Definitions** | `apply` | Create or update agents, environments, deployments and memory stores from files. It shows what will change before it changes it. |
| **Agents** | `agents list`, `get`, `versions`, `archive` | See and manage agents. |
| **Environments** | `environments list`, `get`, `archive` | See and manage environments. |
| **Secrets** | `secrets set`, `list`, `delete` | Manage the vault. A value can be set but not read back. `--mine` works on the caller's own member secrets. |
| **Projects** | `projects list`, `create`, `use`, `archive`, `keys list`, `create`, `revoke`, `whoami` | Manage projects and the keys of their members. `--project` selects the project for one command. |
| **Sessions** | `sessions start`, `list`, `get`, `connect`, `send`, `interrupt`, `approve`, `deny`, `events`, `result`, `push`, `fork`, `restart`, `archive` | Run and follow sessions. |
| **Deployments** | `deployments apply`, `list`, `get`, `run`, `pause`, `unpause`, `archive`, `runs` | Run agents on a schedule. `get` shows the next fire times. |
| **Memory** | `memory list`, `ls`, `cat`, `put`, `rm`, `import`, `export`, `versions`, `restore`, `redact`, `archive` | Manage memory stores and their memories. `sessions start --memory <store>[:read_only]` attaches one. |

### `sessions connect`

`sessions connect` attaches the terminal to a session. The user sees the events as they occur, sends messages, interrupts a turn, and answers approval requests. The user can detach at any time, and the session continues.

`sessions send`, `sessions events`, and `sessions result` do the same tasks one at a time, for scripts.

### Rules for every command

- A command that a person can run, a script can run. Each command can print JSON.
- The CLI uses the public API only. It has no private access.
- An agent version that a session used is always recorded, so a result can be traced to an exact definition.

### Where definitions live

A user keeps definitions in a project folder, in version control:

```
my-agents/
  agents/
    pr-reviewer/
      agent.md
      skills/...
  environments/
    python-dev.yaml
  deployments/
    nightly-triage.md
```

`bobos apply` with a folder applies everything in it.

## The console

Direction from 2026-11-14. Not yet designed in detail.

The console is the web UI of Bob OS. It follows two models: the Omnara dashboard and the AgentOS control plane. A user sees and manages the agents that are configured, and follows their sessions.

### What a user does in the console

| Area | What the user does |
|---|---|
| **Agents** | Sees the configured agents. Opens one to see its definition, its versions, and its sessions. Creates or changes an agent in a form or in a manifest editor. |
| **Sessions** | Sees all sessions and their states. Opens one to chat with it, read its event log, stop it, restart it, answer approval requests, and fork it. |
| **Environments** | Sees and manages environments. |
| **Deployments** | Sees each deployment's state, schedule and next run. Creates and edits one in a side panel that previews its next runs and what will change. Pauses and unpauses it from the table, runs and archives it, and follows its runs to their sessions. |
| **Memory** | Sees the memory stores and creates one. Opens a store to browse its files as a tree, read, add, change and delete memories, and see each memory's versions, restore one or redact one. Attaches stores when a session starts and in a deployment. |
| **Secrets** | Adds and removes secrets in the vault. A value cannot be read back. |
| **Usage** | Sees the cost and the activity of agents and sessions. |

### Rules

- The console uses the same API as the CLI. It can do nothing that the CLI cannot do.
- An agent that a user changes in the console is the same stored definition that `bobos apply` creates. The two do not diverge.
- The console follows the IBM Bob visual theme: dark navy background, blue-to-purple accents, IBM Plex type.

The console is not part of the MVP path. The CLI comes first.

## The ACP surface

First draft from 2026-12-04, not yet agreed. A local prototype exists (`bobos acp`).

### The idea

The Agent Client Protocol (ACP) is the open protocol that editors and tools use to talk to a coding agent. Bob OS already uses it inside the sandbox to drive Bob. The ACP surface offers the same protocol on the outside: a Bob OS session appears to an ACP client as an agent.

A user who has an ACP client, such as `acpx` or an editor, can then start and follow a managed session without a Bob OS client. Another agent can do the same, so a managed Bob session can take work from an agent that is not Bob.

### What a user does

The command `bobos acp` is the agent that the ACP client starts. It speaks ACP to the client and uses the Bob OS API for everything else.

```bash
# Follow and talk to a session that exists
acpx --agent 'bobos acp --session <session>' exec 'What did you change so far?'

# Start a new managed session from the client
acpx --agent 'bobos acp --agent pr-reviewer --repo https://github.com/acme/shop-api' \
    exec 'Review pull request 42'
```

| In the ACP client | In Bob OS |
|---|---|
| Open a new session | A new session starts with the agent, environment and repository that the `bobos acp` command names. With `--session`, the client joins that session instead. |
| Send a prompt | A message to the session. The client sees Bob's messages, plan and tool calls as they occur. |
| Cancel | An interrupt of the current turn. |
| Open an earlier session again | The client joins the session and gets its event log from the start. |
| List sessions | The caller's sessions. |
| Answer a permission request | An answer to an approval request. |

### Rules

- **The session does not depend on the client.** A session continues when the client disconnects. Only a cancel interrupts a turn. A client that connects again sees what it missed.
- **The client's answer is the approval.** For an agent with `approval: ask`, the ACP client answers each request, by a person or by the client's own policy. A client that refuses requests automatically refuses the approval.
- **The work stays in the sandbox.** Bob reads and changes files in the session's workspace, not in the folder that the client has open. The changes leave the sandbox as for any session: a patch, a pushed branch, or a pull request.
- **The same API and the same rights.** `bobos acp` uses the public API with the caller's key. It can do nothing that the caller cannot do with the CLI.
- **Nothing is lost.** An event that ACP has no form for, such as a pushed branch or a memory update, reaches the client as extension data, and the turn's result does too.

### Open points

- An editor shows a local folder, and the session works on a copy in the sandbox. How an editor user gets the changes back into the open folder is not designed.
- ACP gives a session its id before the first message. Bob OS starts a session with its first message. The prototype gives a temporary id and keeps the link to the real session on the user's machine, so the id works only there. A session that can start without a message would remove this.
- A session that already waits for an approval when a client joins: the client is not asked about it.
- A client that joins while a turn runs. The rule says that it sees what it missed. The prototype sends the event log only when the client asks to load the session, and it refuses a prompt during a turn, so a client cannot yet follow a turn that another client started.
- Which session actions beyond these the surface offers: fork, restart, push and archive have no ACP form.

The ACP surface is a feature. It is not part of the MVP path.

## Setup and distribution

Agreed in direction on 2026-11-14. The detail is in `docs/DISTRIBUTION.md`.

Deploying Bob OS and using Bob OS are separate, as in Claude Managed Agents.

- **An operator deploys Bob OS without the `bobos` CLI.** Bob OS ships as container images in a registry, with compose files and one settings file. An operator starts it with the container tools of the host, for example Podman on RHEL.
- **`bobos-admin` is the operator's tool.** It is inside the server image. It prepares the database, creates the installation key, the first admin key and the vault key, checks the installation, and makes backups.
- **The `bobos` CLI is a client.** It holds the address of a server and a token. A user can work with several servers and switch between them.
- **`bobos local up` is the one-command start.** It runs the same deployment on the user's own machine. This keeps the shortest path of the MVP: one command, then work.
- **Secrets of the server stay on the server.** The key of the vault is a setting of the deployment. No client holds it.
- **A pipeline builds and publishes every release.** It tests the code, builds the images, starts the deployment and tests it, and publishes the release.

A later step moves the sandboxes behind a runner of their own, so that the server does not need access to the container engine and sandboxes can run on other hosts.

## Projects and teams

Agreed in direction on 2026-11-15; first version built. The detail is in `docs/PROJECTS.md`.

### The idea

A **project** is a separate Bob OS workspace for one team. It has its own agents, environments, secrets, sessions, events, usage and members. A key of one project cannot see or change anything in another project. A thing of another project looks as if it did not exist.

One Bob OS installation holds many projects. A team does not need its own installation to be separate from other teams.

### Terms

| Term | Meaning |
|---|---|
| **Installation** | One running Bob OS: one server and one database. On a user's machine, `bobos local` calls it a stack. |
| **Project** | A workspace inside an installation. Every agent, environment, secret, session and event belongs to exactly one project. |
| **Admin** | A named API key of the installation, not of one project. An admin creates and manages projects and works in any project. |
| **Member** | A named API key of one project. A member works only in that project. There are no user accounts and no sign-in in the first version. |
| **Role** | `admin` or `member`. There is no other role. |
| **Installation key** | The token of the server, made by `bobos-admin`. It can do everything an admin can do. The operator uses it to start, for example to create the first admin. |
| **Project secret** | A secret that every session of the project can use. An admin sets it. |
| **Member secret** | A secret that one member sets for themselves. Only the sessions that this member started use it. |

### Roles

Changed on 2026-11-16: an admin is an admin of the whole installation, not of one project.

An `admin` does the admin work of the installation. An admin creates, archives and manages projects, creates and revokes admin keys and member keys, sets project secrets, and works in any project with the same rights as a member there. Each admin has their own named key, so an admin can be removed alone, and the usage shows who did what.

A `member` belongs to one project and sees nothing outside it. In that project, a member sees everything, applies agents and environments, starts sessions, and keeps their own member secrets. A member cannot set project secrets or manage keys, so a member cannot make other people's sessions use a key they chose.

Only the person who started a session can send it a message or push its branch, also when another person is an admin. The starter and every admin can interrupt it, answer its approvals and archive it.

### Secrets and cost

A turn runs with the secrets of the member who started the session. For each name, Bob OS uses that member's own secret, and else the project secret. A member stores their own `BOB_API_KEY`, so the Bob credits of a session go to its starter. This is the reason for the message rule: another person's message would spend the starter's credits.

Members of one project trust each other. They share the agents of the project and see every session.

### What does not change

- An agent is still a file, and `bobos apply` still creates it.
- A project named `default` always exists. A single person with the installation key works in it, with one command and no sign-in step, as before.
- The customer can still host all of it. Nothing needs an outside service.

### Open points

1. **Sign-in.** User accounts, or the customer's identity provider (OIDC), in place of one key per member.
2. **Limits for each project.** The cost for each month, the sessions that run at the same time, and the environments and network modes that agents may use.
3. **Shared things.** Agents or environments that all projects of an installation can use, for example a company-wide base environment.
4. **Approvals.** Whether an agent can require that a role other than the session's starter approves an action.
5. **Sandbox isolation between projects.** Sandboxes of a project on another host. Today all projects share one host and one sandbox limit.
6. **An audit log** of changes to projects, keys and secrets.

## Technology decisions

Agreed as a direction on 2026-11-14.

### Bob OS is built on AgentOS

Bob OS is an AgentOS deployment, as Ixora is. AgentOS supplies the server, the API, sessions, runs, approvals, the job queue, and versioned agent definitions. Bob OS does not rebuild them.

We extend Agno where Bob OS needs something that Agno does not have. We do not work around Agno.

### What we reuse

| From | What |
|---|---|
| **AgentOS** | The API server, sessions and runs, approvals, the durable job queue, event streaming, and stored agent definitions with versions. |
| **Agno's sandbox** | The pattern only: a whole external agent in a container, with the session carried from turn to turn. Bob OS has its own sandbox code and uses Agno exactly as released, with no patches. A second backend that runs on Agno's sandbox code, with patches to Agno, is kept as an option. |
| **bob-agent-sdk** | The Bob harness, and `BobAgent`, which already serves Bob through the AgentOS API. |
| **Ixora** | Manifest-based, dynamic agents: a manifest is compiled into a stored agent definition, with draft and published versions. Also the CLI patterns for running and driving a self-hosted stack. |

### What we build

| Piece | Why |
|---|---|
| **The sandbox** | A container manager, a runner that executes one turn of Bob inside the container, a firewall for each turn, and the AgentOS agent that drives them. Agno's own sandbox accepts only its Claude Code and Codex agents and needs changes for Podman. |
| **The base image** | An image with Bob Shell and the runner. |
| **The manifest compiler** | It turns `agent.md` and its folder into a stored agent definition. It follows the Ixora rule: the manifest is an input format, and only the compiled definition is stored. |
| **Environments** | AgentOS has no environment resource. A sandbox is defined in server code. Bob OS makes it a resource that a user defines in a file. |
| **Repository on the session** | Agno fixes the repository on the agent. Bob OS attaches it when a session starts. |
| **The vault** | AgentOS has no secret store. |
| **The `bobos` CLI** | The interface to all of the above. |

### Languages

| Part | Language | Reason |
|---|---|---|
| **The `bobos` CLI** | TypeScript | The same as the Ixora CLI and the AgentOS SDK, so their patterns and code carry over. Bob Shell is also a Node package, so a Bob user already has Node. |
| **The server and the sandbox runner** | Python | AgentOS and `bob-agent-sdk` are Python. |

### How the concepts map

| Bob OS | AgentOS |
|---|---|
| Agent | A stored agent definition (a component) with versions. |
| Environment | New. It selects and configures the sandbox. |
| Session | A session. |
| One turn of a session | A run. |
| Event | A run event. |
| Approval request | A paused run and its approval. |

### Known risks

- Bob OS uses some internal Agno code for external agents and human approval. Upstream changes can affect us. It no longer depends on Agno's sandbox code.
- Bob OS is tested on Podman only. Docker is not tested.
- Bob drops an invalid subagent file without a message. Bob OS checks subagent files itself when an agent is applied. It has no such check for skills and modes yet.

## How we use this document

- Adam and Claude agree on each section before it is final.
- The agreed document has priority over the code. If the code must differ, the document changes first.
- The document says what Bob OS does and why. Claude decides how, and records the main technology choices in a separate section.

## Prior art

| Project | What Bob OS takes from it |
|---|---|
| [Claude Managed Agents](https://platform.claude.com/docs/en/managed-agents/overview) | The product model and the user experience: manifest, CLI, environments. |
| [Omnara](https://docs.omnara.com/introduction) | The same model as open source and self-hosted. |
| [AgentOS (Agno)](https://docs.agno.com/) | A runtime and API for agents and sessions. |
| [ixora](https://github.com/ibmi-agi/ixora) | A CLI that installs and operates a self-hosted agent platform. |
| [bob-agent-sdk](https://github.com/ajshedivy/bob-agent-sdk) | The harness that runs Bob as an agent. |
