# bobos-admin

`bobos-admin` is the operator's tool. It is inside the server image and works on the database and the configuration directly, without the API, so it also works when the server does not start. This page shows each command, then the tasks: upgrade, back up and restore, rotate the vault key, rotate the installation key.

Run the commands in the bundle folder, the one with `compose.yaml` and `.env`.

## How to run it

| Server state | Command |
|---|---|
| Running | `podman compose exec -T server bobos-admin <command>` |
| Stopped or failing | `podman compose run --rm -T migrate bobos-admin <command>` |
| No stack yet (keys only) | `podman run --rm ghcr.io/bob-sandbox/bobos-server:latest bobos-admin <command>` |

On a local stack made by `bobos local up`, run the same commands in the folder that `bobos local path` prints (add `--stack <name>` for a stack other than `bobos`). Compose reads the stack name from the `.env` in that folder.

A failed command prints `bobos-admin: <message>` and exits with code 1.

## Commands

### `doctor`

Checks the configuration, the database and its schema version, that the vault key opens every secret, that the server reaches the engine socket, and that the sandbox image is present with the server's version:

```text
ok    configuration: stack bobos, backend native, sandbox image ghcr.io/bob-sandbox/bobos-sandbox:<version>
ok    database: reachable, schema version 11, 2 projects, 3 active keys, 1 active admin keys
ok    vault: 2 secrets open with BOBOS_VAULT_KEY
ok    engine: podman-remote answers
ok    sandbox image: ghcr.io/bob-sandbox/bobos-sandbox:<version> present, version <version>
```

A failed check starts with `FAIL`. The exit code is 0 only when every check passes.

### `version`

```text
server <version>
schema needed 3
schema in database: 3
```

`schema in database` is `none` for an empty database and `pre-0.2` for a database from before 0.2.

### `health [--timeout <seconds>]`

The container's health check. It asks `/v1/health` of the server in the same container and prints `ok`, with exit code 0, when the server answers with status `ok`. The image and `compose.yaml` run it every 10 seconds, so `podman ps` shows the server as `healthy`.

### `migrate [--wait <seconds>]`

Creates or updates the database schema. It is safe to run again: `schema version 4 (already up to date)`. `--wait` retries while the database does not answer. The bundle's `migrate` service runs it before every server start, so an upgrade migrates the database by itself. Schema version 3 adds [projects and members](../guides/projects-and-members.md): the tables `projects` and `api_keys`, and a project on every secret, environment and session. The migration puts every existing row into the project `default` and loses nothing. Schema version 4 adds the table `deleted_usage`, which keeps the usage of deleted sessions. Schema version 10 adds the table `admin_keys`, and turns each project key with the role `admin` into a `member`: an admin is now a key of the whole installation. Create new admin keys for the people who need them. Schema version 11 lets a deployment have no schedule, and adds to each deployment run the key that started it and its idempotency key ([integrations](../guides/integrations.md)).

### `token create`

Prints a new API token, for example `bobos_<43 characters>`. It does not change the running server: you put the value in `.env`.

### `admin create --name <name>`

Creates an admin key of the installation and prints its token once, on stdout. Use it for the first admin. An admin works in every project, creates projects, and creates the keys of other admins and members. The message goes to stderr:

```text
created admin key adm_9b1e0c4d2a7f named dana; the token is shown only now:
bobos_...
```

Give the token to the admin, who logs in with `bobos login <url>`. An admin who is already logged in creates more admins with `bobos admins create <name>`.

### `vault create-key`

Prints a new vault key. It does not change anything.

### `vault rotate-key --new-key-file <file>`

Encrypts every secret again with a new key, in one transaction. `-` reads the key from stdin. See [Rotate the vault key](#rotate-the-vault-key).

### `backup --out <file>` and `restore --in <file>`

Write and read everything Bob OS keeps in the database: projects, keys, agents, environments, secrets, sessions and events (the Postgres schemas `bobos` and `agno`), in the `pg_dump` custom format. `-` means stdout or stdin. See [Back up and restore](#back-up-and-restore).

`token create`, `admin create` and `vault create-key` are the only commands that print a secret.

## Upgrade

Data is kept. The `migrate` step updates the schema before the new server starts.

1. Back up the database:

   ```bash
   podman compose exec -T server bobos-admin backup --out - > bobos-before-upgrade.dump
   ```

2. Set `BOBOS_VERSION` in `.env` to the new version. Or unpack the new bundle and copy your `.env` into it.
3. Pull the images and start again:

   ```bash
   podman compose -f compose.yaml -f compose.sandboxes.yaml pull
   podman compose -f compose.yaml -f compose.sandboxes.yaml up -d
   podman compose exec -T server bobos-admin doctor
   ```

The server and the sandbox image must have the same version. A turn that runs during the restart is interrupted; its session becomes idle with the reason `error` and continues with the next message.

On a local stack, `bobos local upgrade` does the same: it pulls the images of the CLI's version, runs `migrate` and restarts the server.

## Back up and restore

Back up while the server runs:

```bash
podman compose exec -T server bobos-admin backup --out - > bobos-$(date +%F).dump
```

The secrets in the backup stay encrypted with the vault key. Keep the key apart from the backups. The session workspaces are not in the backup: they live in the volumes `<stack>-sbx-<session>-work` and `-home`.

To restore, stop the server and restore through the `migrate` service:

```bash
podman compose stop server
podman compose run --rm -T migrate bobos-admin restore --in - < bobos-2026-11-14.dump
podman compose run --rm migrate
podman compose start server
```

`restore` prints `restored -; schema version 4`. It replaces the content of both schemas in one transaction; if it fails, the database is unchanged. The second command brings an older backup to the current schema.

## Rotate the vault key

1. Create a new key in a private file:

   ```bash
   podman compose exec -T server bobos-admin vault create-key > new.key
   chmod 600 new.key
   ```

2. Encrypt every secret with it:

   ```bash
   podman compose exec -T server bobos-admin vault rotate-key --new-key-file - < new.key
   ```

   ```text
   re-encrypted 2 secrets
   Now put the new key in BOBOS_VAULT_KEY (or its file) and restart the server.
   ```

3. Put the content of `new.key` in `BOBOS_VAULT_KEY` in `.env`, restart the server, and delete the file:

   ```bash
   podman compose up -d server
   shred -u new.key
   ```

4. Check with `bobos-admin doctor`: the `vault` line shows that every secret opens.

Between steps 2 and 3, the server cannot read the secrets, so no turn starts. Running step 2 again with the same key is safe: `re-encrypted 0 secrets (2 were already under the new key)`.

## Rotate the installation key

The installation key is the token in `BOBOS_API_TOKEN`. The keys of the projects do not depend on it and keep working. To remove one member, revoke their key with `bobos keys revoke`; see [Projects and members](../guides/projects-and-members.md#remove-a-member).

1. Create a token: `podman compose exec -T server bobos-admin token create`.
2. Put it in `BOBOS_API_TOKEN` in `.env`.
3. Restart the server: `podman compose up -d server`.
4. Give the new token to each person who holds the installation key. The old token stops working at once: the CLI shows `Missing or wrong bearer token`. Each of them runs `bobos login <url> --name <name>` again.

On a local stack, run `bobos local up` after step 3. It reads the new token from the stack's `.env` and saves it for the CLI.
