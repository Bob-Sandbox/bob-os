# Bob OS: an architecture for self-hosted, managed IBM Bob agents

Technical white paper. Bob OS 0.5.0, November 2026.

## Abstract

IBM Bob is a coding agent that a person drives from an IDE or from Bob Shell, its command-line program. A team that wants Bob to work without a person at the keyboard must build the surrounding system itself: a place for the agent to run, a way to follow and stop it, a record of what it did, and controls on what it can reach. Bob OS is that system. A user describes an agent in a folder of text files, and Bob OS runs each task of that agent in a container on infrastructure that the customer hosts.

This paper describes the architecture of Bob OS. Bob OS has no agent loop of its own. It starts Bob Shell through the Agent Client Protocol (ACP), with the `bob-agent-sdk` library as the client. Bob runs inside the sandbox, next to the files it works on, and the server only instructs the sandbox and records what occurs. Because Bob holds its model credential and runs shell commands, the paper treats every command in the sandbox as possibly hostile. It describes the controls that follow from that assumption: a hardened container for each turn, a firewall inside the turn's network namespace, a git proxy that keeps the git token out of the sandbox, and redaction of secrets before anything is stored. It then describes projects and members, which let several people with their own Bob API keys share one installation without seeing the work of other teams. The paper ends with the test evidence and the known limits.

## Contents

