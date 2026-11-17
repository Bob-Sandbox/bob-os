# Bob OS: projects and members (contract)

> Status: agreed in direction with Adam on 2026-11-15. Owner: the orchestrator. Implementers do not change this file. If a part cannot be built as written, they tell the orchestrator.
>
> This document is the contract for the first version of multi-user Bob OS (issue 24). It adds to `docs/CONTRACTS.md`. Where the two differ, this document is right.

## 1. The model

| Term | Meaning |
|---|---|
| **Installation** | One running Bob OS: one server and one database. On a user's machine, `bobos local` calls it a stack. |
| **Project** | A separate workspace inside an installation. It has its own agents, environments, secrets, sessions, events, usage and members. |
| **Admin** | A named API key of the installation, not of one project (an admin key). An admin manages projects and keys, and works in any project. |
| **Member** | A named API key of one project (a project key). A member works only in that project. There are no user accounts and no sign-in in this version. |
| **Role** | `admin` or `member`. There is no other role. |
| **Installation key** | The token in the server setting `BOBOS_API_TOKEN`. It can do everything an admin can do. The operator uses it to start, for example to create the first admin. |
| **Project secret** | A vault secret of a project. Every session of the project can use it. |
| **Member secret** | A vault secret that one member set for themselves. Only sessions that this member started use it. |

Rules:

- Every agent, environment, secret, session and event belongs to exactly one project.
- A project named `default` always exists. Everything that an installation holds before this change belongs to `default`.
- A person with the installation key and no other setup works in `default`, exactly as before this change. One file and one command still start a first session.
- Changed on 2026-11-16: an admin is an admin of the whole installation. Before, a project key could have the role `admin` inside its project. Schema version 10 turns each such key into a `member`.
- A call never reveals that a thing exists in another project. A thing of another project is `404 not_found`.
- Members of one project trust each other. A session runs with the secrets of the member who started it, and the agents of a project are shared.

## 2. Who a call is from

Every call except `GET /v1/health` and the console's static files carries `Authorization: Bearer <token>`.

| Token | Project of the call | Role | Member identity |
|---|---|---|---|
| The installation key | The header `X-Bobos-Project: <name>`, else `default`. An unknown or archived project is `404 project_not_found`. | `admin` | id `installation`, name `installation` |
| An admin key (section 5) | As for the installation key. | `admin` | The id and the name of the key |
| A project key (section 5) | The project of the key. The header `X-Bobos-Project`, if present, must name that project, else `403 wrong_project`. | `member` | The id and the name of the key |
| No token, a wrong token, a revoked key, or a project key of an archived project | | | `401 unauthorized` |

The server compares the installation key in constant time. It stores an admin key and a project key only as a SHA-256 hash and finds each by that hash.

`GET /v1/me` returns the identity of the call. `scope` is `installation` for the installation key and an admin key: the token works in any project. It is `project` for a project key. `installation` is `true` only for the installation key.

```json
{"project": "payments", "role": "member", "member": {"id": "key_3f9a1c2b7d4e", "name": "dana"}, "installation": false, "scope": "project"}
{"project": "payments", "role": "admin", "member": {"id": "adm_9b1e0c4d2a7f", "name": "ada"}, "installation": false, "scope": "installation"}
```

## 3. What each role can do

| Action | `member` | `admin` |
|---|---|---|
| Read agents, environments, project secret names, usage, status | yes | yes |
| See every session of the project, with its events and result | yes | yes |
| Apply and archive agents | yes | yes |
| Apply, rebuild and archive environments | yes | yes |
| Set and delete project secrets | no | yes |
| Set, list and delete their own member secrets | yes | yes |
| Start a session | yes | yes |
| Fork any session of the project (the fork is the caller's session, with the caller's secrets) | yes | yes |
| Send a message to a session, or push its branch | only the member who started it | only the member who started it |
| Interrupt or restart a session, answer its approvals, archive or delete it, stop its sandbox (a restart with a message: only the member who started it) | only sessions they started | every session |
| List, create and revoke the keys of the project | no | yes |
| Create and archive projects; see and work in every project | no | yes |
| List, create and revoke admin keys | no | yes |
| Apply a deployment (and become its owner) | yes | yes |
| Pause, unpause, run now and archive a deployment | only deployments they own | every deployment |

The installation key can do everything that an admin can do. A refused action is `403 forbidden` with a message that says which role or which member can do it, for example `Only an admin can set project secrets (set your own with --mine); dana is a member of project payments`.

The reason for the message rule: a turn runs with the Bob API key of the member who started the session. Another person's message would spend that member's Bob credits.

## 4. Projects API

