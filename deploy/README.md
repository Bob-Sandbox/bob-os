# Bob OS deployment bundle

This folder runs Bob OS on one host with Podman or Docker: Postgres, a one-time `migrate` step, and the Bob OS server. The server starts a sandbox container for each session turn. Users connect from their own machines with the `bobos` CLI.

The full guide is [Deploy Bob OS on a server](https://github.com/Bob-Sandbox/bob-os/blob/main/docs/operate/deploy.md). Upgrades, backups and key rotation are in [bobos-admin](https://github.com/Bob-Sandbox/bob-os/blob/main/docs/operate/admin.md). The links are absolute because this file also ships in the release bundle.

| File | What it is |
|---|---|
| `compose.yaml` | Postgres, `migrate` and the server |
| `compose.sandboxes.yaml` | Pulls the sandbox image ahead of the first session |
| `.env.example` | Every setting, with a comment for each. Copy it to `.env` |

The five commands, with Podman:

```bash
cp .env.example .env && chmod 600 .env
podman run --rm ghcr.io/bob-sandbox/bobos-server:0.2.0 bobos-admin token create      # BOBOS_API_TOKEN
podman run --rm ghcr.io/bob-sandbox/bobos-server:0.2.0 bobos-admin vault create-key  # BOBOS_VAULT_KEY
podman compose -f compose.yaml -f compose.sandboxes.yaml up -d
podman compose exec -T server bobos-admin doctor
```

Before `up`, also set `POSTGRES_PASSWORD` and `BOBOS_ENGINE_SOCKET` in `.env`, and sign in to the registry with `podman login ghcr.io`.