1. [Introduction](#1-introduction)
2. [Background](#2-background)
3. [Design goals and assumptions](#3-design-goals-and-assumptions)
4. [Architecture overview](#4-architecture-overview)
5. [Driving Bob through ACP](#5-driving-bob-through-acp)
6. [Agent definitions](#6-agent-definitions)
7. [The server](#7-the-server)
8. [Turn execution](#8-turn-execution)
9. [The sandbox](#9-the-sandbox)
10. [Network control](#10-network-control)
11. [Repository access](#11-repository-access)
12. [Secrets](#12-secrets)
13. [Projects and members](#13-projects-and-members)
14. [Security analysis](#14-security-analysis)
15. [Clients](#15-clients)
16. [Deployment and release](#16-deployment-and-release)
17. [Evaluation](#17-evaluation)
18. [Limitations and future work](#18-limitations-and-future-work)
19. [Conclusion](#19-conclusion)

[Appendix A: limits and defaults](#appendix-a-limits-and-defaults) · [Appendix B: source documents](#appendix-b-source-documents)

---

## 1. Introduction

### 1.1 The problem

An agent that works alone needs more than a model and a set of tools. It needs a machine where its commands cannot damage anything else. It needs credentials, and a limit on where those credentials can go. The people responsible for it need to see what it does, to stop it, and to approve its sensitive actions. When it finishes, they need its answer and its changes in a form they can review.

Hosted platforms such as Claude Managed Agents supply these parts for their own agents. Bob has no equivalent, and many Bob customers cannot send their code to a hosted service. Bob OS supplies the same parts for Bob, in a form that runs completely on the customer's infrastructure.

### 1.2 The approach

Bob OS follows the model that Claude Managed Agents and Omnara established. A user works with four concepts.

| Concept | Meaning |
|---|---|
| Agent | The definition of a custom Bob agent: a folder with an `agent.md` manifest, in Bob's own file formats. Each change makes a new version. |
| Environment | A recipe for the sandbox: packages, variables, secrets and network rules. |
| Session | One task. It joins an agent, an environment, an optional git repository and a first message. A session has one turn for each message from the user. |
| Event | One entry in the log of a session: a message, a tool call, an approval request or a state change. |

Bob OS differs from those platforms in one structural way. Their agent loop runs on the server, and the sandbox only executes tool calls. Bob Shell is a complete agent, so in Bob OS the agent itself runs inside the sandbox. This choice makes every capability of Bob available to a managed agent without new code. It also puts the model credential inside the sandbox, and much of the security design in this paper follows from that fact.

### 1.3 Scope of this paper

Sections 2 and 3 give the background and the design goals. Sections 4 to 8 describe the system and follow one turn through it. Sections 9 to 12 describe the sandbox and its controls. Section 13 describes projects and members, which let several people share one installation, and section 14 analyses the security of the whole. Sections 15 and 16 cover the clients and the delivery. Section 17 reports how the design was tested, and section 18 states what it does not do.

The paper describes the code of release 0.5.0. Code excerpts are from that release and are shortened where marked.

## 2. Background

### 2.1 Bob Shell

Bob Shell is the command-line form of IBM Bob, distributed as the npm package `@ibm/bob`. It reads its configuration from files: custom modes, rules, skills, subagents, MCP server definitions and hooks. It keeps its conversations in its home folder and can resume one by its id. The sandbox image of Bob OS 0.4.0 contains Bob Shell 2.1.0.

### 2.2 The Agent Client Protocol

The Agent Client Protocol (ACP) is an open protocol between a client, such as an editor, and a coding agent. The messages are JSON-RPC, one message on each line, on the agent's standard input and output. The client creates a session, sends a prompt, and receives a stream of updates: text, plans, tool calls and tool results. When the agent needs permission for a tool call, it sends a request to the client and waits for the answer. Bob Shell acts as an ACP agent when it starts as `bob acp`.

### 2.3 bob-agent-sdk

`bob-agent-sdk` is a Python library that runs Bob as an agent from a program. It is the ACP client: it starts `bob acp`, manages the session, and gives the caller typed messages, a permission callback, hooks and usage limits. It uses the Python package `agent-client-protocol` 1.0.0. The SDK is a public project. Bob OS keeps a copy of it in its repository (`runtime/vendor/bob-agent-sdk/`) so that a build does not depend on another repository.

### 2.4 AgentOS

AgentOS is the server framework of Agno. It supplies a web application, storage for versioned agent definitions, storage for sessions and runs, a pause for human approval, and run cancel. Bob OS is an AgentOS deployment and uses Agno 3.2.0 exactly as released, with no patches.

## 3. Design goals and assumptions

### 3.1 Goals

The product specification (`SPEC.md`) states eight principles. Five of them determine the architecture.

The first is that the agent is Bob. Bob OS contains no second agent loop and is not a general agent framework. An improvement to Bob is an improvement to every managed agent.

The second is that an agent is a file. The manifest and the files beside it are the full definition of an agent, in the formats that Bob already uses. A person can read them, review them and keep them in version control.

The third is that every session runs in a sandbox. A managed agent does its work in an isolated environment, and sessions do not share state.

The fourth is that the customer can host all of it. No part requires a service that IBM hosts, except Bob's own model service, which Bob calls from the sandbox.

The fifth is that the agent works alone and the user stays in control. A session continues without supervision. The user can see everything that the agent does, send new instructions, stop the session, and approve or refuse sensitive actions.

### 3.2 Threat assumptions

Bob runs commands on its own, on code from a repository, with a model credential in its environment. The design assumes that any command in the sandbox can be hostile. The cause can be a prompt injection in the repository, a bad dependency, or a mistake by Bob. The design also assumes that such a command has everything that Bob has: the same user, the same files, the same environment and the same network.

The design does not defend against a client that holds the installation key, which gives full access to one installation. Inside a project, it does not defend one member against another: the members of a project share its agents and its project secrets, and see each other's sessions. It also does not defend against the operator, who controls the host, the configuration and the vault key.

### 3.3 Consequences

Two consequences shape the remainder of the design. Approval is a control on what Bob does. It cannot contain a command once that command runs, so the container and its network rules must do that. And nothing that the sandbox reports can be trusted without a check, so the server validates every message from the sandbox and keeps its own count of the session's limits.

## 4. Architecture overview

### 4.1 Components

```mermaid
flowchart TB
    subgraph clients["Clients"]
        CLI["bobos CLI<br/>(TypeScript)"]
        WEB["Console<br/>(React, static files)"]
    end

    subgraph host["One host: Podman or Docker"]
        subgraph stack["Compose stack"]
            SRV["Bob OS server<br/>(Python, AgentOS)"]
            PG[("Postgres 17<br/>agents, sessions, events,<br/>encrypted secrets")]
        end
        ENG["Container engine socket"]
        subgraph turn["One turn (one network namespace)"]
            INFRA["infra container<br/>owns the namespace"]
            FW["egress helper<br/>sets the firewall, exits"]
            GIT["git proxy<br/>holds GIT_TOKEN"]
            RUN["turn container<br/>runner + Bob Shell"]
        end
        VOL[("2 volumes per session<br/>workspace, home")]
    end

    BOBAPI["Bob model service"]
    GH["Git host"]

    CLI -->|"HTTPS, bearer token"| SRV
    WEB -->|"HTTPS, bearer token"| SRV
    SRV --> PG
    SRV -->|"engine CLI"| ENG
    ENG --> turn
    SRV <-->|"JSON lines on stdin and stdout"| RUN
    RUN --- VOL
    RUN -->|"HTTPS"| BOBAPI
    RUN -->|"git over loopback"| GIT
    GIT -->|"HTTPS + token"| GH
```

*Figure 1. The components of one installation and the containers of one turn.*

Bob OS has six parts. The server holds the API, the session state, the event log, the vault and the environments, and it starts turns. The sandbox package holds the container manager, the firewall, the git proxy and the runner, which is the process that executes one turn inside a container. The runtime package holds the turn logic: it writes the agent's files, prepares the workspace, runs Bob through `bob-agent-sdk`, and reports the changes. The `bobos` CLI and the web console are clients of the API. The deployment bundle is two container images and the compose files that start them.

| Part | Folder | Language |
|---|---|---|
| Server | `server/` | Python |
| Sandbox | `sandbox/` | Python |
| Runtime | `runtime/` | Python |
| `bob-agent-sdk` (copy) | `runtime/vendor/bob-agent-sdk/` | Python |
| CLI | `cli/` | TypeScript |
| Console | `console/` | TypeScript, React |
| Deployment bundle | `deploy/`, `images/` | Compose, Containerfiles |

### 4.2 The division between server and sandbox

The server and the sandbox have separate responsibilities, and the security of the system depends on that separation. The sandbox runs the agent loop and holds the files of the task. The server holds everything that must outlive a container or must not be changed by the agent.

| Responsibility | Server | Sandbox |
|---|---|---|
| The agent loop: model calls and tool calls | No | Yes, in Bob Shell |
| The files of the task | No | Yes, on the workspace volume |
| The session record and the event log | Yes, in Postgres | A copy of the record only |
| Session limits: model requests and cost | Counts the totals | Receives what is left |
| Secrets at rest | Yes, in the vault | No |
| The git token | Passes it to the git proxy | Never in the turn container |
| Redaction of secret values | Yes, before storage | No |
| Approval decisions | Records and delivers them | Bob waits for them |

### 4.3 Reuse

Bob OS takes three things from other projects. From AgentOS it takes the web application, the storage of versioned agent definitions, sessions and runs, the pause for human approval, and run cancel. From `bob-agent-sdk` it takes the ACP client for Bob Shell. From Bob it takes the file formats, so that an agent that works in Bob IDE works in Bob OS.

Bob OS builds the parts that none of these have: the `/v1` API, its own session state machine and event log, the manifest compiler, environments, the vault, the sandbox with its firewall and git proxy, the CLI and the console.

## 5. Driving Bob through ACP

### 5.1 The Bob process

Bob OS does not speak ACP itself. The runtime calls `bob-agent-sdk`, and the SDK starts Bob Shell as a child process with one command:

```python
# runtime/vendor/bob-agent-sdk/src/bob_agent_sdk/client.py
cmd = [cli, "acp"]
for enabled, flag in (
    (opts.auto_approve, "--auto-approve"),
    (opts.trust, "--trust"),
    (opts.accept_license, "--accept-license"),
    (opts.disable_mcp, "--disable-mcp"),
    (opts.disable_subagents, "--disable-subagents"),
):
    if enabled:
        cmd.append(flag)
```

In Bob OS the command is `bob acp --trust --accept-license`. The flag `--auto-approve` is added only when the manifest has `approval: auto`. The Bob API key reaches Bob as the environment variable `BOB_API_KEY`.

### 5.2 The protocol exchange of one turn

```mermaid
sequenceDiagram
    participant SDK as bob-agent-sdk (ACP client)
    participant BOB as Bob Shell (bob acp)

    SDK->>BOB: initialize (protocol version, client info)
    BOB-->>SDK: agent capabilities (with "bob/extensions")
    alt first turn of the session
        SDK->>BOB: session/new (cwd, MCP servers, _meta: bob/mode)
        BOB-->>SDK: session id
    else later turn
        SDK->>BOB: session/resume (session id, cwd, MCP servers)
        SDK->>BOB: session/set_mode
    end
    SDK->>BOB: session/prompt (the user's message)
    loop while Bob works
        BOB--)SDK: session/update (text chunk, plan, tool call, tool result)
        opt Bob needs approval
            BOB->>SDK: session/request_permission (tool call, options)
            SDK-->>BOB: allow_once or reject_once
        end
        SDK->>BOB: _bob/task/export (usage: model requests, cost)
    end
    BOB-->>SDK: prompt result (stop reason)
    Note over SDK,BOB: An interrupt is session/cancel. Bob then ends the prompt with "cancelled".
```

*Figure 2. The ACP messages between the SDK and Bob Shell during one turn.*

Bob calls only two methods of the client: `session/update` and `session/request_permission`. The SDK declares no client capabilities, so Bob does not ask the client to read files or to run terminals. Bob does that work itself, inside the sandbox. This is the reason that the files, the tools and the agent loop are all in one place.

Bob OS uses two Bob extensions to ACP. The first selects the mode: the SDK sends a mode slug in the metadata of `session/new`, under the key `bob/mode`. Bob OS writes the agent's instructions as a custom Bob mode, and Bob starts in it. The second reports usage: the method `_bob/task/export` returns the number of model requests and the cost of the conversation. The SDK reads it at each tool call. Session limits work only when Bob reports the capability `bob/extensions`.

Bob does not offer selection of the main model over ACP, so an agent cannot set it. A subagent file can set `modelTier` to `fast`, `premium`, `ultra` or `explorer`.

A later turn of a session resumes Bob's own conversation. The SDK calls `session/resume` with the session id that Bob created on the first turn. Bob keeps that conversation in its home folder, which is on a volume of the session (section 9.4).

### 5.3 The options of a turn

The runtime builds one options object for each turn. It is the complete configuration of Bob for that turn.

```python
# runtime/bobos_agent/turn.py (shortened)
options = {
    "cwd": str(path),                               # /workspace or /workspace/repository
    "mode": layout.mode,                            # the agent's own Bob mode
    "auto_approve": definition.approval == "auto",
    "max_turns": self.remaining()[0],               # what the session's limits leave
    "max_cost": self.remaining()[1],
    "mcp_servers": layout.mcp_servers,              # in memory only, secrets filled in
    "hooks": hooks,                                 # the agent's hook commands
    "hook_scope": "global",                         # in Bob's settings under HOME, not in the repository
    "trust": True,
    "accept_license": True,
    "include_partial_messages": True,               # stream text as it is written
}
if earlier:
    options["resume"] = earlier                     # Bob's session id from the turn before
```

The SDK returns typed messages. The runtime reduces them to five event kinds: `text`, `plan`, `tool_call`, `tool_result` and `usage`. Every other part of Bob OS sees Bob only through these five kinds.

### 5.4 Approvals

When the manifest has `approval: ask`, the runtime gives the SDK a permission callback.

```python
# runtime/bobos_agent/turn.py
async def can_use_tool(tool: sdk.ToolUseBlock, context: sdk.ToolPermissionContext) -> sdk.PermissionResult:
    allowed = await approve(tool_name(tool), tool.input, tool.id)
    return sdk.PermissionResultAllow() if allowed else sdk.PermissionResultDeny()
```

Bob sends `session/request_permission` and waits. The callback waits for a person, and the SDK then answers Bob with the option `allow_once` or `reject_once`. Section 8.3 follows the request from Bob to the user and back. When no callback is present, or the turn is interrupted, the SDK answers `cancelled` and Bob does not run the tool.

### 5.5 Hooks

Bob runs hook commands at fixed points, for example before a tool call. The SDK registers one fixed `curl` command for every hook event in Bob's settings. That command posts the event to a small HTTP server that the SDK runs on the loopback address, with a random port and a bearer token. The SDK then calls the Python callback for the event.

Bob OS uses this mechanism for two purposes. The first is to run the hook commands of the agent's manifest. The runtime passes the event to the command as JSON on standard input. Exit code 2 blocks the action, and a hook that runs longer than its timeout denies a tool call or a permission request. The second purpose is to learn Bob's tool names. An ACP tool call does not carry the name that Bob uses for a tool, such as `execute_command`, but a hook event does. Hooks are therefore always on, and the events and approval requests of Bob OS show Bob's own tool names.

The hook server does not take approval decisions. A command that Bob runs has Bob's environment and can call the hook server. It can cause the agent's own hooks to run. It cannot answer a permission request, and it cannot change the tool name that a request shows.

### 5.6 Limits

The manifest can set two limits for a session: `max_turns`, which counts model requests, and `max_cost`, which counts Bobcoins. The server owns the totals. Before each turn it computes what the session has left and sends that amount to the sandbox as the budget of the turn. The SDK checks the usage at each tool call and stops Bob when the budget is used. Because the server adds up the usage that each turn reports, nothing that Bob writes on the volumes can change the totals.

## 6. Agent definitions

### 6.1 The agent folder

An agent is a folder, and only `agent.md` is required.

```
pr-reviewer/
  agent.md                      the manifest
  skills/review-checklist/SKILL.md
  agents/test-runner.md         a subagent
  rules/style.md                a rule that is always active
  hooks/check-command.sh        a hook script
```

The manifest is a Markdown file with a YAML header. The header lists the parts of the agent, and the body is the agent's instructions.

```markdown
---
name: pr-reviewer
description: Reviews pull requests and reports bugs and risky changes.

groups: [read, execute, skill, subagent]

skills:
  - ./skills/review-checklist

subagents:
  - ./agents/test-runner.md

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
```

Most keys are Bob configuration: the tool groups, skills, subagents, extra modes, MCP servers and hooks. Two are settings of the platform, which Bob OS applies itself: `approval` and `limits`. The manifest contains no secret values, no environment and no task. It names the secrets that it needs, and the user selects the environment and gives the task when a session starts.

### 6.2 Compilation

```mermaid
flowchart LR
    F["Agent folder<br/>agent.md + files"] -->|"bobos apply<br/>(CLI or console reads the files)"| P["Payload<br/>manifest, instructions, files"]
    P -->|"POST /v1/agents/apply"| C["Manifest compiler<br/>(server)"]
    C -->|"strict checks"| D["Compiled definition<br/>plain JSON, under 700 KB"]
    D -->|"stored as a new version"| S[("Agno component store")]
    S -->|"each turn"| R["Runtime in the sandbox"]
    R --> M["Files where Bob reads them"]
```

*Figure 3. The path of an agent definition from a folder to the sandbox.*

The client reads the folder and sends the manifest, the instructions and the files that the manifest names. The server compiles them into one JSON document, the compiled definition, and stores it as a version of an Agno component. The manifest is an input format: only the compiled definition is stored. A new version is created only when the compiled definition changes, so a session can always be traced to the exact definition that it used.

The compiler refuses what it does not understand. An unknown key is an error that names the key, and every path must stay inside the agent folder. Each subagent file is checked in detail, because Bob drops an invalid subagent file without a message.

### 6.3 Placement in the sandbox

At the start of each turn, the runtime writes the parts of the agent where Bob reads them. It writes almost everything under the home folder, so that the user's repository stays unchanged.

| Part of the agent | Bob reads it from |
|---|---|
| Instructions and tool groups (the agent's own mode), and the `modes` file | `$HOME/.bob/settings/custom_modes.yaml` |
| Skills | `$HOME/.bob/skills/<name>/` |
| Rules | `$HOME/.bob/rules/<file>.md` |
| Subagents | `<workspace>/.bob/agents/<name>.md`, listed in `.git/info/exclude` |
| The whole agent folder | `$HOME/.bobos/agent/`. Hook commands that start with `./` run from here. |
| MCP servers | Session options in memory. `${NAME}` is replaced from the environment. |

Subagent files are the one exception, because Bob reads them only from the workspace. The runtime excludes them from git, and they never appear in the reported changes. MCP server definitions are never written to disk, because they can contain secret values after the placeholders are replaced.

Before the runtime writes these files, it clears `$HOME/.bob` except Bob's conversation store. A rule, a skill or a setting that Bob wrote in an earlier turn is therefore not active in the next one.

## 7. The server

### 7.1 An AgentOS deployment

The server is a FastAPI application inside AgentOS. Bob OS builds a base application with its own middleware and routes, and then passes it to AgentOS.

```python
# server/src/bobos_server/app.py
agent_os = AgentOS(
    id="bobos", name="Bob OS", version=__version__,
    db=state.agno_db, base_app=base, lifespan=lifespan, telemetry=False,
    settings=AgnoAPISettings(docs_enabled=True),
    cors=CORSConfig(origins=[]),
)
app = agent_os.get_app()
```

The Bob OS API is under `/v1`. Of the standard AgentOS routes, the server serves only read-only ones: health, info, configuration, agent reads and the API documents. Every other AgentOS route answers 404, because it would go around `/v1` and the redaction that `/v1` applies. WebSocket connections are refused.

The concepts of Bob OS map to AgentOS as follows.

| Bob OS | AgentOS |
|---|---|
| Agent | A stored component with versions. Its configuration is the compiled definition. |
| Session | An Agno session with the same id. |
| Turn | One run. |
| Approval request | A paused run. The decision continues the run. |
| Interrupt | A run cancel. |
| Environment, vault, event log, session state | No equivalent. New in Bob OS. |

For each turn, the server builds an agent object, `NativeBobAgent`, and runs it. This object is an Agno external agent. It calls no model. It starts the containers of the turn, sends the turn to the runner, and yields Agno run events from what the runner reports.

```python
# The server's call for one turn, in outline
agent = NativeBobAgent.from_definition(
    definition,                       # the compiled agent definition
    id=agent_id, db=agno_db,
    image=environment_image,
    env={"BOB_API_KEY": ..., ...},    # variables and secrets for the turn container
    git={"url": ..., "push": "branches", "token": ...},   # for the git proxy only
    network={"mode": "restricted", "allow": [...]},
    redact=redactor,
)
async for item in agent.arun(text, session_id=sid, run_id=rid, stream=True,
                             stream_events=True, metadata={"bobos": {...}}):
    ...
```

### 7.2 Storage

Postgres is the only database, and it has two schemas. Agno creates and manages the tables of the schema `agno`, which holds the agents and their versions, the sessions, the runs and the approvals. Bob OS owns the schema `bobos`, which holds the projects, the keys of their members, the secrets, the environments, the sessions, the events, the deployments and their runs, and a schema version.

The server never creates or changes tables. The operator command `bobos-admin migrate` does that. At start, the server checks the schema version and stops with a message when the version is not the one that it needs.

### 7.3 Session states

A session is in one of three states: `running`, `idle` or `ended`. An idle session always carries a reason.

```mermaid
stateDiagram-v2
    [*] --> idle: session created
    idle --> running: message or push
    running --> idle_approval: Bob asks for approval
    idle_approval --> running: last pending decision given
    running --> idle: turn ends (end_turn, limit, interrupted, error)
    idle --> ended: archive
    idle_approval --> ended: archive
    running --> ended: archive
    ended --> [*]

    idle_approval: idle (awaiting_approval)
```

*Figure 4. The states of a session.*

Idle is the normal resting state, and an idle session is not finished. While a session waits for an approval, its state is `idle`, but its turn and its container are still live: Bob waits inside the container for the decision.

### 7.4 The event log

The event log is the record of a session, and every client reads the same log. Each event has a sequence number that starts at 1 and has no gaps. The server takes the next number under a row lock on the session, in the same transaction as the insert.

| Group | Event types |
|---|---|
| From the user | `user.message`, `user.interrupt`, `user.approval` |
| From Bob | `agent.message`, `agent.plan`, `agent.tool_call`, `agent.tool_result` |
| Approval | `approval.requested` |
| Session | `session.state`, `turn.completed`, `session.error` |
| Repository | `repository.pushed`, `repository.push_refused`, `repository.pull_request` |
| Stream only, not stored | `agent.message_delta`, `stream.joined` |

A stored event has this form:

```json
{
  "seq": 12,
  "session_id": "sesn_5f2c...",
  "type": "agent.tool_call",
  "created_at": "2026-11-15T14:02:11Z",
  "data": {"tool_call_id": "call_7", "tool": "execute_command", "input": {"command": "pytest -q"}}
}
```

A client reads the log in pages, or follows it as server-sent events. The stream sends the stored events first and then the live ones. A client that loses the connection connects again with the last sequence number that it saw and misses nothing.

### 7.5 The API

Every call except `GET /v1/health` carries a bearer token: the installation key or a project key (section 13). An error has the form `{"error": {"code": "...", "message": "..."}}`.

| Area | Calls |
|---|---|
| Agents | `POST /v1/agents/apply`, `GET /v1/agents`, `GET /v1/agents/{id}`, versions, archive |
| Environments | `POST /v1/environments/apply`, list, get, rebuild, archive |
| Secrets | `PUT /v1/secrets/{name}`, `GET /v1/secrets` (names only), `DELETE /v1/secrets/{name}` |
| Sessions | `POST /v1/sessions`, list, get, `messages`, `interrupt`, `approvals/{id}`, `events`, `events/stream`, `result`, `push`, `archive` |
| Deployments | `POST /v1/deployments/apply`, `GET /v1/deployments`, `GET /v1/deployments/{name}` (with the next fire times), `pause`, `unpause`, `run`, `archive`, `GET /v1/deployments/{name}/runs?failed=` |
| Platform | `GET /v1/status`, `GET /v1/usage`, `GET /v1/sandboxes`, `POST /v1/sandboxes/{id}/stop` |
| Projects and keys | `GET /v1/me`, `GET /v1/projects`, `POST /v1/projects`, archive, `GET /v1/keys`, `POST /v1/keys`, `DELETE /v1/keys/{id}`, and the caller's own secrets under `/v1/me/secrets` |

A deployment starts its sessions inside the server. A background task of the server looks for due deployments every 15 seconds (`BOBOS_DEPLOYMENT_POLL_SECONDS`). It claims each due deployment with `SELECT ... FOR UPDATE SKIP LOCKED` and moves its next fire time past now in the same transaction, so one occurrence fires once and nothing missed while the server was down is made up. The poller never waits for a firing: each claimed occurrence fires in a task of its own, at most 10 at a time. A firing writes its run first, then starts the session through the same code as `POST /v1/sessions` with the identity of the deployment's owner, then completes the run with the session id or the error. The write of the result is retried and survives a shutdown, so every firing ends with a run. The cron and time zone code is Agno's (`agno.scheduler.cron`). The AgentOS scheduler's tables and executor are not used: the executor records no session id for `/v1/sessions`, and it signs every call with one token for the whole server.

### 7.6 Environments

An environment is a YAML file.

```yaml
name: python-dev
description: Python 3 with pytest and ruff.

packages:
  apt: [python3, python3-pip, python3-venv]
  pip: [pytest, ruff]

env:
  PYTHONDONTWRITEBYTECODE: "1"

network:
  mode: restricted
  allow: [pypi.org, files.pythonhosted.org]
```

An environment without `packages` uses its base image unchanged. With `packages`, the server builds an image on the base image. The build installs the packages as root, removes the setuid and setgid bits of every file, and sets the user of the image to uid 1000. A build has a time limit of 30 minutes and limits for memory and CPU.

The server and the sandbox image of one release have the same version. The server refuses a sandbox image with another version, at start for the default image and before each turn for every image.

## 8. Turn execution

### 8.1 From a message to a result

```mermaid
sequenceDiagram
    actor U as User (CLI or console)
    participant S as Server
    participant DB as Postgres
    participant M as Sandbox manager
    participant R as Runner (turn container)
    participant B as Bob Shell

    U->>S: POST /v1/sessions/{id}/messages
    S->>DB: read agent version, environment, vault values
    S->>DB: append user.message, session.state running
    S-->>U: session object (running)
    S->>M: start the turn
    M->>M: infra container, firewall, git proxy, turn container
    R-->>S: ready
    S->>R: turn (definition, input, budget, repository, egress)
    R->>R: check the firewall from inside
    R->>R: write agent files, clone or open the workspace
    R->>B: start "bob acp", resume the conversation, prompt
    loop while Bob works
        B--)R: ACP session/update
        R--)S: text, plan, tool_call, tool_result
        S->>DB: redact, then append events
        S--)U: server-sent events
    end
    B-->>R: stop reason
    R->>R: commit the changes on the session branch
    R-->>S: result (stop reason, usage, workspace report)
    S->>DB: turn.completed, session.state idle
    M->>M: remove the containers, keep the volumes
```

*Figure 5. One turn, from the user's message to the stored result.*

A turn runs as a background task on the server, so the session continues when the client disconnects. One container runs exactly one turn. When the turn ends, the containers are removed and only the two volumes of the session stay.

### 8.2 The protocol between server and runner

The server and the runner exchange JSON lines on the standard input and output of `podman run -i` or `docker run -i`. No network connection exists between the server and a sandbox, and a sandbox cannot reach the server over the network at all (section 10).

| Direction | Message types |
|---|---|
| Server to runner | `turn` (once), `approval`, `interrupt`, `ping` (every 5 seconds) |
| Runner to server | `ready`, `text`, `plan`, `tool_call`, `tool_result`, `usage`, `session_data`, `approval_request`, `result` |

The first message from the server carries everything that the turn needs:

```json
{
  "type": "turn", "protocol": 1,
  "session_id": "sesn_5f2c...", "run_id": "0b1d...", "agent_id": "pr-reviewer",
  "input": "Review pull request 42",
  "definition": {"name": "pr-reviewer", "instructions": "...", "approval": "ask", "files": {"...": "..."}},
  "metadata": {"bobos": {
    "repository": {"url": "https://github.com/acme/shop-api", "ref": "main", "push": "branches"},
    "budget": {"max_turns": 38, "max_cost": 16.5}
  }},
  "session_data": {"bob_session_id": "...", "bob_session_cwd": "/workspace/repository"},
  "heartbeat_timeout": 120, "max_seconds": 7200,
  "egress": {"mode": "restricted"}
}
```

The server treats every message from the runner as untrusted input. It checks each one against the protocol and accepts only known fields, with limits on type and size. A result that breaks a rule fails the turn.

### 8.3 Approvals

```mermaid
sequenceDiagram
    actor U as User
    participant S as Server
    participant R as Runner
    participant B as Bob Shell

    B->>R: ACP session/request_permission (execute_command)
    R->>S: approval_request (id, tool, input)
    S->>S: pause the Agno run, append approval.requested
    S-->>U: session idle (awaiting_approval)
    Note over R,B: The container stays up. Bob waits.
    U->>S: POST /v1/sessions/{id}/approvals/{approval_id} {"decision": "allow"}
    S->>S: append user.approval, continue the Agno run
    S->>R: approval (id, allow: true)
    R-->>B: allow_once
    B->>B: run the tool
```

*Figure 6. An approval request, from Bob to the user and back.*

The approval id that a client sees is a hash of the run id and Bob's tool call id. A client cannot use it to address a request of another session.

### 8.4 Interrupts and results

For an interrupt, the server sends `interrupt` to the runner. The runner sends ACP `session/cancel` to Bob, waits a short time for Bob's final usage, commits the work so far on the session branch, and reports the status `cancelled`. An interrupted turn keeps its work.

When a turn ends in any way, the runtime commits Bob's changes on the session branch and reports the stop reason, the usage and the state of the workspace:

```json
{
  "stop_reason": "end_turn",
  "usage": {"cost": 0.4, "total_cost": 1.2, "num_turns": 3, "duration_ms": 8100, "num_tool_calls": 2},
  "workspace": {
    "branch": "bobos/1a2b3c4d", "base_commit": "<sha>", "head_commit": "<sha>",
    "changed_files": [{"path": "src/a.py", "status": "M"}],
    "patch": "<git diff from the base commit, at most 256 KB>", "patch_truncated": false
  }
}
```

The changed files and the patch are cumulative from the start of the session. The result of a session is Bob's last answer, the usage and this workspace report.

### 8.5 Failures

The design goal for failures is that a session never stays `running` forever and never loses its work.

| Failure | What occurs |
|---|---|
| A container or the firewall does not start | Everything of the turn is removed. The turn fails before Bob starts. |
| The runner cannot confirm the firewall | The runner reports an error and exits. Bob does not start. |
| The server stops during a turn | The runner's standard input closes, and the runner stops the turn, commits the work and exits. If the engine does not pass the end of input on, the runner stops after 120 seconds without a `ping`. |
| The server starts again | It removes leftover sandbox containers. A session that was `running` becomes `idle` with reason `error`. The next message starts a new container on the same volumes, and Bob resumes the conversation. |
| A turn runs too long | The runner stops it after 2 hours, with a warning in the result. |
| Bob no longer has the conversation | The next turn starts a new Bob conversation in the same workspace, and the result carries a warning. |

## 9. The sandbox

### 9.1 The containers of a turn

A turn uses up to four containers. They share one network namespace, which the infra container owns.

| Container | User | Lifetime | Role | Holds |
|---|---|---|---|---|
| `<prefix>-<session>-<n>-infra` | 65534 (nobody) | The turn | Owns the network and process namespaces. | No volumes, no secrets |
| `<prefix>-<session>-<n>-egress` | 0, with only `NET_ADMIN` | Under one second | Installs the firewall, reads it back, exits. | No volumes, no secrets |
| `<prefix>-<session>-<n>-git` | 64000 | The turn, for a session with a repository | The git proxy. | `GIT_TOKEN` |
| `<prefix>-<session>-<n>` | 1000 | The turn | The runner and Bob Shell. | The two volumes, `BOB_API_KEY`, the named secrets |

The infra, egress and git containers always start from the server's own sandbox image. Only the turn container uses the image of the environment. A user who controls an environment image therefore cannot change the firewall code or the git proxy.

### 9.2 Start order

```mermaid
flowchart LR
    A["1. Volumes exist"] --> B["2. infra container<br/>(owns the namespace)"]
    B --> C["3. egress helper<br/>installs the rules"]
    C --> D["4. git proxy<br/>(if a repository)"]
    D --> E["5. turn container<br/>joins the namespace"]
    E --> F["6. runner checks the rules<br/>from inside"]
    F --> G["7. Bob starts"]
```

*Figure 7. The order in which the manager starts the parts of a turn.*

The manager starts the parts in a fixed order, so that no process that can read the volumes or the secrets exists before the firewall does. The infra container comes first and holds nothing. The egress helper installs the rules in that container's namespace. Only then does the turn container join the namespace. If any step fails, the manager removes everything of the turn, and the turn fails.

### 9.3 The turn container

The manager builds the engine command for the turn container with these arguments:

```python
# sandbox/bobos_sandbox/manager.py
args = ["run", "-i", "--rm", "--name", self.name, "--user", self.user, "--workdir", "/", "--stop-timeout", "5"]
args += ["--log-driver", "none", "--read-only", "--tmpfs", f"/tmp:rw,mode=1777,size={self.tmp_size}"]
args += ["--cap-drop", "ALL", "--security-opt", "no-new-privileges"]
args += ["-v", f"{self.work_volume}:{WORKSPACE}", "-v", f"{self.home_volume}:{self.home}"]
args += ["--network", self.network or "none"]
```

The container runs as uid 1000, and the manager refuses root. It has no capabilities, so Bob cannot change the firewall or send raw packets. Its root file system is read-only: only the two volumes and a `/tmp` of limited size are writable. The flag `no-new-privileges` is set and the image has no setuid or setgid files, so no path to root exists inside the container. The container has no mounts from the host. It gets 2 CPUs, 2 GB of memory with no extra swap, and 512 processes. The engine's log is off, so the engine keeps no copy of output that is not yet redacted.

The command of the container is `/usr/local/bin/python -I -m bobos_sandbox.runner`, started from the root folder. With the option `-I` and that working folder, Python imports no file from the volumes. A Python file that Bob planted on a volume in an earlier turn cannot run before the firewall check.

Secret values reach the container in an environment file with mode 0600, in a private temporary folder. The manager removes the file as soon as the container has started. The values are never on a command line.

### 9.4 Volumes and what carries over

Each session has two named volumes, and they are the only state that a turn leaves on the host. The work volume is mounted at `/workspace` and holds the repository clone or the work folder. The home volume is mounted as the home folder and holds Bob's conversation store, the agent's files, and the runner's copy of the session record. The database holds the event log, the session record and the id of Bob's conversation. Archiving a session removes both volumes, and the event log stays readable.

Bob can write to both volumes, so a turn could try to change how the next turn behaves. At the start of each turn, the runtime resets what could do that.

| Item | At turn start |
|---|---|
| `~/.bob` | Cleared, except Bob's conversation store. Rules, skills, modes, settings and MCP files are then only the agent's. |
| `~/.gitconfig` | Written again. |
| `.git/config` of the workspace | Rewritten with only plain keys, also at turn end. |
| The runner's own git commands | They run no hooks, pagers, editors or filters, and read no global configuration. |
| Session limits | Counted by the server. |

The repository files and the other files of the home folder carry over, because they are the session's work.

### 9.5 Protection of the runner and Bob

The runner, Bob and the commands that Bob runs all have uid 1000. Without protection, a command could read the runner's memory or Bob's environment through `/proc`, or trace either process. The runner therefore makes itself not dumpable with `prctl(PR_SET_DUMPABLE, 0)`. Bob Shell starts with a small preload library that does the same in the `node` process and then removes itself from the environment. Another process of the same user then cannot trace these processes or open their `/proc` entries.

## 10. Network control

### 10.1 A firewall inside the namespace

The first design gave each turn its own engine network and relied on the engine's isolation options. A stress test showed that this was not reliable on Podman: when any isolated network on the machine was torn down, the network layer of the engine (netavark 1.12) removed a global rule, and isolation was off for every network until the next set-up. Section 17.2 gives the numbers.

The current design does not depend on the engine's network options. All sandboxes join one plain bridge network that is never torn down. Each turn gets its own nftables rules in its own network namespace. The turn container has no capabilities, so it cannot change those rules.

### 10.2 The rules

The egress helper installs one nftables table. The following is the real output for a turn in `restricted` mode with a repository. The long list of blocked ranges is shortened to `<blocked>`.

```
table inet bobos {
  chain git {
    meta nfproto ipv6 drop
    ip daddr { <blocked> } drop
    ip daddr { 140.82.112.3/32 } tcp dport { 443 } accept
    meta l4proto tcp reject with tcp reset
    drop
  }
  chain output {
    type filter hook output priority filter; policy drop;
    oifname "lo" accept
    meta skuid 64000 jump git
    ip daddr { 10.89.0.1 } udp dport 53 accept
    ip daddr { 10.89.0.1 } tcp dport 53 accept
    meta nfproto ipv6 drop
    ip daddr { <blocked> } meta l4proto tcp reject with tcp reset
    ip daddr { <blocked> } drop
    ip daddr { 151.101.0.223/32 } tcp dport { 80, 443 } accept
    ip daddr { 104.18.0.10/32 } tcp dport { 443 } accept
    meta l4proto tcp reject with tcp reset
  }
  chain input {
    type filter hook input priority filter; policy drop;
    iifname "lo" accept
    ct state established,related accept
  }
}
```

Both chains have the policy `drop`, so a packet that no rule accepts is dropped. Packets from the git proxy's user (uid 64000) go to their own chain, which accepts only the git host. That jump comes before the DNS rule, so the proxy cannot make DNS queries. The blocked ranges are every private, shared, link-local, loopback, multicast and reserved IPv4 range, together with the addresses in the server setting `BOBOS_EGRESS_BLOCK`. Other sandboxes, the server, the database, the engine gateway and the host are in these ranges. IPv6 is dropped except on loopback. The last accept rules are the allow list of the environment, as IP addresses.

### 10.3 The two modes

| Traffic | `open` (default) | `restricted` |
|---|---|---|
| Loopback | Allowed | Allowed |
| DNS (port 53) to the sandbox's name servers | Allowed | Allowed |
| Private and reserved ranges, and `BOBOS_EGRESS_BLOCK` | Dropped | Dropped |
| IPv6 | Dropped | Dropped |
| Other public addresses | Allowed | Only TCP to the addresses of the `allow` hosts, on ports 80 and 443 or one named port, and Bob's service hosts on port 443 |
| Incoming connections | Dropped | Dropped |

In `restricted` mode the server adds Bob's own service hosts to every allow list, because Bob cannot work without them. It does not add the repository host, which only the git proxy reaches.

### 10.4 Verification before Bob starts

Before the runner starts Bob, it confirms from inside the container that the rules are active. It sends one UDP datagram to each of several private addresses and to the default gateway, and in `restricted` mode also to a public address that is not allowed. When the container's own rules drop a packet, the send call fails at once with the error `EPERM`, and nothing else causes that error. If any address is not dropped, the turn fails with the message "The sandbox network isolation could not be verified", and Bob does not start.

### 10.5 The limits of `restricted` mode

The allow list works by IP address. The helper resolves each host name once, when the turn starts. Three limits follow. Every other site on an allowed address is reachable on the same ports; Bob's model service is on shared Cloudflare addresses, so other sites on those addresses are reachable on port 443 in every restricted sandbox. A host whose addresses change during a turn can become unreachable. And DNS answers any name in both modes, so data can leave through DNS queries. A proxy that filters by host name would remove the first two limits. Bob OS does not have one.

## 11. Repository access

### 11.1 The workspace

A user attaches a repository when a session starts, with an HTTPS URL, an optional ref and a push rule. On the first turn, the runtime clones the repository into `/workspace/repository`, checks out the ref, and creates the session branch `bobos/<first 8 characters of the session id>`. Bob works on that branch. After every turn, the runtime commits Bob's changes with the author `Bob OS <bobos@localhost>`. Without a repository, Bob works in `/workspace`, which the runtime makes a git repository so that it can report the changes.

The changes can leave the sandbox in three ways. The user can download them as a patch from the result at any time, which needs no credential. Bob can run `git push`, or `bobos-pr create` to open a pull request. And the user can ask Bob OS to push the session branch, which starts a control turn in which Bob is not called.

### 11.2 The git proxy

A push needs a git credential, and a credential in the sandbox is readable by every command that Bob runs. Bob OS therefore keeps the git token out of the turn container. A small HTTP proxy holds it.

```mermaid
flowchart LR
    subgraph ns["The turn's network namespace"]
        subgraph tc["Turn container (uid 1000)"]
            BOB["Bob: git push"]
            PR["bobos-pr create"]
        end
        subgraph gc["Git proxy container (uid 64000)"]
            PX["Proxy on 127.0.0.1:7801<br/>holds GIT_TOKEN<br/>applies the push rule"]
        end
    end
    BOB -->|"HTTP on loopback<br/>(URL rewrite in ~/.gitconfig)"| PX
    PR -->|"HTTP /api/pulls"| PX
    PX -->|"HTTPS + token<br/>pinned addresses, no redirects"| GH["Git host<br/>(and api.github.com)"]
    BOB -. "blocked by the firewall" .-> GH
```

*Figure 8. The git proxy between Bob and the git host.*

The runtime writes a git `insteadOf` rule in `~/.gitconfig` that sends the URL of the repository to the proxy at `http://127.0.0.1:7801`. The remote of the repository stays the real URL, so Bob's plain `git push` works without a change to Bob.

The proxy shares the network namespace of the turn but not its process namespace. The turn container cannot see, trace or signal the proxy's process. The proxy has no volumes, a read-only root file system, no capabilities and no engine log. It receives the token in an environment file and removes it from its own environment at start.

The proxy adds the token only to requests for the session repository. It sends them over HTTPS with certificate checks, to the addresses that the firewall allowed when the turn started, and it follows no redirect. It serves only the git smart HTTP routes of the session repository and, for GitHub and GitHub Enterprise, the creation, listing and reading of pull requests. Every other request gets the status 403.

The firewall enforces the same separation. Only uid 64000 can reach the addresses of the git host. In `restricted` mode, Bob's own commands cannot connect to the git host unless the allow list of the environment names it.

### 11.3 The push rule

Each session has one push rule. The proxy reads the list of ref updates in a push before it forwards anything to the git host.

| Rule | Bob can push |
|---|---|
| `branches` (default) | Branches only. No tags, no deletes, and never the branch that the session started from. |
| `session` | Only the session branch. No delete. |
| `all` | Whatever the token permits. |
| `off` | Nothing, and no pull requests. The session is read-only. |

One function decides each ref update:

```python
# sandbox/bobos_sandbox/gitproxy.py (shortened)
def refusal(self, ref: str, deleting: bool) -> Optional[str]:
    if self.push == "all":
        return None
    if self.push == "off":
        return "Bob OS: this session is read-only. It cannot push."
    if not ref.startswith("refs/heads/"):
        return f"Bob OS: this session can push branches only, not {ref}."
    branch = ref[len("refs/heads/"):]
    if deleting:
        return f"Bob OS: this session cannot delete a branch ({branch})."
    if self.push == "session":
        return None if branch == self.session_branch else f"Bob OS: ... only its own branch ..."
    if branch == self.start_branch():
        return f"Bob OS: this session cannot push to {branch}, the branch it started from."
    return None
```

The proxy must read the ref list exactly as git reads it on the server side, or a crafted push could show the proxy one ref and the git host another. The proxy therefore follows git's own parsing rules and refuses a push that it cannot read with certainty: a ref name with control characters, a signed push, or a list that is too large. A refused push gets a normal git report, so Bob sees a line that starts with `remote: Bob OS:` and learns the reason.

Each forwarded push, each refused push and each new pull request becomes an event of the session.

## 12. Secrets

### 12.1 The vault

The server encrypts each secret value with Fernet (AES-128 in CBC mode with an HMAC-SHA256 signature) before it stores the value in Postgres. The key is a setting of the server, and no client holds it. An operator can encrypt every value again with a new key. A value can be set and deleted, and no API call, CLI command or console page returns one.

### 12.2 Distribution to a turn

```mermaid
flowchart LR
    V[("Vault")] --> A["BOB_API_KEY"]
    V --> B["Secrets that the agent names"]
    V --> C["Secrets that the environment names"]
    V --> D["GIT_TOKEN, GIT_USERNAME<br/>(only for a session with a repository)"]
    A --> T["Turn container<br/>environment variables"]
    B --> T
    C --> T
    D --> G["Git proxy container only"]
```

*Figure 9. Which secrets reach which container.*

The server reads the vault at the start of each turn, so a new value applies at the next turn. A turn container gets the Bob API key, the secrets that its agent names and the secrets that its environment names, and no others. Each name is the member secret of the member who started the session if there is one, else the secret of the project. The git token goes to the git proxy only. It enters the turn container only when the agent or the environment names it itself.

The Bob API key and the named secrets must be in the turn container, because Bob calls the model and the MCP servers itself. Every command that Bob runs can read them. The network rules of the environment are therefore the main control on where a secret can go, and that is the purpose of `restricted` mode.

### 12.3 Redaction

Before the server stores or streams anything from a turn, it replaces every secret value of the session's project, and every member secret of the session's starter, with `[secret:NAME]`. Redaction covers message text, including a value that is split across two chunks, and also tool names, inputs and outputs, plan entries, approval requests, the patch, error messages and git events. If redaction fails, the turn fails: the server does not store text that it did not redact.

Redaction matches the exact value only. A changed form of the value, for example in base64, is not replaced. Redaction protects the log and does not stop Bob from using or sending a value. A value must have at least 8 characters, so that redaction does not replace ordinary words.

## 13. Projects and members

### 13.1 The model

The sections before this one describe one workspace with one token. That is enough for one person, and it stays the starting point: a new installation needs no extra step. A team needs more. Several people work on the same installation, each with their own Bob API key, and one team must not see the work of another. Bob OS adds two concepts for this, the project and the member.

A project is a separate workspace inside one installation. Every agent, environment, secret, session and event belongs to exactly one project. A project named `default` always exists, and everything that an installation held before it had projects belongs to it.

A member is an API key of a project, with a name and one of two roles, `admin` or `member`. There are no user accounts and there is no sign-in. A person who works in two projects holds two keys.

The token of the server's settings, which was the only token before, is now the installation key. It creates and archives projects, and it acts as an admin of any project.

```mermaid
flowchart TB
    subgraph inst["One installation: one server, one database"]
        IK["Installation key<br/>creates projects, admin of each"]
        subgraph p1["Project: default"]
            A1["Agents"]
            E1["Environments"]
            S1["Sessions and events"]
            V1["Project secrets"]
        end
        subgraph p2["Project: payments"]
            A2["Agents"]
            E2["Environments"]
            S2["Sessions and events"]
            V2["Project secrets"]
            K1["Member dana (member)<br/>her own secrets"]
            K2["Member eve (admin)<br/>her own secrets"]
        end
    end
    IK --> p1
    IK --> p2
    K1 --> S2
    K2 --> S2
```

*Figure 10. Projects and members inside one installation.*

### 13.2 Who a call is from

Every call carries one bearer token, and the server derives the whole identity of the call from it: the project, the role and the member. The project is never taken from the path of a request. The routes of section 7.5 therefore did not change, and a call cannot name a project that its key does not belong to.

```mermaid
flowchart TB
    T["Bearer token"] --> Q1{"Equal to the<br/>installation key?"}
    Q1 -->|yes| H["Project from the header<br/>X-Bobos-Project, else default"]
    H --> Q2{"Project exists and<br/>is not archived?"}
    Q2 -->|yes| I1["Identity: that project, admin,<br/>member installation"]
    Q2 -->|no| E404["404 project_not_found"]
    Q1 -->|no| L["Find a key by the<br/>SHA-256 hash of the token"]
    L --> Q3{"Found, not revoked,<br/>project not archived?"}
    Q3 -->|yes| I2["Identity: the project, the role<br/>and the name of the key"]
    Q3 -->|no| E401["401 unauthorized"]
```

*Figure 11. How the server identifies a call.*

The server compares the installation key in constant time. It stores a project key only as the SHA-256 hash of its token, so a copy of the database does not contain a usable key. The token itself is shown once, when the key is made. The server reads the key from the database on every call, so a revoked key stops working at once. An event stream that is already open checks its key again every 15 seconds and ends when the key is revoked or the project is archived.

The read-only AgentOS routes show data of every project, because AgentOS does not know projects. The server serves them only to the installation key.

### 13.3 Roles

A role is the only source of permissions. The table states the rules in full.

| Action | `member` | `admin` |
|---|---|---|
| Read agents, environments, project secret names, usage and status | yes | yes |
| See every session of the project, with its events and result | yes | yes |
| Apply and archive agents | yes | yes |
| Apply, rebuild and archive environments | no | yes |
| Set and delete project secrets | no | yes |
| Set, list and delete their own member secrets | yes | yes |
| Start a session | yes | yes |
| Send a message to a session, or push its branch | only the member who started it | only the member who started it |
| Interrupt a session, answer its approvals, archive it | only sessions they started | every session |
| List, create and revoke the keys of the project | no | yes |
| Apply a deployment, and become its owner | yes | yes |
| Pause, unpause, run now and archive a deployment | only deployments they own | every deployment |

Two of these rules follow from the design of the earlier sections. Only an admin changes environments, because an environment sets the network rules, and the network rules are the main control on where a secret can go (section 12.2). Only the starter sends a message to a session, an admin included, because a turn runs with the starter's Bob API key and a message from another person would spend that member's credits.

### 13.4 The secrets of a member

The vault holds two kinds of secret. A project secret belongs to the project, and every session of the project can use it. A member secret belongs to one member, and only sessions that this member started use it. The most important member secret is `BOB_API_KEY`: each person works with their own Bob key, so the cost and the Bob identity of a session belong to the person who started it.

At the start of each turn, the server resolves each secret name that the turn needs. It takes the member secret of the session's starter, and if there is none, the project secret.

```python
# server/src/bobos_server/vault.py
def values(self, project: str, member: str | None, names: Iterable[str] | None = None) -> dict[str, str]:
    """The values a turn of `member`'s session gets: the member's own secret of a name, else the
    project secret. Server-internal."""
    found = self._open(project, member, names)
    result = {name: value for owner, name, value in found if owner == PROJECT_SECRET}
    result.update({name: value for owner, name, value in found if owner != PROJECT_SECRET})
    return result
```

The starter is fixed when the session is created, so later turns, push turns and the recovery after a restart all use the same member's secrets. The same rule applies to the git token: a member who stores their own `GIT_TOKEN` pushes with it, through the git proxy of section 11. Redaction for a session uses every project secret of its project and every member secret of its starter.

### 13.5 Separation in the server and in the sandbox

The server limits every query to the project of the call. A session, an agent or an environment of another project answers `404`, with the same status and error code as a thing that does not exist, so a call cannot learn what another project holds.

Storage follows the same rule. The database migration adds two tables, `projects` and `api_keys`, and a project column on the secrets, the environments and the sessions. It puts every existing row into the project `default` and loses nothing. Agents need one more step, because they are Agno components and a component id is unique in the whole installation. The component id of an agent is its name in `default` and `<project>.<name>` in every other project. An agent name cannot contain a dot, so two ids never collide, and the API never shows them.

The sandbox needed almost no change, because it was already separate for each session (section 9). Sandboxes of different projects cannot reach each other for the same reason that any two sandboxes cannot. The containers and the volumes of a session carry a label with its project, and the environment images of a project have the project in their name.

### 13.6 What a project does not separate

Members of one project trust each other. The agents of a project are shared, and an agent runs with the secrets of the member who starts the session. A member who can change an agent can therefore write one that sends another member's Bob key to a host of their choice, if the environment's network rules allow that host. People who do not trust each other belong in different projects.

Projects share one host, one container engine and one limit on the number of sandboxes. A project does not get its own share of the machine, and the limit for the installation is reached by all projects together.

A session belongs to its starter for good. When an admin revokes a member's key, that member's sessions stay readable, but nobody can send them a message any more, and a new key with the same name is a new member.

## 14. Security analysis

### 14.1 Trust zones

```mermaid
flowchart TB
    subgraph z1["Trusted: the operator's control"]
        OP["Operator: .env, vault key, bobos-admin"]
        SRV["Server"]
        DB[("Postgres")]
    end
    subgraph z2["Trusted inside their project: holders of a key"]
        CL["CLI and console users"]
    end
    subgraph z3["Helper containers: trusted code, narrow rights"]
        EG["egress helper"]
        GP["git proxy"]
    end
    subgraph z4["Not trusted: the turn container"]
        RN["Runner"]
        BB["Bob Shell"]
        CMD["Commands that Bob runs"]
    end
    CL -->|"bearer token"| SRV
    SRV -->|"engine socket"| z3
    SRV -->|"stdin and stdout, every message checked"| RN
    BB --> CMD
    CMD -->|"firewall"| NET["Public internet"]
    CMD -->|"loopback only"| GP
```

*Figure 12. The trust zones of an installation.*

The turn container is the only zone that runs code the operator did not choose. The helper containers run Bob OS code from the server's own image, each with the narrowest rights that its task needs. The server and the database are under the operator's control.

### 14.2 Controls

| Layer | Control | Prevents |
|---|---|---|
| Container | uid 1000, no capabilities, `no-new-privileges`, read-only root, no setuid files, no host mounts | Access to the host's files, and a path to root. |
| Resources | CPU, memory, process and `/tmp` limits, and a maximum number of sandboxes | One session that uses up the host. |
| Network | A firewall in each turn's namespace, installed before the turn container exists and verified before Bob starts | Access to other sandboxes, the server, the database and the host. |
| Start-up | Python started with `-I` from the root folder; Bob's configuration, the git configuration and the limits reset each turn | Code or configuration that an earlier turn planted. |
| Processes | The runner and Bob are not dumpable; the hook server takes no decisions | A command that approves its own later requests or reads Bob's memory. |
| Git | The token only in the proxy; the push rule; pinned addresses; no redirects | Theft of the git token, and a push to a protected branch. |
| Protocol | The server checks every message of the runner and counts the limits itself | A compromised runner that reports false usage or oversized data. |
| Log | Redaction before storage; no engine log | A secret value in the event log. |
| Projects | Every query limited to the project of the key; a thing of another project answers `404`; project keys stored as SHA-256 hashes; roles checked on every write; the AgentOS read routes served only to the installation key | A key of one project that reads, changes or starts something of another project, and a member who changes environments, project secrets or keys. |
| API | A bearer token compared in constant time; no cross-origin access; a body limit of 4 MB; the write routes of AgentOS closed | Calls without the token, and calls that go around `/v1`. |
| Console | The token only in the URL fragment and the browser tab; a strict content security policy; two sanitizers for Bob's Markdown | A token in server logs, and script injection through Bob's output. |

### 14.3 Residual risks

The following are not protected. A user must understand them before an agent gets real credentials.

| Risk | Detail |
|---|---|
| Secrets inside the sandbox | Bob and every command that it runs can read the Bob API key and the named secrets. |
| Secrets on the engine | While a turn runs, a person who can inspect containers on the host sees the secret values of the turn container. |
| An approved command | A command that a person approved, or that `approval: auto` let run, has Bob's rights. Only the sandbox contains it. |
| The internet in `open` mode | The sandbox can reach every public address, so a secret can leave. |
| DNS | DNS resolves any name in both modes, so data can leave through DNS queries. |
| Shared addresses in `restricted` mode | Every site on an allowed IP address is reachable. |
| The repository | Bob can push what the push rule allows. With the rule `all`, Bob can do whatever the token permits in that repository. |
| The installation key | Everyone with the installation key can act as an admin in every project. |
| Members of one project | Every member sees every session of the project. A member cannot set project secrets, but an agent that names one gets its value in the sandbox, and every member can apply agents. |
| One host for all projects | The sandboxes of every project share one host, one engine and one sandbox limit. |
| The engine socket | The server holds the socket of the container engine. With a rootful engine, a process that takes over the server has root on the host. With rootless Podman, it has the rights of the user who runs Podman. |

The operator's guide (`docs/security.md`) gives a hardening checklist for these risks. Its main points are rootless Podman, a reverse proxy with TLS, a fine-grained git token, `restricted` mode for agents with valuable secrets, and limits on every agent.

## 15. Clients

The CLI and the console use only the `/v1` API. Neither has private access, and a task that is possible in one is possible in the other.

### 15.1 The `bobos` CLI

The CLI is a TypeScript program for Node 22 or later, built into one file. It keeps a list of servers in `~/.bobos/config.json` with mode 0600, each with a name, a URL, a token and, optionally, the project to work in. It never holds a vault key. The shortest path from nothing to a result is six commands:

```bash
bobos local up                             # start Bob OS on this machine
bobos secrets set BOB_API_KEY              # store the Bob API key in the vault
bobos apply ./pr-reviewer                  # create the agent from its folder
bobos sessions start pr-reviewer \
    --repo https://github.com/acme/shop-api \
    --message "Review pull request 42"
bobos sessions connect <session>           # follow, talk, approve
bobos sessions result <session> --patch    # the answer and the changes
```

Every command that a person can run, a script can run. Output is a table in a terminal and JSON when it goes to a pipe. Exit code 1 is a user error and exit code 2 is a server fault.

`bobos apply` reads the agent folder on the client. It sends the manifest, the instructions and only the files that the manifest names, and it refuses binary files and files outside the agent folder, including through a symbolic link. It shows a plan of the changes before it applies them.

`bobos sessions connect` attaches the terminal to a session. It replays the stored log, shows live events, asks the user for each approval, and sends the user's messages. The user can detach at any time, and the session continues.

`bobos local` runs the deployment bundle on the user's own machine, with `podman compose` or `docker compose`. It generates the API token, the vault key and the database password once and keeps them in a `.env` file with mode 0600.

### 15.2 The console

The console is a React application with no backend of its own. The build puts static files into the server image, and the server serves them at `/console/`.

The command `bobos console` opens `<server>/console/#token=<token>`. The token is in the URL fragment, which a browser never sends to a server. The console moves the token into the storage of the browser tab and removes it from the address bar.

The console reads the same event stream as the CLI. Bob's messages are Markdown that a model wrote, so the console treats them as untrusted input. The Markdown renderer escapes all raw HTML and keeps only safe link types, and a second sanitizer then keeps only an allow list of tags and attributes.

## 16. Deployment and release

### 16.1 Packaging

Deployment and use are separate. An operator deploys Bob OS without the `bobos` CLI: the release is two container images, compose files and one settings file, started with the container tools of the host. The operator's own tool, `bobos-admin`, is inside the server image. It works on the database directly, so it also works when the server does not start. It prepares the schema, creates the API token and the vault key, checks an installation, and makes backups.

```mermaid
flowchart TB
    subgraph compose["Compose project (the stack)"]
        PG[("postgres<br/>postgres:17, not published")]
        MIG["migrate<br/>bobos-admin migrate, runs once"]
        SRV["server<br/>127.0.0.1:7700"]
    end
    SOCK["Engine socket of the host"]
    SBX["Sandbox containers, volumes and<br/>environment images of the stack"]

    PG --> MIG --> SRV
    SRV -->|"mounted at /var/run/docker.sock"| SOCK
    SOCK --> SBX
```

*Figure 13. The services of the deployment bundle.*

The server image contains the server, the console, `bobos-admin` and the engine client. The sandbox image contains Bob Shell, the runtime, the runner, the firewall helper and the git proxy. Both are built for `linux/amd64` and `linux/arm64`, and both are private.

Four settings are required: the API token, the vault key, the database password and the path of the engine socket. A missing or wrong setting stops the server at start with one message that lists every problem. The server and Postgres containers run with `no-new-privileges`, with dropped capabilities, and with memory and process limits. The server listens on the loopback address by default. TLS is not in the bundle, and an operator puts a reverse proxy in front of the server.

### 16.2 The release pipeline

```mermaid
flowchart LR
    T["Tag v0.5.0"] --> C["Check: tag equals VERSION"]
    C --> I["Build both images<br/>amd64 + arm64, scan, provenance"]
    I --> E["Start the bundle with the new images<br/>and fake Bob"]
    E --> A["API smoke test"]
    A --> P["Acceptance test (the CLI path)"]
    P --> S["Safety suite"]
    S --> R["Publish: deployment bundle,<br/>CLI package, checksums"]
```

*Figure 14. The steps from a version tag to a published release.*

A version tag starts the release. The pipeline builds both images for both platforms, scans them for known vulnerabilities, and fails if an image package is public. It then starts the deployment bundle with the new images and runs three test stages against it. Only when all three pass does it publish the deployment bundle, the CLI package and their checksums.

These tests run without credentials and without cost, because the runtime contains a stand-in for Bob Shell named fake Bob. Keywords in the input make it ask for approval, run for a long time, fail, or use several model requests. Every other part of the turn is real: the containers, the firewall, the git proxy, the protocol and the server.

## 17. Evaluation

### 17.1 The safety suite

The safety suite (`e2e/security/`) tests the controls of section 14.2 against a real stack with real containers. The release pipeline runs it on the images of every release. On the images of release 0.4.0 it reported 285 passed checks and no failures.

| Group | What it checks |
|---|---|
| Container | The settings of the turn and helper containers, as the engine reports them, and the view from inside: empty capability sets, no setuid files, no sockets. |
| Network | What a sandbox can reach in each mode: the server, the database, the gateway, the host, another sandbox, the block list, IPv6. |
| Secrets | Secrets that are not named are absent. A test value is redacted in the events, the session, the result, the stream, the server log and a database dump. |
| Separation | Two sessions cannot see each other's volumes, files or approvals. |
| Turns | Rules, git configuration and hooks that the first turn planted are reset in the second. A changed usage record on the volume cannot pass a limit. |
| API | Calls without a token, closed AgentOS routes, large bodies, input checks, the sandbox limit. |
| Git | The token is absent from the turn's environment, `/proc`, the volumes and the engine configuration. Push refusals, and the firewall rule for the proxy's user. |
| Projects | A key of one project cannot read, change or start anything of another project, on every kind of route. The role rules. A session gets its starter's secret before the project secret, and no other member's secret. Revoked keys, keys of an archived project, and the stored hash of a token. |

The projects group has 108 checks. It was added in release 0.5.0, with the code of section 13. Before that release, on a stack built from that code, with Podman, the whole suite passed 396 checks with no failure. One run skipped the 10 checks that inspect the firewall helper container, because that container had already ended; a second run of that group passed all of its 48 checks.

The same code was also tested for the upgrade of an existing installation. A stack on the released 0.4.1 server, with an agent, an environment, two secrets and a session, was moved to the new server. The migration ran, the old agent, environment and secrets were in the project `default`, and the old session took a second turn.

### 17.2 Network isolation under load

A stress test compared the two network designs of section 10.1. Each round started two sandboxes and probed from one to the other, to a server on a normal network, to a port that the host publishes, and to the internet. In the loaded runs, unrelated networks were created and removed on the same machine during the test, as other container stacks do.

| Design | Quiet machine | Loaded machine |
|---|---|---|
| One isolated engine network for each turn | 0 of 40 rounds leaked | 39 of 40 rounds leaked |
| A firewall in each turn's namespace (current) | 0 of 80 rounds leaked | 0 of 40 rounds leaked |

The test ran on Podman 5.2 with netavark 1.12.

### 17.3 Overhead of a turn

Five cold turns of one session were timed with fake Bob, so that the time is the cost of the sandbox alone. A cold turn starts the infra container, the firewall helper and the turn container, and removes them afterward.

| Step | Time |
|---|---|
| Start, until the runner reports ready | 1.36 to 1.92 s |
| Inside the runner: firewall check, turn, commit and report | 0.02 to 0.03 s |
| Finish: exit and removal of the containers | 0.60 to 0.73 s |
| Total overhead of a cold turn | 2.04 to 2.67 s, median 2.29 s |

An earlier backend that used Agno's own sandbox code, with a checkpoint archive in place of volumes, took 4.5 to 5 seconds for the same work. The measurements are from one Apple silicon machine with a Podman virtual machine and do not include a git proxy.

### 17.4 A test with real Bob and a real git host

The git proxy was tested with real Bob against a private GitHub repository. Bob pushed a new branch with a plain `git push` and opened a pull request with `bobos-pr create`. A push to the default branch was refused by the push rule, and the git token was not present in the environment of the sandbox. GitHub Enterprise was tested only against a stand-in API.

### 17.5 What was not evaluated

Docker is covered by the pipeline, which runs the bundle and the safety suite on Docker, but daily use on Docker is not tested. Long sessions, large workspaces and several server replicas were not tested. The deployment workflow for a remote host has not run. The console was tested in Chromium only.

## 18. Limitations and future work

### 18.1 One host

The volumes of a session are local to one machine, and nothing stops two servers from running the same session. Bob OS therefore runs on one host. A deployment on several hosts needs shared storage for the session data and a lease on each session.

### 18.2 The engine socket

The server starts containers through the socket of the container engine, and access to that socket is access to the engine. The planned next step moves the sandboxes behind a separate runner service that polls the server for turns and owns the socket. The server then needs no socket, and sandboxes can run on other hosts.

### 18.3 Keys, not user accounts

A member of a project is an API key, and there is no sign-in. A person who works in two projects holds two keys, and a revoked key cannot be given back to the same member identity. The specification lists what stays open: sign-in with user accounts or an identity provider, limits for each project, agents and environments that all projects share, approval by a role other than the starter, sandboxes of a project on another host, and an audit log.

### 18.4 Filtering by address

The allow list of `restricted` mode works by IP address, and DNS stays open in both modes. A proxy that filters by host name would close most of that gap.

### 18.5 No reattach and no history

After a server restart, a turn that was running is lost, and the session continues with the next message. The home volume holds only the current state of Bob's conversation. If the volume is lost, the conversation is lost, and only the event log remains.

### 18.6 Dependencies

Bob OS uses Agno's interface for external agents, human approval and cancel, and Bob Shell's ACP extensions for the mode and for usage. A new version of either can change them. Agno is pinned to 3.2.0 and Bob Shell to 2.1.0.

### 18.7 A second sandbox backend

The setting `BOBOS_SANDBOX_BACKEND=agno` selects the earlier backend, which runs turns on Agno's own sandbox code. It needs three patches to Agno, sets no firewall, and has no git proxy. It is kept as an option, is not the default, and is not published as an image.

## 19. Conclusion

Bob OS runs IBM Bob as a managed agent on infrastructure that the customer hosts. It adds no agent loop: it starts Bob Shell through ACP and builds the platform around it, on AgentOS for the server and on Bob's own file formats for the agent definition.

Running the whole agent inside the sandbox keeps the system small and gives a managed agent every capability of Bob. Its cost is that the model credential and the agent's commands share one container. The design accepts that cost and places its controls at the boundary of the container: a hardened container for each turn, a firewall that exists before any code of the turn runs and is verified before Bob starts, a proxy that keeps the git token outside, and a server that trusts nothing the sandbox reports. The tests of release 0.4.0 support these controls on Podman. The main open items are the server's access to the container engine, the limit of one host and one user, and network filtering by host name.

---

## Appendix A: limits and defaults

| Limit | Value | Set by |
|---|---|---|
| Turn container | 2 CPUs, 2 GB memory, 512 processes | Fixed |
| `/tmp` in the turn container | 1 GB | `BOBOS_SANDBOX_TMP_SIZE` |
| Sandboxes at the same time | 8. More gives HTTP 429. | `BOBOS_MAX_SANDBOXES` |
| Maximum time of one turn | 2 hours | Fixed |
| Heartbeat | The server sends a `ping` every 5 seconds. The runner stops after 120 seconds without one. | Fixed |
| Session limits | Model requests and cost | `limits` in the manifest |
| Compiled agent definition | 700 KB | Fixed |
| Patch in a result | 256 KB, cut at a line boundary | Fixed |
| Tool output in a stored event | 16 KB | Fixed |
| One protocol line | 16 MB | Fixed |
| HTTP request body | 4 MB | Fixed |
| Secret value | 8 characters to 64 KB | Fixed |
| Environment image build | 30 minutes, 2 GB memory, 2 CPUs | Fixed |
| Hook command | 60 seconds by default, at most 600 | `timeout` in the manifest |
| One shell command of Bob | 30 seconds by default, at most 270 | Bob Shell |
| Server listen address | `127.0.0.1:7700` | `BOBOS_BIND`, `BOBOS_PORT` |

## Appendix B: source documents

| Topic | Document |
|---|---|
| The product principles and decisions | `SPEC.md` |
| The contracts between the parts: the compiled definition, the API, the events | `docs/CONTRACTS.md` |
| The protocol between the server and the runner | `sandbox/PROTOCOL.md` |
| The sandbox design, with the test evidence and timings | `sandbox/README.md` |
| What is protected, and the hardening checklist | `docs/security.md` |
| Packaging, the bundle and the pipeline | `docs/DISTRIBUTION.md`, `docs/operate/` |
| Every manifest key and every environment key | `docs/reference/agent-manifest.md`, `docs/reference/environment.md` |
| The SDK that runs Bob | `runtime/vendor/bob-agent-sdk/README.md` |
| Claude Managed Agents | https://platform.claude.com/docs/en/managed-agents/overview |
| Omnara | https://docs.omnara.com/introduction |
| AgentOS (Agno) | https://docs.agno.com/ |