| Call | Who | Body | Result |
|---|---|---|---|
| `GET /v1/projects` | any | | `{"projects": [project]}`. An admin gets every project. A project key gets only its own. |
| `POST /v1/projects` | admin | `{"name", "description"?}` | the project. `409 project_exists`. |
| `GET /v1/projects/{name}` | admin, or a key of that project | | the project |
| `POST /v1/projects/{name}/archive` | admin | | the project, `archived: true`. Not allowed for `default` (`409 default_project`). `409 project_busy` while a session of the project is running. An archived project accepts no calls from its keys. Its data stays in the database. |

The project object: `{"name", "description", "archived", "created_at", "members": <number of active project keys>}`. Admin keys are not counted.

A project name has lowercase letters, digits and dashes, 1 to 40 characters, and starts and ends with a letter or a digit. It must not contain two dashes in a row.

## 5. Keys API (members and admins)

All calls need the role `admin`. The project key calls act in the project of the call.

| Call | Body | Result |
|---|---|---|
| `GET /v1/keys` | | `{"keys": [key]}`: the project keys, active keys first |
| `POST /v1/keys` | `{"name", "role"?: "member"}` | the key, with `"token": "bobos_..."`. The token is returned only here, once. `409 key_exists` when an active key of the project has that name. A project key is always a `member`: the role `admin` is `422 invalid_request`, and the message names `bobos admins create`. |
| `DELETE /v1/keys/{id}` | | 204. The key stops working at once. Its sessions and its member secrets stay. `404` for an unknown id. |
| `GET /v1/admins` | | `{"admins": [key]}`: the admin keys, active keys first |
| `POST /v1/admins` | `{"name"}` | the admin key, with its token, once. `409 key_exists` when an active admin key has that name. |
| `DELETE /v1/admins/{id}` | | 204. The admin key stops working at once, also an open event stream. Its sessions, its member secrets and its deployments stay. `404` for an unknown id. |

The key object: `{"id", "name", "role", "prefix": "<first 12 characters of the token>", "created_at", "last_used_at", "revoked_at"}`. A project key has the id `key_<12 hex>` and the role `member`. An admin key has the id `adm_<12 hex>` and the role `admin`.

A key name is the name of the person: 1 to 40 characters of letters, digits, dot, dash and underscore. The names `installation` and `bobos` are reserved. A token is `bobos_` plus 32 random bytes in URL-safe base64.

An admin is the member identity of their calls in every project: the sessions that an admin starts show the admin's id and name, the usage counts them under that name, and an admin's member secrets (`--mine`) belong to the project of the call.

`bobos-admin` gets one command for the first admin when no other admin is at hand: `bobos-admin admin create --name <name>` prints the token once.

## 6. Secrets

| Call | Who | Meaning |
|---|---|---|
| `PUT /v1/secrets/{name}`, `DELETE /v1/secrets/{name}` | `admin` | A project secret |
| `GET /v1/secrets` | any | `{"secrets": [{"name", "updated_at"}]}`: the project secrets |
| `PUT /v1/me/secrets/{name}`, `DELETE /v1/me/secrets/{name}` | any | A member secret of the caller |
| `GET /v1/me/secrets` | any | `{"secrets": [{"name", "updated_at"}]}`: the caller's member secrets |

The name and value rules of `docs/CONTRACTS.md` section 3 apply to both kinds. No call returns a value.

At the start of each turn, the server takes each secret name that the turn needs (`BOB_API_KEY`, the names of the agent and of the environment, and `GIT_TOKEN` and `GIT_USERNAME` for the git proxy). For each name it uses the member secret of the member who started the session, and if there is none, the project secret. A missing `BOB_API_KEY` is `409 missing_bob_api_key`, and the message names both commands: `bobos secrets set BOB_API_KEY --mine` and `bobos secrets set BOB_API_KEY`.

Redaction for a session uses every project secret of its project and every member secret of the member who started it. A fork also uses the member secrets of everyone who started a session along its chain of forks.

## 7. Sessions, agents, environments and usage

- The session object gets `"project"` and `"created_by": {"id", "name"}`.
- `GET /v1/sessions` gets the filter `mine=true`: only the caller's sessions.
- `POST /v1/sessions/{id}/messages` and `/push` from another member are `403 forbidden` with the message `Only <name>, who started this session, can send messages to it: a turn uses that member's Bob API key.`
- The agent id is still the manifest `name`, unique inside a project. The same name can exist in two projects.
- The environment `default` exists in every project.
- `GET /v1/usage` is for the project of the call. It gets `"by_member": [{"member", "sessions", "turns", "cost"}]`, ordered by cost.
- `GET /v1/status` and `GET /v1/sandboxes` count and list only the project of the call. `engine`, `database` and `version` are as before.
- The limit `BOBOS_MAX_SANDBOXES` stays one limit for the installation.

