# Projects and members

One Bob OS installation can serve several teams. Each team works in its own project. This guide creates a project for a payments team, makes `dana` an admin, gives a key to the member `eve`, and shows who can do what.

You need a running Bob OS, the `bobos` CLI, and an admin key or the installation key. The installation key is the token in the server setting `BOBOS_API_TOKEN`. `bobos local up` and `bobos login` with that token store it for the CLI.

## Projects, admins and members

A **project** is a separate workspace inside an installation. It has its own agents, environments, secrets, sessions and usage. A key of one project cannot see anything of another project.

There are two roles, and each person has their own named key:

- An **admin** has a key of the whole installation. An admin creates and archives projects, creates and revokes keys, sets project secrets, and works in any project.
- A **member** has a key of one project, for example `eve`. A member works only in that project.

There are no user accounts and no passwords. The key is the person.

The **installation key** can do everything an admin can do. The operator uses it to start, for example to create the first admin. The project `default` always exists. With an admin key or the installation key and no project chosen, you work in `default`.

```mermaid
flowchart LR
    I["Installation key"] -->|creates| A["Admin dana"]
    A -->|manages| P["Project payments"]
    A -->|manages| D["Project default"]
    P --> T["Agents, environments, secrets, sessions"]
    P --> K["Key eve (member)"]
```

## Create an admin

With the installation key, create an admin key for `dana`:

```bash
bobos admins create dana
```

The command prints the token once, and the login command for the new admin:

```text
Success: Created admin key adm_9b1e0c4d2a7f for dana. The token is shown only this once:
bobos_...

Give it to dana. They log in with:
  bobos login https://bobos.example.com --name team --token-stdin
```

An admin can also create other admins. Each admin has their own key, so you can revoke one admin alone, and the usage shows who did what. The operator can create the first admin without the API: see [bobos-admin](../operate/admin.md#admin-create---name-name).

## Create a project

As an admin, create the project:

```bash
bobos projects create payments --description "Payments team"
```

```text
Success: Created project payments. Work in it with `bobos projects use payments`.
```

Work in it from now on:

```bash
bobos projects use payments
```

```text
Success: Server "team" now works in the project payments.
```

`bobos projects use` stores the project on the current server entry. To use a project for one command only, add `--project payments`.

## Create a key for each member

Create a key for `eve` in the project:

```bash
bobos keys create eve
```

A project key is always a member. The command prints the token once, and the login command for the new member:

```text
Success: Created key key_9c38a2ac6e3d for eve (member) in the project payments. The token is shown only this once:
bobos_...

Give it to eve. They log in with:
  bobos login https://bobos.example.com --name team-payments --token-stdin
```

Give each token to its person through a secure channel, for example a password manager. Bob OS keeps only a hash of the token, so nobody can show it again. If a token is lost, revoke the key and create a new one.

In the console, the **Members** page creates member keys with **New key**.

## The member logs in

The member installs the CLI and logs in. The CLI asks for the token with a hidden prompt:

```bash
bobos login https://bobos.example.com --name team-payments
```

```text
Success: Logged in to https://bobos.example.com as server "team-payments" (version <version>). Project payments, role member, member eve. It is now the current server.
```

The CLI stores the project of the key, so the member needs no `projects use`. A project key works only in its own project.

An admin logs in the same way. The CLI stores no project for an admin key: the admin works in `default` and chooses another project with `bobos projects use`.

## The member stores their Bob API key

A turn runs with the Bob API key of the person who started the session, so each person pays for their own sessions. The member stores their own key with `--mine`:

```bash
bobos secrets set BOB_API_KEY --mine
```

A secret set with `--mine` is a member secret. Only the sessions that this person starts use it. An admin can instead set one project `BOB_API_KEY` for every member, without `--mine`. When a name exists as both, the member secret wins. See [Secrets](secrets.md#project-secrets-and-member-secrets).

An admin's member secrets belong to one project: an admin who works in two projects stores `--mine` secrets in each.

## The member starts a session

The member starts a session as in [Run sessions](run-sessions.md):

```bash
bobos sessions start hello -m "Say hello"
```

`bobos sessions list` shows every session of the project and who started it. `--mine` shows only your own:

```text
  ID                              AGENT   STATE             BY    TITLE       TURNS   COST    UPDATED
 ─────────────────────────────────────────────────────────────────────────────────────────────────────
  sesn_58e391b2db8745bda2e42146   hello   idle (end_turn)   eve   Say hello   1       $0.00   just now
```

## Who can do what

| Action | `member` | `admin` |
|---|---|---|
| See agents, environments, project secret names, usage and status | yes, in their project | yes, in every project |
| See every session of the project, with its events and result | yes | yes |
| Apply and archive agents | yes | yes |
| Apply, rebuild and archive environments | yes | yes |
| Set and delete project secrets | no | yes |
| Set, list and delete their own member secrets | yes | yes |
| Start a session | yes | yes |
| Send a message to a session, or push its branch | only their own sessions | only their own sessions |
| Interrupt a session, answer its approvals, archive it, stop its sandbox | only their own sessions | every session |
| List, create and revoke the member keys of a project | no | yes |
| Create and archive projects; see every project | no | yes |
| List, create and revoke admin keys | no | yes |

The installation key can do everything that an admin can do.

Only the person who started a session can send it a message, also when the other person is an admin or holds the installation key. A message starts a turn, and the turn would spend the starter's Bob credits. The refusal names the starter:

```text
Error: Only eve, who started this session, can send messages to it: a turn uses that member's Bob API key.
```

## See the cost of each member

`bobos usage` shows the sessions, turns and cost of the project. The `MEMBER` table gives them for each person who started sessions, admins included:

```text
  MEMBER   SESSIONS   TURNS   COST
 ───────────────────────────────────
  eve      1          2       $0.00
```

In the console, the **Cost per member** card of the **Usage** page shows the same.

## Remove a member or an admin

As an admin, list the keys of the project, then revoke the member's key by its id:

```bash
bobos keys list
bobos keys revoke key_9c38a2ac6e3d
```

```text
Success: Revoked key key_9c38a2ac6e3d. Its sessions and member secrets stay.
```

The key stops working at once. An open event stream of that key ends within about 15 seconds. The member's sessions stay readable for the rest of the project. Nobody can send messages to these sessions any more, or push their branches: only the member who started a session can, and that key is gone. Their member secrets stay in the vault, and no other session uses them.

A new key with the same name is a new member. It does not get the old member's sessions or member secrets.

To remove an admin, use `bobos admins list` and `bobos admins revoke <id>`. The admin key stops working at once, in every project.

To close a whole project, archive it as an admin: `bobos projects archive payments`. Every member key of the project stops working. Its data stays in the database. The project `default` cannot be archived.

## Check it works

As eve, show who you are:

```bash
bobos whoami
```

```text
Server:   team-payments · https://bobos.example.com
Project:  payments
Role:     member
Member:   eve
Key:      a key of the project (key_9c38a2ac6e3d)
```

As dana, the same command shows `Role: admin` and `Key: an admin key (adm_9b1e0c4d2a7f)`.

If `Member` shows `installation`, the variable `BOBOS_API_TOKEN` is set in your shell and replaces the stored key. Unset it.

As an admin, `bobos keys list` and `bobos admins list` show a `LAST USED` time for each key that has made a call.

## Next steps

- [Secrets](secrets.md): project secrets, member secrets and redaction.
- [The console](console.md): the Members page and the project list.
- [Security](../security.md#the-installation-key-admin-keys-and-project-keys): what a project separates and what it does not.
- [CLI reference](../reference/cli.md#projects-and-keys): every option of `projects`, `keys` and `admins`.
