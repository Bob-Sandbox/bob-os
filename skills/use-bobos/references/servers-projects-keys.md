# Servers, projects and keys

Contents: which server and project a command uses, logging in, projects, member keys, admin keys, roles, environment variables, the CLI's files.

## Which server a command uses

The CLI picks the server in this order:

1. `BOBOS_API_URL` with `BOBOS_API_TOKEN` in the environment. They win over every other setting. `BOBOS_API_TOKEN` alone replaces the token of the chosen server.
2. `--server <name>`, or `BOBOS_SERVER`.
3. `--stack <name>`: the server `local-<name>` of a local stack.
4. The current server, set by `bobos servers use <name>`.

The project of a command is `--project <name>`, else `BOBOS_PROJECT_NAME`, else the project stored on the server entry, else `default`. Only an admin key or the installation key can choose a project. A project key always works in its own project; naming another one fails with `This key belongs to project '<project>', not '<other>'`.

Global options go after the command: `bobos sessions list --server team --project payments`.

## Servers

| Command | Does |
|---|---|
| `bobos login <url>` | Checks the URL and the token, saves the server, and makes it current. The token comes from a hidden prompt, or from stdin with `--token-stdin`. `--name <name>` names the entry (default: from the host name). Plain `http` to another host is refused unless `--insecure`. It stores the project of a project key; for an admin key it stores a project only with `--project`. |
| `bobos whoami` | Server, project, role, member name, and whether the token is the installation key, an admin key or a project key. |
| `bobos logout [name]` | Removes the token of a server. The entry stays. |
| `bobos servers list` | The servers, `*` on the current one, and whether each is logged in. Never the token. |
| `bobos servers use <name>` | Makes a server current. |
| `bobos servers remove <name>` | Forgets a server. A local stack keeps running. |

`bobos local up` adds its own server (`local`, or `local-<stack>`) with its token, so a local stack needs no login.

`bobos login` reads a secret. The user runs it in their own terminal. Do not pipe a token into it yourself.

## Projects (admin)

| Command | Does |
|---|---|
| `bobos projects list` | The projects and their number of active member keys. A project key sees only its own. |
| `bobos projects create <name>` | Creates a project. `--description <text>`. A name has lowercase letters, digits and single dashes, 1 to 40 characters. |
| `bobos projects use <name>` | Stores the project on the current server entry. An archived project is refused. |
| `bobos projects archive <name>` | Archives a project. Every key of it stops at once; its data stays. `default` cannot be archived. Asks first; without a terminal it needs `--yes`. |

## Member keys (admin)

| Command | Does |
|---|---|
| `bobos keys list` | The keys of the project, active first, with `LAST USED`. |
| `bobos keys create <name>` | Creates a member key of the project. Prints the token once, with the `bobos login` command for the member. A project key is always a member. |
| `bobos keys revoke <id>` | Revokes a key by its id (`key_...`). It stops at once. Its sessions and member secrets stay. Asks first; without a terminal it needs `--yes`. |

`bobos keys create` prints a secret token on stdout. Let the user run it, and tell them to pass the token through a secure channel, such as a password manager. Bob OS keeps only a hash: a lost token cannot be shown again. Revoke the key and create a new one.

A new key with the same name is a new member. It does not get the old member's sessions or secrets. After a revoke, nobody can send messages to that member's sessions or push their branches.

## Admin keys (admin)

An admin is a key of the whole installation. It works in every project, with `--project` or `bobos projects use`.

| Command | Does |
|---|---|
| `bobos admins list` | The admin keys, active first, with `LAST USED`. |
| `bobos admins create <name>` | Creates an admin key. Prints the token once, with the `bobos login` command for the admin. |
| `bobos admins revoke <id>` | Revokes an admin key by its id (`adm_...`). It stops at once, in every project. Asks first; without a terminal it needs `--yes`. |

`bobos admins create` prints a secret token, as `bobos keys create` does: let the user run it. The operator creates the first admin with `bobos-admin admin create --name <name>`.

## Roles

| Action | `member` | `admin` |
|---|---|---|
| See agents, environments, project secret names, usage, status | in their project | in every project |
| See every session with its events and result | yes | yes |
| Apply and archive agents | yes | yes |
| Apply, rebuild and archive environments | yes | yes |
| Set and delete project secrets | no | yes |
| Set, list and delete their own member secrets (`--mine`) | yes | yes |
| Start a session | yes | yes |
| Send a message to a session, push its branch | own sessions | own sessions |
| Interrupt, answer approvals, archive, stop the sandbox | own sessions | every session |
| List, create and revoke keys | no | yes |
| Create and archive projects; see every project | no | yes |

The installation key can do everything an admin can do. A refused action says `Only an admin can <action>; <name> is a member of project <project>` (HTTP 403, code `forbidden`).

## Environment variables

| Variable | Meaning |
|---|---|
| `BOBOS_HOME` | The CLI's folder. Default `~/.bobos`. |
| `BOBOS_API_URL`, `BOBOS_API_TOKEN` | Use this server and token. |
| `BOBOS_SERVER` | The same as `--server`. |
| `BOBOS_STACK` | The same as `--stack`. |
| `BOBOS_PROJECT_NAME` | The same as `--project`. |
| `BOBOS_ENGINE` | `podman` or `docker`, for the local stack. |
| `BOBOS_SOURCE` | The source checkout for `bobos local up --build`. |
| `NO_COLOR`, `COLUMNS` | No colors; the table width. |

## Files (do not read them)

| Path | Content |
|---|---|
| `~/.bobos/config.json` | The servers with their tokens (mode 0600). |
| `~/.bobos/local/<stack>/.env` | The stack's API token, vault key and database password (mode 0600). Deleting it makes the stored secrets unreadable. |

Use `bobos servers list` and `bobos whoami` instead of reading these files.
