# Deploy Bob OS

This folder is the Bob OS deployment bundle. It runs Bob OS on one host with Podman or Docker: a Postgres database, a one-shot `migrate` step, and the Bob OS server. The server starts a sandbox container for each session turn. Users then connect from their own machines with the `bobos` CLI. The `bobos` CLI is not needed on the host.

| File | What it is |
|---|---|
| `compose.yaml` | Postgres, `migrate` and the server |
| `compose.sandboxes.yaml` | Pulls the sandbox image ahead of the first session |
| `.env.example` | Every setting, with a comment for each. Copy it to `.env` |

Contents: [Deploy on RHEL 9 with Podman](#deploy-on-rhel-9-with-podman) · [Docker](#docker) · [Connect a user](#connect-a-user) · [Start at boot](#start-at-boot) · [TLS with a reverse proxy](#tls-with-a-reverse-proxy) · [Upgrade](#upgrade) · [Back up and restore](#back-up-and-restore) · [Rotate the vault key](#rotate-the-vault-key) · [Check the installation](#check-the-installation) · [Remove](#remove) · [Troubleshooting](#troubleshooting)

## Deploy on RHEL 9 with Podman

These steps run Bob OS as a normal user with rootless Podman. Run every command as that user, not as root, unless the step says `sudo`.

**1. Install Podman and a compose provider.**

```bash
sudo dnf install -y podman podman-compose
podman --version          # 4.9 or later
podman compose version    # podman-compose, or docker-compose if it is installed
```

`podman compose` runs whichever provider is installed. Both work with this bundle.

**2. Start the Podman socket for your user.** The server uses it to start sandboxes.

```bash
systemctl --user enable --now podman.socket
ls -l /run/user/$(id -u)/podman/podman.sock
```

**3. Let your user's services run without a login session.** Without this, systemd stops your containers when you log out.

```bash
sudo loginctl enable-linger $USER
```

**4. Log in to the registry.** The images are private for now. Use a GitHub token with the `read:packages` scope.

```bash
podman login ghcr.io -u <github user>
```

**5. Unpack the bundle and create `.env`.**

```bash
tar xzf bobos-deploy-0.2.0.tar.gz && cd bobos-deploy-0.2.0
cp .env.example .env && chmod 600 .env
```

**6. Create the secrets.** Each command prints one value. Put it in `.env`.

```bash
podman run --rm ghcr.io/bob-sandbox/bobos-server:0.2.0 bobos-admin token create      # BOBOS_API_TOKEN
podman run --rm ghcr.io/bob-sandbox/bobos-server:0.2.0 bobos-admin vault create-key  # BOBOS_VAULT_KEY
openssl rand -base64 24                                                               # POSTGRES_PASSWORD
```

Keep a copy of `BOBOS_VAULT_KEY` in a safe place. Without it, the stored secrets cannot be read, also not from a backup.

**7. Set the socket path in `.env`.**

```bash
echo "BOBOS_ENGINE_SOCKET=/run/user/$(id -u)/podman/podman.sock"
```

Put that line in `.env` (it replaces the example value). Leave `BOBOS_SERVER_IMAGE` and `BOBOS_SANDBOX_IMAGE` as they are: they follow `BOBOS_VERSION`. Change them only for a mirror registry.

**8. Start Bob OS.**

```bash
podman compose -f compose.yaml -f compose.sandboxes.yaml up -d
podman compose ps                                   # postgres and server healthy, migrate exited (0)
curl -s http://127.0.0.1:7700/v1/health
```

The first start pulls the images, which can take a few minutes. `compose.sandboxes.yaml` pulls the sandbox image (about 1.5 GB) now, so that the first session does not wait for it.

**9. Check it.**

```bash
podman compose exec -T server bobos-admin doctor
```

Every line must start with `ok`. Then connect a user (below).

### SELinux

RHEL runs SELinux in enforcing mode. A container cannot open a host socket with its normal SELinux label, so `compose.yaml` runs the server with `security_opt: label=disable`. Only the server container gets this. Postgres and the sandboxes keep their labels. If you mount other host files into the server (for example the `_FILE` secrets), add `:z` to those volume entries, or put them under a path that the server reads anyway. Do not use `:z` or `:Z` on the socket: relabelling `/run/user/<uid>/podman/podman.sock` breaks Podman itself.

## Docker

The bundle works the same way with Docker:

```bash
cp .env.example .env && chmod 600 .env       # BOBOS_ENGINE_SOCKET=/var/run/docker.sock
docker run --rm ghcr.io/bob-sandbox/bobos-server:0.2.0 bobos-admin token create
docker run --rm ghcr.io/bob-sandbox/bobos-server:0.2.0 bobos-admin vault create-key
docker compose -f compose.yaml -f compose.sandboxes.yaml up -d
```

The server finds out by itself whether the socket is Podman's or Docker's. Docker restarts the containers at boot (`restart: unless-stopped`) when the Docker service is enabled.

## Connect a user

The API listens on `127.0.0.1:7700` of the host by default. For other machines, put a reverse proxy with TLS in front (below), or set `BOBOS_BIND=0.0.0.0` in `.env` on a trusted network only.

Give the user the server URL and the API token (`BOBOS_API_TOKEN`). On their machine:

```bash
npm install -g bobos-0.2.0.tgz                       # the CLI package of the release
bobos login https://bobos.example.com --name prod    # asks for the token
bobos status
bobos secrets set BOB_API_KEY                        # once: the Bob API key that sessions use
```

`bobos login ... --token-stdin` reads the token from standard input, for scripts. The web console is at `<url>/console/`. `bobos console` opens it with the token.

## Start at boot

With `loginctl enable-linger` (step 3), your user's systemd instance starts at boot. Rootless Podman does not restart containers by itself at boot, even with `restart: unless-stopped`. Two ways:

- **A systemd unit for the stack.** Create `~/.config/systemd/user/bobos.service`:

  ```ini
  [Unit]
  Description=Bob OS
  Wants=network-online.target podman.socket
  After=network-online.target podman.socket

  [Service]
  Type=oneshot
  RemainAfterExit=yes
  WorkingDirectory=%h/bobos-deploy-0.2.0
  ExecStart=/usr/bin/podman compose -f compose.yaml -f compose.sandboxes.yaml up -d
  ExecStop=/usr/bin/podman compose -f compose.yaml -f compose.sandboxes.yaml stop

  [Install]
  WantedBy=default.target
  ```

  Then `systemctl --user daemon-reload && systemctl --user enable bobos.service`.

- **Quadlet.** Podman 4.4 and later can run containers from `.container` files in `~/.config/containers/systemd/`. You can write one each for Postgres, migrate (`Type=oneshot`) and the server, with the same images, volumes, environment and socket mount as `compose.yaml`. The compose file stays the reference. This bundle does not ship Quadlet files yet.

## TLS with a reverse proxy

TLS is not part of the bundle. Keep `BOBOS_BIND=127.0.0.1` and put a proxy on the same host in front. The event stream (`/v1/sessions/{id}/events/stream`) is server-sent events, so the proxy must not buffer it and must allow long reads.

Caddy (gets a certificate by itself):

```
bobos.example.com {
    reverse_proxy 127.0.0.1:7700 {
        flush_interval -1
    }
}
```

nginx:

```nginx
server {
    listen 443 ssl;
    server_name bobos.example.com;
    ssl_certificate     /etc/pki/tls/certs/bobos.crt;
    ssl_certificate_key /etc/pki/tls/private/bobos.key;
    client_max_body_size 10m;
    location / {
        proxy_pass http://127.0.0.1:7700;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_http_version 1.1;
        proxy_buffering off;
        proxy_read_timeout 1h;
    }
}
```

On RHEL, let nginx connect to the local port: `sudo setsebool -P httpd_can_network_connect 1`.

## Upgrade

Data is kept. The `migrate` step updates the database schema before the new server starts.

```bash
podman compose exec -T server bobos-admin backup --out - > bobos-before-upgrade.dump   # recommended
# set BOBOS_VERSION in .env to the new version (or unpack the new bundle and copy .env into it)
podman compose -f compose.yaml -f compose.sandboxes.yaml pull
podman compose -f compose.yaml -f compose.sandboxes.yaml up -d
podman compose exec -T server bobos-admin doctor
```

The server and the sandbox image must have the same version. The server refuses another one (`BOBOS_ALLOW_VERSION_MISMATCH=1` allows it). Running sessions are interrupted by the restart. They become idle with reason `error` and continue with the next message.

## Back up and restore

`bobos-admin backup` writes everything that Bob OS keeps in the database (the schemas `bobos` and `agno`: agents, environments, secrets, sessions and events) into one file in the `pg_dump` custom format. The secrets stay encrypted with the vault key. Keep the key apart from the backups.

```bash
podman compose exec -T server bobos-admin backup --out - > bobos-$(date +%F).dump
```

The session workspaces are not in the backup. They live in the volumes `<stack>-sbx-<session>-work` and `-home`.

To restore, stop the server and restore through the `migrate` service. The restore replaces the content of both schemas in one transaction. If it fails, the database is unchanged.

```bash
podman compose stop server
podman compose run --rm -T migrate bobos-admin restore --in - < bobos-2026-11-14.dump
podman compose run --rm migrate          # brings an older backup to the current schema
podman compose start server
```

## Rotate the vault key

`rotate-key` encrypts every secret again with a new key, in one transaction. If any secret cannot be read, nothing changes.

```bash
podman run --rm ghcr.io/bob-sandbox/bobos-server:0.2.0 bobos-admin vault create-key > new.key
chmod 600 new.key
podman compose exec -T server bobos-admin vault rotate-key --new-key-file - < new.key
# put the content of new.key in BOBOS_VAULT_KEY in .env, then:
podman compose up -d server
shred -u new.key
```

Until the server restarts with the new key, it cannot read the secrets, so sessions do not start. Running `rotate-key` again with the same new key is safe.

## Check the installation

```bash
podman compose exec -T server bobos-admin doctor     # exit code 0 only if every check passes
podman compose exec -T server bobos-admin version    # server version and schema version
podman compose logs --tail 50 server
```

`doctor` checks the configuration, the database and its schema version, that the vault key opens every secret, that the server reaches the engine socket, and that the sandbox image is present and has the server's version. When the server does not start, run the first checks through `migrate`: `podman compose run --rm migrate bobos-admin version`.

## Remove

```bash
podman compose -f compose.yaml -f compose.sandboxes.yaml down     # stops and removes the containers; keeps the data
```

To delete all data as well, also remove the volumes, the sandbox volumes and the environment images of the stack (`bobos` here):

```bash
podman compose -f compose.yaml -f compose.sandboxes.yaml down --volumes
podman ps -a --filter name=^bobos-sbx- -q | xargs -r podman rm -f
podman volume ls --filter name=^bobos-sbx- -q | xargs -r podman volume rm
podman network ls --filter name=^bobos-sbx- -q | xargs -r podman network rm
podman images --format '{{.Repository}}:{{.Tag}}' | grep -E '^(localhost/)?bobos-env-' | xargs -r podman rmi
```

## Troubleshooting

| What you see | What to do |
|---|---|
| The server exits with "Fix these settings" | A required value in `.env` is empty or wrong. The message names each one. |
| The server exits with "Run `bobos-admin migrate`" | The `migrate` step did not run or failed: `podman compose logs migrate`. |
| `doctor`: engine `FAIL` | `BOBOS_ENGINE_SOCKET` is wrong, the socket is not running (`systemctl --user status podman.socket`), or SELinux blocks it (check that `label=disable` is in effect). |
| A session fails with `sandbox_version_mismatch` | The sandbox image has another version than the server. Set `BOBOS_SANDBOX_IMAGE` to the image of the same release. |
| A session fails with `vault_key_mismatch` | `BOBOS_VAULT_KEY` is not the key that encrypted the secrets. |
| Containers do not come back after a reboot | Rootless Podman: enable linger and the unit in [Start at boot](#start-at-boot). |
