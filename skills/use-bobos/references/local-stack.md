# The local stack

Contents: requirements, first start, the commands, `bobos local up` options, settings that stick, images, upgrade, stop and delete.

`bobos local` runs the Bob OS deployment bundle on this machine with `podman compose` (or `docker compose`). It binds to `127.0.0.1` only. Everything it creates is named `bobos-...` (or after the stack name). `bobos up` and `bobos down` are aliases of `bobos local up` and `bobos local down`. Use `--stack <name>` for a second stack beside the default stack `bobos`.

## Requirements

| Item | Check |
|---|---|
| Node 22 or later | `node --version` |
| Podman (running) or Docker, with compose | `podman info` and `podman compose version`. On macOS, `podman machine start` first. |
| Access to the private images on `ghcr.io` | The user signs in once: `podman login ghcr.io -u <github-user>` with a token that has `read:packages`. |
| A Bob API key | Stored in the vault after the stack runs. |

## First start

```bash
bobos local up
```

It pulls the server and sandbox images (about 1 GB), starts Postgres and the server, waits for health, and saves the server `local` with its token. It becomes the current server when no server is current. Then the user stores the Bob API key in their own terminal:

```bash
bobos secrets set BOB_API_KEY
```

## Commands

| Command | Does |
|---|---|
| `bobos local up` | Writes the stack folder, gets the images, starts the stack, waits for health, adds the server. Safe to run again. |
| `bobos local down` | Stops the stack, its sandboxes and networks. Keeps the data. |
| `bobos local status` | The containers and the server's health. Exit code 1 when the server is not healthy. |
| `bobos local logs [service]` | Logs of the stack or of `postgres`, `migrate` or `server`. `--tail <lines>`. Do not use `--follow` from an agent: it does not return. |
| `bobos local upgrade` | Pulls the images of a version (default: the CLI's version), runs the database migration, restarts the server. Data is kept. |
| `bobos local path` | Prints the stack folder. |

## Options of `bobos local up`

| Option | Effect |
|---|---|
| `--port <port>` | Port on `127.0.0.1`. Default: the stack's port, else 7700. |
| `--version <version>` | Image version. Default: the stack's version, else the CLI's version. |
| `--build` | Build the images from a source checkout (`BOBOS_SOURCE`, default the CLI's repository) instead of pulling. |
| `--pull` | Pull the images again. A stack built from source goes back to the published images. |
| `--fake-bob` / `--no-fake-bob` | Run sessions with a scripted stand-in for Bob that costs nothing (for tests), or switch it off again. |
| `--backend <native\|agno>` | The sandbox backend. `agno` needs `--build`. |
| `--timeout <seconds>` | How long to wait for the server. Default 180. |
| `--dry-run` | Print the files, the `.env` with secret values hidden, and the commands. Changes nothing. |

Settings given to `bobos local up` are kept in the stack's `.env`. A later `bobos local up` or `bobos local upgrade` without a flag keeps the port, the backend and fake Bob as they are. A stack that runs fake Bob keeps it until `--no-fake-bob`.

Images: `bobos local up` pulls only images that are not on the machine. After `--build`, later `bobos local up` calls keep the local images. `bobos local upgrade`, `--pull` and an explicit `--version` go back to the published images.

## Upgrade

Confirm with the user first: the server restarts, and a turn that runs during the restart ends with reason `error`. Show the plan, then run it:

```bash
bobos local upgrade --dry-run
bobos local upgrade
```

`bobos status -o json` then gives the new `version` and the checks (`engine`, `database`).

## Stop and delete

`bobos local down` keeps the database, the checkpoints, the session volumes and the environment images. `bobos local up` starts it again in a few seconds.

`bobos local down --volumes` also deletes all of that: every agent, session and secret of the stack. It cannot be undone. It asks first; without a terminal it needs `--yes`. Run it only after the user confirms that they want to delete all data of that stack.

## Operator tasks

Backups, restore, vault key rotation and installation key rotation use `bobos-admin`, a tool inside the server image. It runs through compose in the folder that `bobos local path` prints, for example `podman compose exec -T server bobos-admin doctor`. These are operator tasks: describe them to the user and let them run the commands.