## 8. Storage

`bobos-admin migrate` adds schema version 3. The migration puts every existing row into the project `default` and loses nothing.

| Table | Change |
|---|---|
| `projects` | New: `name` (key), `description`, `archived`, `created_at`. The migration inserts `default`. |
| `api_keys` | New: `id` (key), `project`, `name`, `role`, `token_hash` (unique), `prefix`, `created_at`, `last_used_at`, `revoked_at`. |
| `secrets` | New columns `project` and `owner`. `owner` is an empty string for a project secret and a member id for a member secret. The key is (`project`, `owner`, `name`). |
| `environments` | New column `project`. The key is (`project`, `name`). |
| `sessions` | New columns `project`, `created_by` (member id) and `created_by_name`. Existing sessions get `default`, `installation`, `installation`. |

Schema version 10 adds the admin keys and loses nothing:

| Table | Change |
|---|---|
| `admin_keys` | New: `id` (key), `name`, `token_hash` (unique), `prefix`, `created_at`, `last_used_at`, `revoked_at`. One active key of a name. |
| `api_keys` | Each key with the role `admin` gets the role `member`. It keeps its name, token and project. |

Agents are Agno components, and a component id is unique in the whole installation. The component id of an agent is its name in the project `default` (as today), and `<project>.<name>` in every other project. The API never shows the component id.

An environment image of a project other than `default` is named `<stack>-env-<project>-<name>:<hash>`. Sandbox containers and volumes get the label `io.bobos.project=<project>`.

## 9. The AgentOS routes

The read-only AgentOS routes (`/agents`, `/components`, `/config`, `/info`) show data of every project. They are served only to the installation key and admin keys. A project key gets `404`. `/health`, `/docs`, `/redoc` and `/openapi.json` are as before.

## 10. The CLI

- A server entry in `~/.bobos/config.json` gets an optional `project`. The CLI sends it as `X-Bobos-Project`. `bobos login` calls `GET /v1/me`, shows the project, the role and the member name, and stores the project of a project key. With an admin key, `login` works as with the installation key: it stores a project only when `--project` asks for one.
- `--project <name>` (or the environment variable `BOBOS_PROJECT_NAME`) selects the project for one command. The flag is no longer an alias of `--stack`. The environment variable `BOBOS_PROJECT` keeps its meaning: it is the stack name, for the server and for the CLI.
- New commands:

| Command | Does |
|---|---|
| `bobos whoami` | The server, the project, the role and the member name. |
| `bobos projects list`, `create <name> [--description <text>]`, `archive <name>` | Manage projects (admin). In `list`, `*` marks the project the server works in (`projects use`). |
| `bobos projects use <name>` | Stores the project on the current server entry (admin). With a project key it says that the key belongs to one project. |
| `bobos keys list`, `create <name>`, `revoke <id>` | Manage the member keys of the project (admin). `create` prints the token once, and the `bobos login` command for the new member. |
| `bobos admins list`, `create <name>`, `revoke <id>` | Manage the admin keys (admin). `create` prints the token once, and the `bobos login` command for the new admin. |
| `bobos secrets set <name> --mine`, `secrets list --mine`, `secrets delete <name> --mine` | Member secrets. Without `--mine`, project secrets as today. |
| `bobos sessions list --mine` | Only the caller's sessions. |

- `sessions list` shows who started each session. `status` shows the project.
- `bobos local up` works as today: it stores the installation key, and the user works in `default`.

## 11. The console

- The status bar shows the project and the member name, from `GET /v1/me`.
- **Secrets** has two parts: **My secrets** (member secrets) and **Project secrets**. A member sees the names of the project secrets and cannot change them.
- **Members** is a new page for an `admin`: the keys of the project, **New key** (a name; the key is a member; the token is shown once, with a copy button and the `bobos login` command), and **Revoke**. Admin keys are managed with the CLI or the API.
- The session list has a **Started by** column and a **Mine** filter. A session that another member started shows a notice in place of the message box: `Only <name> can send messages to this session.` The actions that the role does not allow are disabled, with a reason.
- With the installation key or an admin key, the menu has a project list that switches the project of the console. The choice is kept in the browser tab. **Platform** is shown only with these keys.
- A `403` shows its message. It does not sign the user out.

## 12. Not in this version

Sign-in with user accounts or an identity provider. Limits for each project (cost for each month, sessions at the same time, allowed environments). Agents or environments that all projects share. Approval by a role other than the session's starter. Sandboxes of a project on another host. An audit log.
