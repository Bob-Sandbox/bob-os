# Bob OS architecture

> Version: Bob OS 0.4.0. This report describes the code on the `main` branch at that release.

Bob OS runs custom IBM Bob agents without a person at the keyboard, on machines that the customer controls. A user describes an agent in a folder of text files. Bob OS runs each task of that agent in a container, records everything that Bob does, asks a person before sensitive actions, and returns Bob's answer and Bob's changes.

Three design decisions shape the whole system:

1. **Bob OS runs Bob. It has no agent loop of its own.** Bob Shell is the agent. Bob OS starts Bob Shell with the Agent Client Protocol (ACP) through `bob-agent-sdk`, and it manages everything around Bob.
2. **Bob runs inside the sandbox, next to the files.** The server does not run tool calls. It tells the sandbox what to do and records what occurs. One container runs one turn, and two volumes carry the session from turn to turn.
3. **The sandbox boundary is the security control.** Bob holds its model credential and runs shell commands, so the container, its firewall and a git proxy limit what any command can reach. Approval controls what Bob does. It does not contain a hostile command.

This report explains each part, how the parts connect, and where the limits are.

## Table of contents

1. [Concepts](#1-concepts)
2. [System overview](#2-system-overview)
3. [How Bob OS drives Bob: ACP and bob-agent-sdk](#3-how-bob-os-drives-bob-acp-and-bob-agent-sdk)
4. [Agents: from a folder to a running Bob](#4-agents-from-a-folder-to-a-running-bob)
5. [The server](#5-the-server)
6. [The life of a turn](#6-the-life-of-a-turn)
7. [The sandbox](#7-the-sandbox)
8. [Network control](#8-network-control)
9. [The repository and the git proxy](#9-the-repository-and-the-git-proxy)
10. [The vault and secrets](#10-the-vault-and-secrets)
11. [The security model](#11-the-security-model)
12. [Clients: the CLI and the console](#12-clients-the-cli-and-the-console)
13. [Deployment, images and the release pipeline](#13-deployment-images-and-the-release-pipeline)
14. [Limits and defaults](#14-limits-and-defaults)
15. [Known limits and planned work](#15-known-limits-and-planned-work)
16. [Where to read more](#16-where-to-read-more)

---

## 1. Concepts

Bob OS uses the model of Claude Managed Agents and Omnara: agents, environments, sessions and events.

| Term | Meaning | Changes |
|---|---|---|
| **Agent** | Who does the work. A folder with an `agent.md` manifest, in Bob's own file formats. Each change makes a new version. | Rarely |
| **Environment** | What the sandbox contains and what it can reach: packages, variables, secrets, network rules. | Rarely |
| **Session** | One task: an agent, an environment, an optional git repository and a first message. | Every run |
| **Turn** | One message from the user and Bob's work on it. A session has one or more turns. | Every message |
| **Event** | One entry in the log of a session: a message, a tool call, an approval request, a state change. | Continuously |
| **Vault** | The encrypted store for secrets. A value can be set and deleted, but never read back. | Rarely |

Two more terms appear in this report:

- **Bob Shell** is IBM Bob's command-line agent (the npm package `@ibm/bob`). The sandbox image contains version 2.1.0.
- **AgentOS** is the server framework of Agno. Bob OS is an AgentOS deployment and uses Agno 3.2.0 exactly as released.

---

## 2. System overview

### 2.1 The parts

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

| Part | Folder | Language | Role |
|---|---|---|---|
| Server | `server/` | Python | The API, the session state, the event log, the vault, environments, and the code that starts turns. |
| Sandbox | `sandbox/` | Python | The container manager, the firewall, the git proxy, and the runner that executes one turn inside a container. |
| Runtime | `runtime/` | Python | The turn logic: it writes the agent's files, prepares the workspace, runs Bob through `bob-agent-sdk`, and reports the changes. |
| `bob-agent-sdk` | `runtime/vendor/bob-agent-sdk/` | Python | The harness that speaks ACP with Bob Shell. A copy of the public SDK is kept in the repository. |
| CLI | `cli/` | TypeScript | The `bobos` command. An API client, plus `bobos local` to run the stack on one machine. |
| Console | `console/` | TypeScript, React | The web UI. Static files that the server serves at `/console/`. |
| Deployment bundle | `deploy/`, `images/` | Compose, Containerfiles | Two images and the compose files that an operator starts. |

### 2.2 Where each responsibility lives

The split between the server and the sandbox is the most important boundary in the system.

| Responsibility | Server | Sandbox |
|---|---|---|
| The agent loop (model calls, tool calls) | No | Yes: Bob Shell |
| The files of the task | No | Yes: the workspace volume |
| The session record and the event log | Yes: Postgres | A copy of the record only |
| Session limits (model requests, cost) | Yes: counts the totals | Gets only what is left |
| Secrets at rest | Yes: the vault | No |
| The git token | Passes it to the git proxy | Never in the turn container |
| Redaction of secret values | Yes, before anything is stored | No |
| The decision to allow a tool call | Records it and delivers it | Bob waits for it |

### 2.3 What Bob OS reuses and what it builds

| From | Bob OS reuses |
|---|---|
| **AgentOS (Agno 3.2.0)** | The web application, storage of versioned agent definitions, storage of sessions and runs, the pause for human approval, and run cancel. |
| **bob-agent-sdk** | The ACP client for Bob Shell: sessions, streaming, permissions, hooks, usage and limits. |
| **Bob's file formats** | Modes, rules, skills, subagents, MCP servers and hooks. An agent that works in Bob IDE works in Bob OS. |

Bob OS builds the parts that none of these have: the `/v1` API, its own session state machine and event log, the manifest compiler, environments, the vault, the sandbox, the firewall, the git proxy, the CLI and the console.

---

## 3. How Bob OS drives Bob: ACP and bob-agent-sdk

### 3.1 The Agent Client Protocol

The Agent Client Protocol (ACP) is an open protocol between a client, such as an editor, and a coding agent. The messages are JSON-RPC, one message per line, on the agent's stdin and stdout. Bob Shell is an ACP agent when it starts as `bob acp`.

Bob OS does not speak ACP itself. `bob-agent-sdk` is the ACP client. It uses the Python package `agent-client-protocol` 1.0.0.

### 3.2 The process that the SDK starts

The SDK builds one command and starts it as a child process:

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

In Bob OS the command is `bob acp --trust --accept-license`. Bob OS adds `--auto-approve` only when the manifest has `approval: auto`. The Bob API key reaches Bob as the environment variable `BOB_API_KEY`.

### 3.3 The ACP conversation of one turn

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

Facts about this conversation that matter for the design:

- **Bob calls only two client methods:** `session/update` and `session/request_permission`. The SDK passes no client capabilities, so Bob does not ask the client to read files or to run terminals. Bob does that work itself, inside the sandbox.
- **The mode travels as metadata.** The SDK sends the mode slug in `_meta` of `session/new`, under the key `bob/mode`. Bob OS writes the agent's instructions as a custom Bob mode, and Bob starts in it.
- **The main model cannot be selected.** Bob does not offer model selection over ACP. A subagent file can set `modelTier` (`fast`, `premium`, `ultra`, `explorer`).
- **Usage comes from a Bob extension.** `_bob/task/export` returns the number of model requests and the cost. The SDK reads it at each tool call. Limits work only when Bob reports the capability `bob/extensions`.
- **A later turn resumes Bob's own conversation.** The SDK calls `session/resume` with the session id that Bob created on the first turn. Bob keeps that conversation in its home folder (`~/.bob`), which is on the session's home volume.

### 3.4 What Bob OS asks of the SDK

The runtime builds one `BobAgentOptions` object for each turn. This is the complete configuration of Bob for that turn:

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

The SDK returns typed messages (`AssistantMessage`, `ToolResultMessage`, `PlanMessage`, `ResultMessage`). The runtime turns them into five plain event kinds: `text`, `plan`, `tool_call`, `tool_result` and `usage`. These five kinds are the only vocabulary between Bob and the remainder of Bob OS.

### 3.5 Approvals

When the manifest has `approval: ask`, the runtime gives the SDK a `can_use_tool` callback:

```python
# runtime/bobos_agent/turn.py
async def can_use_tool(tool: sdk.ToolUseBlock, context: sdk.ToolPermissionContext) -> sdk.PermissionResult:
    allowed = await approve(tool_name(tool), tool.input, tool.id)
    return sdk.PermissionResultAllow() if allowed else sdk.PermissionResultDeny()
```

Bob sends `session/request_permission` and waits. The callback waits for a person. The SDK then answers Bob with the option `allow_once` or `reject_once`. Section 6.3 follows the request from Bob to the user and back.

When no callback is present, or the turn is interrupted, the SDK answers `cancelled`. Bob does not run the tool.

### 3.6 Hooks

Bob runs hook commands at fixed points, for example before a tool call. The SDK uses this in two ways.

- **To run the agent's hooks.** The SDK registers one fixed `curl` command for every hook event in Bob's settings. The command posts the event to a small HTTP server that the SDK runs on `127.0.0.1`, with a random port and a bearer token. The SDK then calls the Python callback for that event. In Bob OS the callback runs the shell command from the manifest: the event is JSON on stdin, exit code 2 blocks the action, and a timeout denies a `PreToolUse` or `PermissionRequest` event.
- **To learn Bob's tool names.** ACP tool calls do not carry the name that Bob uses for a tool, such as `execute_command`. Hook events do. The events and approval requests of Bob OS show these names because hooks are always on.

The hook server does not take approval decisions. A command that Bob runs can call the hook server, because it has the same environment. It can run the agent's own hooks. It cannot answer a permission request or change the tool name that a request shows.

### 3.7 Limits

`max_turns` counts model requests. `max_cost` counts Bobcoins. Both are limits for the whole session.

The server owns the totals. Before each turn it computes what the session has left and sends that to the sandbox as the budget of the turn. The SDK checks the usage at each tool call and stops Bob when a limit is reached. Nothing that Bob writes on the volumes can change the totals.

### 3.8 The copy of the SDK in the repository

`runtime/vendor/bob-agent-sdk/` holds a copy of the public SDK (version 0.1.0). `runtime/vendor/VENDORED.md` records the source commit and the local changes. The reason for the copy is a build that does not depend on another repository. The SDK is public, and Bob OS is private, so nothing about Bob OS goes into the SDK.

---

## 4. Agents: from a folder to a running Bob

### 4.1 The agent folder

An agent is a folder. Only `agent.md` is required.

```
pr-reviewer/
  agent.md                      the manifest
  skills/review-checklist/SKILL.md
  agents/test-runner.md         a subagent
  rules/style.md                a rule that is always active
  hooks/check-command.sh        a hook script
```

The manifest is a Markdown file with a YAML header. The header lists the parts of the agent. The body is the instructions.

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

The manifest does not contain secret values, the environment or the task. It names secrets. The user selects the environment and gives the task when a session starts.

### 4.2 The path of a definition

```mermaid
flowchart LR
    F["Agent folder<br/>agent.md + files"] -->|"bobos apply<br/>(CLI or console reads the files)"| P["Payload<br/>manifest, instructions, files"]
    P -->|"POST /v1/agents/apply"| C["Manifest compiler<br/>(server)"]
    C -->|"strict checks"| D["Compiled definition<br/>plain JSON, under 700 KB"]
    D -->|"stored as a new version"| S[("Agno component store")]
    S -->|"each turn"| R["Runtime in the sandbox"]
    R --> M["Files where Bob reads them"]
```

The manifest is an input format. The server stores only the compiled definition. A new version is created only when the compiled definition changes.

The compiler is strict. An unknown key is an error that names the key. Every path must stay inside the agent folder. Each subagent file is checked, because Bob drops an invalid subagent file without a message.

### 4.3 Where the parts go in the sandbox

At the start of each turn, the runtime writes the agent's parts where Bob reads them. It does not write into the user's repository.

| Part of the agent | Bob reads it from |
|---|---|
| Instructions and tool groups (the agent's own mode), and the `modes` file | `$HOME/.bob/settings/custom_modes.yaml` |
| Skills | `$HOME/.bob/skills/<name>/` |
| Rules | `$HOME/.bob/rules/<file>.md` |
| Subagents | `<workspace>/.bob/agents/<name>.md`, listed in `.git/info/exclude` |
| The whole agent folder | `$HOME/.bobos/agent/`. Hook commands that start with `./` run from here. |
| MCP servers | Session options in memory. `${NAME}` is replaced from the environment. They are never written to disk. |

Before it writes, the runtime clears `$HOME/.bob` except Bob's conversation store. A rule, a skill or a setting that Bob wrote in an earlier turn does not stay active.

---

## 5. The server

### 5.1 An AgentOS deployment

The server is a FastAPI application inside AgentOS. Bob OS builds a base application with its own middleware and routes, and then gives it to AgentOS:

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

The Bob OS API is under `/v1`. Of the standard AgentOS routes, the server serves only read-only ones (health, info, config, agent reads, the API documents). Every other AgentOS route answers 404, because it would go around `/v1` and its redaction. WebSocket connections are refused.

### 5.2 How the concepts map to AgentOS

| Bob OS | AgentOS |
|---|---|
| Agent | A stored component with versions. Its configuration is the compiled definition. |
| Session (`sesn_...`) | An Agno session with the same id. |
| Turn | One run. |
| Approval request | A paused run. The decision continues the run. |
| Interrupt | A run cancel. |
| Environment, vault, event log, session state | New in Bob OS. AgentOS has no equivalent. |

For each turn, the server builds an agent object and runs it:

```python
# what the server does for one turn, in outline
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

`NativeBobAgent` is an Agno external agent. It does not call a model. It starts the turn's containers, sends the turn to the runner, and yields Agno run events from what the runner reports.

### 5.3 Storage

Postgres is the only database. It has two schemas.

| Schema | Owner | Content |
|---|---|---|
| `agno` | Agno creates and manages its tables. | Components and their versions (agents), sessions, runs, approvals. |
| `bobos` | Bob OS. | `secrets`, `environments`, `sessions`, `events`, `schema_version`. |

The server never creates or changes tables. The operator command `bobos-admin migrate` does. At start, the server checks the schema version and stops with a clear message when it is not the version that the server needs.

### 5.4 The session state machine

A session is in one of three states. An idle session always has a reason.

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

While a session waits for an approval, its state is `idle`, but its turn and its container are still live. Bob waits inside the container for the decision.

### 5.5 The event log

Each event has a sequence number (`seq`) that starts at 1 and has no gaps. The server takes the next number under a row lock on the session, in the same transaction as the insert.

| Group | Event types |
|---|---|
| From the user | `user.message`, `user.interrupt`, `user.approval` |
| From Bob | `agent.message`, `agent.plan`, `agent.tool_call`, `agent.tool_result` |
| Approval | `approval.requested` |
| Session | `session.state`, `turn.completed`, `session.error` |
| Repository | `repository.pushed`, `repository.push_refused`, `repository.pull_request` |
| Stream only, not stored | `agent.message_delta`, `stream.joined` |

An example of a stored event:

```json
{
  "seq": 12,
  "session_id": "sesn_5f2c...",
  "type": "agent.tool_call",
  "created_at": "2026-11-15T14:02:11Z",
  "data": {"tool_call_id": "call_7", "tool": "execute_command", "input": {"command": "pytest -q"}}
}
```

A client reads the log in pages (`GET /v1/sessions/{id}/events?after=<seq>`) or follows it as server-sent events (`GET /v1/sessions/{id}/events/stream?after=<seq>`). The stream sends the stored events first and then the live ones. A client that loses the connection connects again with the last `seq` that it saw, and misses nothing.

### 5.6 The API in short

Every call except `GET /v1/health` carries `Authorization: Bearer <token>`. Errors are `{"error": {"code": "...", "message": "..."}}`.

| Area | Calls |
|---|---|
| Agents | `POST /v1/agents/apply`, `GET /v1/agents`, `GET /v1/agents/{id}`, versions, archive |
| Environments | `POST /v1/environments/apply`, list, get, rebuild, archive |
| Secrets | `PUT /v1/secrets/{name}`, `GET /v1/secrets` (names only), `DELETE /v1/secrets/{name}` |
| Sessions | `POST /v1/sessions`, list, get, `messages`, `interrupt`, `approvals/{id}`, `events`, `events/stream`, `result`, `push`, `archive` |
| Platform | `GET /v1/status`, `GET /v1/usage`, `GET /v1/sandboxes`, `POST /v1/sandboxes/{id}/stop` |

The server is the only component that the CLI and the console call. Both use only this API.

### 5.7 Environments and their images

An environment is a YAML file:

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

An environment without `packages` uses its base image unchanged. With `packages`, the server builds an image on the base image and names it `<stack>-env-<name>:<hash>`. The build installs the packages as root, removes the setuid and setgid bits of every file, and sets the user of the image to uid 1000. The build has a time limit of 30 minutes and limits for memory and CPU.

The server refuses a sandbox image that has a version other than its own. This check runs at server start for the default image and before each turn for every image.

---

## 6. The life of a turn

### 6.1 From a message to a result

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

The turn runs as a background task on the server. The session continues when the client disconnects.

### 6.2 The protocol between the server and the runner

The server and the runner talk in JSON lines: one JSON object for each line, on the stdin and the stdout of `podman run -i` (or `docker run -i`). There is no network connection between the server and a sandbox.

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

The server treats every message from the runner as untrusted. It checks each one against the protocol: known fields only, with type and size limits. A result that breaks a rule fails the turn.

### 6.3 An approval, from start to finish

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

The approval id that a client sees is a hash of the run id and Bob's tool call id. A client cannot use it to address a request of another session.

### 6.4 An interrupt

The server sends `interrupt` to the runner. The runner sends ACP `session/cancel` to Bob, waits a short time for Bob's final usage, commits the work so far on the session branch, and sends `result` with status `cancelled`. The session becomes `idle` with reason `interrupted`. An interrupted turn keeps its work.

### 6.5 The result of a turn

When a turn ends, the runtime commits Bob's changes on the session branch and reports:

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

`changed_files` and `patch` are cumulative from the start of the session. `GET /v1/sessions/{id}/result` returns Bob's last answer, the usage and this workspace report.

### 6.6 When something fails

| Failure | What occurs |
|---|---|
| A container or the firewall does not start | Everything of the turn is removed. The turn fails before Bob starts. |
| The runner cannot confirm the firewall | The runner sends an error result and exits. Bob does not start. |
| The server stops during a turn | The runner's stdin closes, and the runner stops the turn, commits the work and exits. If the engine does not pass the end of stdin on, the runner stops after 120 seconds without a `ping`. |
| The server starts again | It removes leftover sandbox containers. A session that was `running` becomes `idle` with reason `error`. The next message starts a new container on the same volumes, and Bob resumes the conversation. |
| A turn runs too long | The runner stops it after 2 hours, with a warning in the result. |
| Bob does not know the conversation any more | The next turn starts a new Bob conversation in the same workspace, and the result carries a warning. |

A session never stays `running` forever.

---

## 7. The sandbox

### 7.1 The containers of one turn

A turn uses up to four containers. They share one network namespace, which the infra container owns.

| Container | User | Lifetime | Role | Holds |
|---|---|---|---|---|
| `<prefix>-<session>-<n>-infra` | 65534 (nobody) | The turn | Owns the network and process namespaces. Does nothing else. | No volumes, no secrets |
| `<prefix>-<session>-<n>-egress` | 0, with only `NET_ADMIN` | Under one second | Installs the firewall in the namespace, reads it back, and exits. | No volumes, no secrets |
| `<prefix>-<session>-<n>-git` | 64000 | The turn, only for a session with a repository | The git proxy. | `GIT_TOKEN` |
| `<prefix>-<session>-<n>` | 1000 | The turn | The runner and Bob Shell. | The two volumes, `BOB_API_KEY`, the named secrets |

The infra, egress and git containers always start from the server's own sandbox image. An environment's image is used only for the turn container. A user who controls an environment image therefore cannot change the firewall code or the git proxy.

### 7.2 The start order

The order is the security property. No process that can read the volumes or the secrets exists before the firewall does.

```mermaid
flowchart LR
    A["1. Volumes exist"] --> B["2. infra container<br/>(owns the namespace)"]
    B --> C["3. egress helper<br/>installs the rules"]
    C --> D["4. git proxy<br/>(if a repository)"]
    D --> E["5. turn container<br/>joins the namespace"]
    E --> F["6. runner checks the rules<br/>from inside"]
    F --> G["7. Bob starts"]
```

If any step fails, the manager removes everything of the turn and the turn fails.

### 7.3 The turn container

The manager builds the engine command. These are the flags that harden the turn container:

```python
# sandbox/bobos_sandbox/manager.py
args = ["run", "-i", "--rm", "--name", self.name, "--user", self.user, "--workdir", "/", "--stop-timeout", "5"]
args += ["--log-driver", "none", "--read-only", "--tmpfs", f"/tmp:rw,mode=1777,size={self.tmp_size}"]
args += ["--cap-drop", "ALL", "--security-opt", "no-new-privileges"]
args += ["-v", f"{self.work_volume}:{WORKSPACE}", "-v", f"{self.home_volume}:{self.home}"]
args += ["--network", self.network or "none"]
```

| Property | Value | Reason |
|---|---|---|
| User | `1000:1000`. Root is refused. | Bob and its commands are not root. |
| Root file system | Read-only | Only the two volumes and `/tmp` are writable. |
| Capabilities | None | Bob cannot change the firewall or send raw packets. |
| `no-new-privileges` | On. The image has no setuid or setgid files. | No path to root inside the container. |
| Resources | 2 CPUs, 2 GB memory with no extra swap, 512 processes, `/tmp` of 1 GB | One sandbox cannot use up the host. |
| Engine log | Off (`--log-driver none`) | The engine keeps no copy of output that is not redacted. |
| Host mounts | None | Bob cannot see the host's files. |
| Network | The infra container's namespace | The firewall is already in place. |

The command of the container is `/usr/local/bin/python -I -m bobos_sandbox.runner`, started from `/`. The `-I` option and the working folder make sure that Python imports no file from the volumes. A file that Bob planted in an earlier turn cannot run before the firewall check.

Secret values go to the container in an environment file with mode 0600, in a private temporary folder. The manager removes the file as soon as the container started. The values are never on a command line.

### 7.4 The volumes

Each session has two named volumes. They are the only state that a turn leaves behind.

| Volume | Mounted at | Holds |
|---|---|---|
| `<prefix>-<session>-work` | `/workspace` | The repository clone or the work folder. |
| `<prefix>-<session>-home` | `/home/bob` (`HOME`) | Bob's conversation store (`~/.bob`), the agent's files, and the runner's copy of the session record. |

The database holds the event log, the session record and the id of Bob's conversation. The volumes hold the files and the conversation itself. Archiving a session removes both volumes. The event log stays readable.

### 7.5 What is reset between turns

Bob can write to both volumes. At the start of each turn, the runtime resets everything that could change how the next turn behaves.

| Item | At turn start |
|---|---|
| `~/.bob` | Cleared, except Bob's conversation store. Rules, skills, modes, settings and MCP files are then only the agent's. |
| `~/.gitconfig` | Written again. |
| `.git/config` of the workspace | Rewritten with only plain keys, also at turn end. |
| The runner's own git commands | They run no hooks, pagers, editors or filters, and read no global configuration. |
| Session limits | Counted by the server. Nothing in the sandbox changes them. |

The repository files and the other files of the home folder carry over. They are the session's work.

### 7.6 Protection of the runner and Bob from Bob's commands

The runner, Bob and the commands that Bob runs all have uid 1000. Without protection, a command could read the runner's memory or Bob's environment through `/proc`.

- The runner makes itself not dumpable (`prctl(PR_SET_DUMPABLE, 0)`).
- Bob Shell starts with a small preload library (`nodump.so`) that does the same in the `node` process and then removes itself from the environment.

Another process of the same user then cannot trace these processes or open their `/proc` entries.

---

## 8. Network control

### 8.1 Why the firewall is inside the namespace

The first design gave each turn its own engine network with isolation options. A stress test found that this failed: when any isolated network on the machine was torn down, the engine's network layer (netavark 1.12) removed a global rule, and isolation was off for every network until the next set-up. 39 of 40 rounds leaked under load.

The current design does not depend on the engine's network options. All sandboxes join one plain bridge network that is never torn down. Each turn gets its own nftables rules in its own network namespace. The same stress test then showed 0 leaks.

### 8.2 The rules

The egress helper installs one nftables table. This is the real output for a `restricted` turn of a session with a repository (the long list of blocked ranges is shortened to `<blocked>`):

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

How to read it:

- **`policy drop`** on both chains: a packet that no rule accepts is dropped.
- **`meta skuid 64000 jump git`**: packets from the git proxy's user go to their own chain. That chain accepts only the git host. The jump comes before the DNS rule, so the proxy cannot make DNS queries.
- **`<blocked>`** is every private, shared, link-local, loopback, multicast and reserved IPv4 range, plus the addresses in the server setting `BOBOS_EGRESS_BLOCK`. Other sandboxes, the server, the database, the engine gateway and the host are in these ranges.
- **IPv6** is dropped, except loopback.
- The last accept rules are the allow list of a `restricted` environment, as IP addresses.

### 8.3 The two modes

| Traffic | `open` (default) | `restricted` |
|---|---|---|
| Loopback | Allowed | Allowed |
| DNS (port 53) to the sandbox's name servers | Allowed | Allowed |
| Private and reserved ranges, and `BOBOS_EGRESS_BLOCK` | Dropped | Dropped |
| IPv6 | Dropped | Dropped |
| Other public addresses | Allowed | Only TCP to the addresses of the `allow` hosts, on ports 80 and 443 or one named port, and Bob's service hosts on port 443 |
| Incoming connections | Dropped | Dropped |

In `restricted` mode the server adds Bob's own service hosts to every allow list, because Bob cannot work without them. It does not add the repository host: only the git proxy reaches it.

### 8.4 The check from inside

Before the runner starts Bob, it confirms that the rules are active. It sends one UDP datagram to each of several private addresses and to the default gateway, and in `restricted` mode also to a public address that is not allowed. A drop by the container's own rules makes the send call fail at once with the error `EPERM`, and nothing else causes that error. If any address is not dropped, the turn fails with "The sandbox network isolation could not be verified", and Bob does not start.

### 8.5 The limits of `restricted`

The allow list works by IP address, not by host name. The helper resolves each name once, when the turn starts.

- Every other site on an allowed address is reachable on the same ports. Bob's model service is on shared Cloudflare addresses, so other sites on those addresses are reachable on port 443 in every restricted sandbox.
- A host whose addresses change during a turn can become unreachable.
- DNS answers any name in both modes, so data can leave through DNS queries.

A proxy that filters by host name would close the first two gaps. It is not built.

---

## 9. The repository and the git proxy

### 9.1 The workspace

A user attaches a repository when a session starts, with an HTTPS URL, an optional ref and a push rule. On the first turn, the runtime clones the repository into `/workspace/repository`, checks out the ref, and creates the session branch `bobos/<first 8 characters of the session id>`. Bob works on that branch. After every turn, the runtime commits Bob's changes with the author `Bob OS <bobos@localhost>`.

Without a repository, Bob works in `/workspace`, which the runtime makes a git repository so that it can report the changes.

The changes leave the sandbox in three ways:

1. **As a patch.** The user downloads the diff from the result at any time. This needs no credential.
2. **By Bob.** Bob runs `git push`, or `bobos-pr create` to open a pull request.
3. **By the user.** `bobos sessions push` (or **Push branch** in the console) starts a control turn that pushes the session branch. Bob is not called in that turn.

### 9.2 The git proxy

The git token never enters the turn container. A small HTTP proxy holds it.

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

How the parts fit:

- **The rewrite.** The runtime writes a git `insteadOf` rule in `~/.gitconfig` that sends the repository's URL to `http://127.0.0.1:7801/<host>/<path>`. The remote of the repository stays the real URL, and Bob's plain `git push` works.
- **The separation.** The proxy shares the turn's network namespace but not its process namespace. The turn container cannot see, trace or signal the proxy's process. The proxy has no volumes, a read-only root file system, no capabilities and no engine log.
- **The token.** It reaches the proxy in an environment file. The proxy removes it from its own environment at start. It adds the token only to requests for the session repository, over HTTPS with certificate checks, to the addresses that the firewall allowed when the turn started. It follows no redirect.
- **The firewall.** Only uid 64000 can reach the git host's addresses. In `restricted` mode, Bob's own commands cannot connect to the git host at all unless the environment's allow list names it.
- **The routes.** The proxy serves only git smart HTTP for the session repository and, for GitHub and GitHub Enterprise, creating, listing and reading its pull requests. Everything else gets 403.

### 9.3 The push rule

Each session has one push rule. The proxy reads the list of ref updates of a push before it forwards anything to the git host.

| Rule | Bob can push |
|---|---|
| `branches` (default) | Branches only. No tags, no deletes, and never the branch that the session started from. |
| `session` | Only the session branch `bobos/<id>`. No delete. |
| `all` | Whatever the token permits. |
| `off` | Nothing, and no pull requests. The session is read-only. |

The check is one function:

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

The proxy reads the ref list exactly as git does on the server side. It refuses a push that it cannot read with certainty: a ref name with control characters, a signed push, or a list that is too large. A refused push gets a normal git report, so Bob sees `remote: Bob OS: ...` and knows why.

Each forwarded push, refused push and new pull request becomes a session event (`repository.pushed`, `repository.push_refused`, `repository.pull_request`).

---

## 10. The vault and secrets

### 10.1 Storage

The server encrypts each secret value with Fernet (AES-128 in CBC mode with an HMAC-SHA256 signature) before it stores it in Postgres. The key is a server setting (`BOBOS_VAULT_KEY`). No client holds it. `bobos-admin vault rotate-key` encrypts every value again with a new key.

A value can be set and deleted. No API call, no CLI command and no console page returns a value.

### 10.2 Which secrets a turn gets

The server reads the vault at the start of each turn, so a new value applies at the next turn.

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

A sandbox gets no other secret. `GIT_TOKEN` enters the turn container only when the agent or the environment names it itself.

### 10.3 Why secrets are inside the sandbox

In Claude Managed Agents, the agent loop runs on the server and secrets stay outside the sandbox. Bob OS is different, because Bob Shell is a complete agent that calls the model and the MCP servers itself. The Bob API key and the named secrets must therefore be in the turn container, and every command that Bob runs can read them.

The network rules of the environment are thus the main control on where a secret can go. This is the reason for `restricted` mode.

### 10.4 Redaction

Before the server stores or streams anything from a turn, it replaces every stored secret value with `[secret:NAME]`. This covers message text (also a value that is split across two chunks), tool names, inputs and outputs, plan entries, approval requests, the patch, error messages and git events. If redaction fails, the turn fails. The server does not store text that it did not redact.

The limits of redaction:

- It matches the exact value only. A changed form of the value, for example in base64, is not replaced.
- It protects the log. It does not stop Bob from using or sending a value.
- A value must have at least 8 characters, so that redaction does not hit ordinary words.

---

## 11. The security model

### 11.1 The threat that the design assumes

Bob runs commands on its own, on code from a repository, with a model credential in its environment. The design assumes that any command in the turn container can be hostile: a prompt injection in the repository, a bad dependency, or a mistake by Bob. It assumes that such a command has everything that Bob has.

The design does not assume that a client with the API token is hostile. One token gives full access to one installation.

### 11.2 Trust zones

```mermaid
flowchart TB
    subgraph z1["Trusted: the operator's control"]
        OP["Operator: .env, vault key, bobos-admin"]
        SRV["Server"]
        DB[("Postgres")]
    end
    subgraph z2["Trusted with the API token"]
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

### 11.3 The controls, by layer

| Layer | Control | Stops |
|---|---|---|
| Container | uid 1000, no capabilities, `no-new-privileges`, read-only root, no setuid files, no host mounts | Access to the host's files, and a path to root. |
| Resources | CPU, memory, process and `/tmp` limits; at most 8 sandboxes at once by default | One session that uses up the host. |
| Network | A firewall in each turn's namespace, installed before the turn container exists and checked before Bob starts | Access to other sandboxes, the server, the database and the host. |
| Start-up | `python -I` from `/`; `~/.bob`, git configuration and limits reset each turn | Code or configuration that an earlier turn planted. |
| Processes | The runner and Bob are not dumpable; the hook server takes no decisions | A command that approves its own later requests or reads Bob's memory. |
| Git | The token is only in the proxy; push rule; pinned addresses; no redirects | A stolen git token, and a push to a protected branch. |
| Protocol | The server checks every runner message and counts limits itself | A compromised runner that reports false usage or oversized data. |
| Log | Redaction before storage; no engine log | A secret value in the event log. |
| API | A bearer token, compared in constant time; no cross-origin access; a body limit of 4 MB; AgentOS write routes closed | Calls without the token, and calls that go around `/v1`. |
| Console | The token in the URL fragment and in the browser tab only; a strict content security policy; Bob's Markdown passes two sanitizers | A token in server logs, and script injection through Bob's output. |

### 11.4 What is not protected

These are known limits. A user must know them before an agent gets real credentials.

| Not protected | What it means |
|---|---|
| Secrets inside the sandbox | Bob and every command that it runs can read `BOB_API_KEY` and the named secrets. |
| Secrets on the engine | While a turn runs, a person who can run `podman inspect` on the host sees the secret values of the container. |
| An approved command | Approval controls what Bob does. A command that a person approved, or that `approval: auto` let run, has Bob's rights. Only the sandbox contains it. |
| The internet in `open` mode | The sandbox can reach every public address, so a secret can leave. |
| DNS | It resolves any name in both modes. Data can leave through DNS queries. |
| Shared addresses in `restricted` mode | Every site on an allowed IP address is reachable. |
| The repository | Bob can push what the push rule allows. With rule `all`, Bob can do whatever the token permits in that repository. |
| The API token | Everyone with the token can see every session and set every secret. There are no users or roles. |
| The engine socket | The server holds the socket of the container engine. With a rootful engine, a process that takes over the server has root on the host. With rootless Podman, it has the rights of the user who runs Podman. |

### 11.5 How the controls are tested

The safety suite (`e2e/security/`) runs against a real stack with real containers. The release pipeline runs it on the images of every release. For release 0.4.0 it reported 285 passed checks.

| Group | Checks |
|---|---|
| Container | The flags of the turn and helper containers, as the engine reports them, and the view from inside: empty capability sets, no setuid files, no sockets. |
| Network | What a sandbox can reach in `open` and `restricted` mode: the server, the database, the gateway, the host, another sandbox, the block list, IPv6. |
| Secrets | Secrets that are not named are absent. A test value is redacted in events, the session, the result, the stream, the server log and a database dump. |
| Separation | Two sessions cannot see each other's volumes, files or approvals. |
| Turns | Rules, git configuration and hooks that turn 1 planted are reset in turn 2. Changed usage on the volume cannot pass a limit. |
| API | Calls without a token, closed AgentOS routes, large bodies, input checks, the sandbox limit. |
| Git | The token is absent from the turn's environment, `/proc`, the volumes and the engine configuration. Push refusals and the firewall rule for the proxy's user. |

---

## 12. Clients: the CLI and the console

Both clients use only the `/v1` API. A task that is possible in one is possible in the other.

### 12.1 The `bobos` CLI

The CLI is a TypeScript program for Node 22 or later, built into one file. It holds a list of servers in `~/.bobos/config.json` (mode 0600), each with a name, a URL and a token. It never holds a vault key.

The shortest path from nothing to a result:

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

| Group | Commands |
|---|---|
| Connection | `login`, `logout`, `servers list`, `servers use`, `servers remove` |
| Definitions | `apply` (shows a plan first, then asks) |
| Resources | `agents`, `environments`, `secrets` |
| Sessions | `sessions start`, `list`, `get`, `connect`, `send`, `interrupt`, `approve`, `deny`, `events`, `result`, `push`, `archive` |
| Platform | `status`, `usage`, `sandboxes list`, `sandboxes stop`, `console` |
| Local stack | `local up`, `down`, `status`, `logs`, `upgrade`, `path` |

Design rules of the CLI:

- **A command that a person can run, a script can run.** Output is a table in a terminal and JSON when it is piped. Exit code 1 is a user error, and 2 is a server fault.
- **`apply` reads the folder on the client.** It sends the manifest, the instructions and only the files that the manifest names. It refuses binary files and files outside the agent folder, also through a symbolic link.
- **`sessions connect` follows the event stream.** It replays the stored log, then shows live events, asks for each approval, and sends the user's messages. The user can detach, and the session continues.
- **`bobos local`** runs the same deployment bundle that an operator uses, with `podman compose` or `docker compose`. It generates the API token, the vault key and the database password once, and keeps them in `~/.bobos/local/<stack>/.env`.

### 12.2 The console

The console is a React application (React 19, Vite). It has no backend of its own. The build puts static files into the server image, and the server serves them at `/console/`.

- **Sign-in.** `bobos console` opens `<server>/console/#token=<token>`. The token is in the URL fragment, which a browser never sends to a server. The console moves the token into the storage of the browser tab and removes it from the address bar.
- **Live events.** The console reads the same event stream as the CLI. It uses `fetch`, because the browser's own event-stream client cannot send an `Authorization` header.
- **Bob's output.** Bob's messages are Markdown that a model wrote, so the console treats them as untrusted. The Markdown renderer escapes all raw HTML and keeps only safe link types. A second sanitizer then keeps only an allow list of tags and attributes.
- **Pages.** Home, Sessions, Agents (with a manifest editor), Environments, Apply (drop a folder), Secrets, Usage and Platform.

---

## 13. Deployment, images and the release pipeline

### 13.1 The three pieces

Deploying Bob OS and using Bob OS are separate.

| Piece | Who uses it | What it is |
|---|---|---|
| Deployment bundle | An operator | Two container images, compose files and one `.env` file. Started with `podman compose` or `docker compose`. The `bobos` CLI is not needed on the host. |
| `bobos-admin` | An operator | A command inside the server image. It works on the database directly, so it also works when the server does not start. |
| `bobos` CLI | Every user | An API client. |

### 13.2 The stack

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

| Image | Content |
|---|---|
| `ghcr.io/bob-sandbox/bobos-server` | The server, the console, `bobos-admin`, the engine client. |
| `ghcr.io/bob-sandbox/bobos-sandbox` | Bob Shell, the runtime, the runner, the firewall helper, the git proxy. |

Both images are built for `linux/amd64` and `linux/arm64`. The server and the sandbox image of one release have the same version, and the server refuses another one. The images are private.

Four settings are required: the API token, the vault key, the database password and the path of the engine socket. A missing or wrong setting stops the server at start with one message that lists every problem.

The server and Postgres containers run with `no-new-privileges`, without capabilities (Postgres keeps the five that its entrypoint needs), and with memory and process limits. The server's root file system is read-only. TLS is not in the bundle: an operator puts a reverse proxy in front of the server.

### 13.3 `bobos-admin`

| Command | Does |
|---|---|
| `migrate` | Creates or updates the database schema. Safe to run again. |
| `token create`, `vault create-key` | Print a new API token or a new vault key, once. |
| `vault rotate-key` | Encrypts every secret again with a new key. |
| `doctor` | Checks the configuration, the database, the vault key, the engine and the sandbox image. Warns when the engine is rootful. |
| `backup`, `restore` | The content of both database schemas as one file. |

### 13.4 The release pipeline

```mermaid
flowchart LR
    T["Tag v0.4.0"] --> C["Check: tag equals VERSION"]
    C --> I["Build both images<br/>amd64 + arm64, scan, provenance"]
    I --> E["Start the bundle with the new images<br/>and fake Bob"]
    E --> A["API smoke test"]
    A --> P["Acceptance test (the CLI path)"]
    P --> S["Safety suite"]
    S --> R["Publish: deployment bundle,<br/>CLI package, checksums"]
```

| Workflow | Runs on | Does |
|---|---|---|
| `ci.yml` | Every pull request and push to `main` | Lint and tests for the CLI, the console, the server, the runtime and the sandbox, and integration tests with fake Bob in real containers. |
| `images.yml` | Pushes to `main`, and from the release | Builds and pushes both images. Scans them, and fails on a critical finding that has a fix. Fails if a package is public. |
| `e2e.yml` | After the images | Starts the bundle and runs the API smoke test, the acceptance test and the safety suite. This is also the test on Docker. |
| `release.yml` | A tag `v*` | Runs the three steps above and publishes the release assets. |
| `deploy.yml` | By hand | Deploys a released version to a host over SSH, and goes back to the earlier version if a step fails. Not yet run. |

**Fake Bob** makes these tests possible without credentials or cost. It is a stand-in for Bob Shell inside the runtime. Keywords in the input make it ask for approval, run for a long time, fail, or use several model requests. Every other part of the turn is real: the containers, the firewall, the git proxy, the protocol and the server.

---

## 14. Limits and defaults

| Limit | Value | Set by |
|---|---|---|
| Turn container | 2 CPUs, 2 GB memory, 512 processes | Fixed |
| `/tmp` in the turn container | 1 GB | `BOBOS_SANDBOX_TMP_SIZE` |
| Sandboxes at the same time | 8. More gives HTTP 429. | `BOBOS_MAX_SANDBOXES` |
| Maximum time of one turn | 2 hours | Fixed |
| Server heartbeat to the runner | A `ping` every 5 seconds. The runner stops after 120 seconds without one. | Fixed |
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

---

## 15. Known limits and planned work

### 15.1 Limits of the current design

| Limit | Detail |
|---|---|
| One host | The volumes are local, and no lock stops two servers from running the same session. Bob OS runs on one machine. |
| One user | One API token for each installation. There are no users, roles or projects. `SPEC.md` holds a proposal for projects and teams. |
| The server holds the engine socket | See section 11.4. A later version moves the sandboxes behind a separate runner, so that the server needs no socket and sandboxes can run on other hosts. |
| Docker | Developed and tested on Podman. The pipeline runs the bundle and the safety suite on Docker, but daily use on Docker is not tested. |
| No reattach | After a server restart, a turn that was running is lost. The session continues with the next message. |
| No history of Bob's state | The home volume holds only the current state. If the volume is lost, Bob's conversation is lost. The database keeps the event log. |
| `restricted` works by IP address | See section 8.5. |
| The model | Bob selects the model itself. An agent cannot set it. |
| Checks of skills and modes | The server checks subagent files in detail. For skills it checks only that `SKILL.md` exists. |

### 15.2 The second sandbox backend

The setting `BOBOS_SANDBOX_BACKEND=agno` selects an older backend that runs turns on Agno's own sandbox code. It needs three patches to Agno, it sets no firewall, and it has no git proxy. The default backend, `native`, is the one that this report describes. The `agno` backend is kept as an option and is not published as an image.

### 15.3 Dependencies that can change

- Bob OS uses Agno's interface for external agents, human approval and cancel. A new Agno version can change it. Agno is pinned to 3.2.0.
- Bob OS uses Bob Shell's ACP extensions for the mode and for usage. A new Bob Shell version can change them. The sandbox image pins Bob Shell 2.1.0.

---

## 16. Where to read more

| Topic | Document |
|---|---|
| The product principles and decisions | `SPEC.md` |
| The exact contracts between the parts: the compiled definition, the API, the events | `docs/CONTRACTS.md` |
| The protocol between the server and the runner | `sandbox/PROTOCOL.md` |
| The sandbox design, with test evidence and timings | `sandbox/README.md` |
| What is protected and the hardening checklist | `docs/security.md` |
| Packaging, the bundle and the pipeline | `docs/DISTRIBUTION.md`, `docs/operate/` |
| Every manifest key and every environment key | `docs/reference/agent-manifest.md`, `docs/reference/environment.md` |
| The SDK that runs Bob | `runtime/vendor/bob-agent-sdk/README.md` |
