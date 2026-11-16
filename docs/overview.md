# Overview

Bob OS runs custom IBM Bob agents without a person at the keyboard. You describe an agent in a folder of text files. Bob OS runs each task of that agent in its own container, records everything Bob does, asks you before sensitive actions, and gives you Bob's answer and Bob's changes. Everything runs on machines you control.

## What you get

- **Agents as files.** An agent is a folder with an `agent.md` manifest. The folder uses Bob's own formats for skills, subagents, rules, modes, MCP servers and hooks. You keep it in git.
- **A sandbox for every turn.** Bob works in a container with your repository, not on your machine.
- **Sessions you can leave.** A session continues when you disconnect. You come back later and read the full event log.
- **Approvals.** When the agent is set to ask, Bob waits for your Allow or Deny before a sensitive action.
- **Results.** Bob's last answer, the changed files as a patch, and a git branch you can push.
- **Two surfaces.** The `bobos` CLI and a web console do the same work through the same API.

## The concepts

| Term | Meaning |
|---|---|
| **Agent** | Who does the work. A folder with `agent.md`, applied to the server with `bobos apply`. Each change makes a new version. |
| **Environment** | What the sandbox contains and what it can reach: extra packages, variables, secrets, network rules. The `default` environment is the base image unchanged. |
| **Session** | One task: an agent, an environment, an optional git repository and your first message. A session has turns: one turn for each message you send. |
| **Event** | One entry in a session's log: a message, a tool call, an approval request, a state change. |
| **Memory store** | Text files that sessions attach, so that an agent keeps what it learns from one session to the next. See [Memory stores](guides/memory.md). |
| **Vault** | The encrypted store for secrets such as `BOB_API_KEY`. You can set a value but never read it back. |
| **Console** | The web UI at `<server>/console/`. |
| **Project** | A separate workspace for one team, with its own agents, environments, secrets, sessions and usage. Every installation has the project `default`. |
| **Member** | A person in a project. A member is an API key with a name and a role: `admin` or `member`. |

## How a session runs

```mermaid
flowchart LR
    U["You: bobos CLI or console"] -->|HTTPS + key| S["Bob OS server"]
    S --> DB[("Postgres: agents, sessions, events, encrypted secrets")]
    S -->|starts one container per turn| X["Sandbox container"]
    X --> B["Bob Shell"]
    B -->|model calls, git, tools| N["Internet (Bob service, git host)"]
    X -->|events| S
```

1. You start a session. The server stores it and starts a sandbox container from the session's environment.
2. On the first turn, the sandbox clones the repository and creates a branch for the session. Bob OS writes the agent's files where Bob reads them.
3. The server gives the sandbox `BOB_API_KEY` and the other secrets that the agent and the environment name.
4. Bob works on your message. Every event goes to the server and into the log. An approval request pauses the turn until you answer.
5. When the turn ends, Bob OS commits Bob's changes on the session branch. The container is removed. Two volumes keep the workspace and Bob's own session data.
6. Your next message starts a new container on the same volumes, and Bob continues the same conversation.

One person on one machine works in the project `default` and needs nothing more. A team gets its own project, and each member gets their own key; see [Projects and members](guides/projects-and-members.md).

A session is **running** while a turn works, **idle** between turns (with a reason, for example `end_turn` or `awaiting_approval`), and **ended** when you archive it.

## Self-hosted

Every part runs on your infrastructure: the server, the database, the sandboxes and the console. Nothing depends on a service from IBM except Bob's own model service, which Bob calls from the sandbox with your Bob API key. The same images run on a laptop and on a Linux server.

## The three pieces

| Piece | Who uses it | What it is |
|---|---|---|
| Deployment bundle | An operator | Container images, compose files and one `.env` file. Started with `podman compose` or `docker compose`. |
| `bobos-admin` | An operator | A command inside the server image: database migration, keys, health checks, backups. |
| `bobos` CLI | Every user | A client that holds a server URL and a token: the installation key, an admin key or a project key. `bobos local` also runs the bundle on your own machine. |

## Next steps

- [Quickstart](quickstart.md): run a first session on your machine.
- [Define an agent](guides/define-an-agent.md): build your own agent folder.
- [Deploy on a server](operate/deploy.md): run Bob OS for a team.
- [Security](security.md): what the sandbox protects and what it does not.
