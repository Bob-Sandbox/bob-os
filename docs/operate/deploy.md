# Deploy Bob OS on a server

This guide deploys Bob OS on one Linux server for a team: RHEL 9 with rootless Podman. At the end, the server runs Postgres and the Bob OS server, a user on another machine connects with `bobos login`, and `bobos-admin doctor` passes. The `bobos` CLI is not needed on the server.

We do this in two parts. First the smallest setup that works, reachable only from the server itself. Then the hardening: TLS, start at boot and the firewall. The [Overview](../overview.md) explains the terms session, sandbox and vault.

## What you need

| Item | Check |
|---|---|
| RHEL 9 (or another Linux with systemd) | `cat /etc/redhat-release` |
| A normal user that will run Bob OS, with `sudo` | `id` |
| Podman 4.9 or later and a compose provider | `podman --version`, `podman compose version` |
| The GitHub CLI, signed in, with access to the `Bob-Sandbox/bob-os` releases | `gh release list --repo Bob-Sandbox/bob-os` lists the releases |
| A GitHub token with the `read:packages` scope, for the private images | A classic token from GitHub's **Settings > Developer settings > Personal access tokens**, of an account in the `Bob-Sandbox` organization. |
| About 10 GB of free disk for images, the database and session volumes | `df -h ~` |

Install Podman and a compose provider if they are missing:

```bash
sudo dnf install -y podman podman-compose
```

`podman compose` runs the installed provider, `podman-compose` here, and may print a line that names it.

Run every command below as the Bob OS user, not as root, unless it starts with `sudo`.

## Part 1: the smallest working setup

### Start the Podman socket

The server starts a sandbox container for each session turn through the Podman socket of your user:

```bash
systemctl --user enable --now podman.socket
ls -l /run/user/$(id -u)/podman/podman.sock
```

The `ls` command shows the socket file.

### Keep your containers running after you log out

Without this, systemd stops your user's containers when you log out:

```bash
sudo loginctl enable-linger $USER
```

### Sign in to the registry

The images are private. Sign in with your GitHub user name, and paste the token as the password:

```bash
podman login ghcr.io -u <your-github-user>
```

### Get the bundle

Download the deployment bundle of the latest release and unpack it:

```bash
gh release download --repo Bob-Sandbox/bob-os --pattern 'bobos-deploy-*.tar.gz'
tar xzf bobos-deploy-*.tar.gz && cd bobos-deploy-*/
```

The folder is named after the version, for example `bobos-deploy-<version>`. It holds `compose.yaml` (Postgres, a one-time `migrate` step and the server), `compose.sandboxes.yaml` (pulls the sandbox image ahead of the first session), `.env.example` and `README.md`.

### Create `.env`

Copy the example and make it private:

```bash
cp .env.example .env && chmod 600 .env
```

Create the three secrets. Each command prints one value:

```bash
podman run --rm ghcr.io/bob-sandbox/bobos-server:latest bobos-admin token create
podman run --rm ghcr.io/bob-sandbox/bobos-server:latest bobos-admin vault create-key
openssl rand -base64 24
```

Put them in `.env`. Any random string works as the database password:

```bash
BOBOS_API_TOKEN=<output of token create>
BOBOS_VAULT_KEY=<output of vault create-key>
POSTGRES_PASSWORD=<output of openssl>
```

Set the socket path of your user:

```bash
sed -i "s#^BOBOS_ENGINE_SOCKET=.*#BOBOS_ENGINE_SOCKET=/run/user/$(id -u)/podman/podman.sock#" .env
```

Leave the other lines as they are: `BOBOS_VERSION` selects both images, the version of the bundle, and `BOBOS_BIND=127.0.0.1` with `BOBOS_PORT=7700` keeps the API on the server itself. Every setting is explained by a comment in `.env.example`.

> **Warning:** Keep a copy of `BOBOS_VAULT_KEY` in a safe place, apart from the server. Without it, the stored secrets cannot be read, also not from a backup.

### Start Bob OS

```bash
podman compose -f compose.yaml -f compose.sandboxes.yaml up -d
```

The first start pulls the images, which takes a few minutes. Postgres starts, `migrate` prepares the database and exits, then the server starts.

### Check it works

The server answers on `127.0.0.1:7700`:

```bash
curl -s http://127.0.0.1:7700/v1/health
```

```json
{"status":"ok","version":"<version>","sandbox_image":"ghcr.io/bob-sandbox/bobos-sandbox:<version>","engine":"ok","database":"ok",...}
```

Run the full check:

```bash
podman compose exec -T server bobos-admin doctor
```

```text
ok    configuration: stack bobos, backend native, sandbox image ghcr.io/bob-sandbox/bobos-sandbox:<version>
ok    database: reachable, schema version 2
ok    vault: 0 secrets open with BOBOS_VAULT_KEY
ok    engine: podman-remote answers
ok    sandbox image: ghcr.io/bob-sandbox/bobos-sandbox:<version> present, version <version>
```

Every line starts with `ok`, and the exit code is 0. `<version>` is the version of the bundle, and the numbers depend on your installation.

Back up the database from now on; see [bobos-admin](admin.md#back-up-and-restore).

### Give a user access

A user needs the server's URL and a token. The token in `BOBOS_API_TOKEN` of `.env` is the installation key: it can do everything an admin can do. Keep it for the operators. Give each admin their own admin key, made with `bobos admins create` (or `bobos-admin admin create` for the first one). Give each other person a key of their team's project, made with `bobos keys create`; see [Projects and members](../guides/projects-and-members.md). Give a token through a secure channel. On their own machine, with Node 22 or later, the user installs the CLI from the release, logs in, and stores their own Bob API key, which their sessions use:

```bash
gh release download --repo Bob-Sandbox/bob-os --pattern 'bobos-*.tgz'
npm install -g ./bobos-*.tgz
bobos login https://bobos.example.com --name team
bobos secrets set BOB_API_KEY --mine
```

`bobos login` asks for the token with a hidden prompt, checks it, and makes the server current. `--token-stdin` reads it from stdin instead. `bobos console` opens the web console at `<url>/console/`.

Until you finish Part 2, the API listens only on `127.0.0.1` of the server. To test before that, install the CLI on the server too and run `bobos login http://127.0.0.1:7700`.

Everyone with a key of a project sees every agent, session and secret name of that project. To remove one person, revoke their key with `bobos keys revoke`, or `bobos admins revoke` for an admin. To change the installation key, see [bobos-admin](admin.md#rotate-the-installation-key).

## Part 2: hardening

Read [Security](../security.md) first. It says what the sandbox isolates and what it does not.

### Rootless or rootful engine

The server holds the engine socket. A process that takes over the server container controls the engine with the rights that the engine has. Check which case you have:

```bash
podman info --format '{{.Host.Security.Rootless}}'
```

| Output | What holds |
|---|---|
| `true` (rootless Podman, as in this guide) | The engine has the rights of the Bob OS user, no more. |
| `false` (rootful Podman, Docker, and some `podman machine` setups) | The engine runs as root: a process that takes over the server container controls the host as root. |

`bobos-admin doctor` prints a `WARN  engine mode` line when the engine is rootful; the check still passes. On a server, use rootless Podman as Part 1 does.

### Block the server's own addresses

A sandbox never reaches private addresses, but in `open` mode it reaches every public one, also a public or VPN address of the server itself, where another service may listen. Put those addresses, and internal networks that are not in a private range, in `.env`:

```bash
BOBOS_EGRESS_BLOCK=203.0.113.10,9.0.0.0/8
```

The list holds IPv4 addresses or CIDRs, comma separated. It applies to every sandbox in both network modes, and the sandbox checks before each turn that these addresses are dropped. Restart the server after a change. `bobos local up` fills this setting on a workstation by itself.

### TLS with a reverse proxy

TLS is not part of the bundle. Keep `BOBOS_BIND=127.0.0.1` in `.env`, and put a proxy on the same host in front. `bobos.example.com` below is the name users give to `bobos login`; replace it with yours. The server needs no setting for its public name. The event stream (`/v1/sessions/{id}/events/stream`) uses server-sent events, so the proxy must not buffer it and must allow long reads.

Caddy gets a certificate by itself. Put this in `/etc/caddy/Caddyfile`:

```text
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

On RHEL, let nginx connect to the local port:

```bash
sudo setsebool -P httpd_can_network_connect 1
```

Install the proxy first: nginx is in the RHEL repositories (`sudo dnf install -y nginx`); Caddy comes from its own package repository. Enable the proxy at boot (`sudo systemctl enable --now caddy` or `nginx`), then check from another machine:

```bash
curl -s https://bobos.example.com/v1/health
```

### Start at boot

Rootless Podman does not start containers at boot by itself, even with `restart: unless-stopped`. Create a user unit, `~/.config/systemd/user/bobos.service`:

```ini
[Unit]
Description=Bob OS
Wants=network-online.target podman.socket
After=network-online.target podman.socket

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=%h/bobos-deploy-<version>
ExecStart=/usr/bin/podman compose -f compose.yaml -f compose.sandboxes.yaml up -d
ExecStop=/usr/bin/podman compose -f compose.yaml -f compose.sandboxes.yaml stop

[Install]
WantedBy=default.target
```

`WorkingDirectory` must be the folder where you unpacked the bundle: replace `<version>` with the version in its name, for example by `ls -d ~/bobos-deploy-*`. Starting the unit while the stack runs changes nothing. Enable the unit and test it without a reboot:

```bash
systemctl --user daemon-reload && systemctl --user enable bobos.service
systemctl --user start bobos.service && systemctl --user status bobos.service
```

With linger on, your user's systemd starts at boot and runs the unit.

### Firewall

Open only the proxy's ports. The API port stays on `127.0.0.1`. Caddy also needs port 80 to get its certificate:

```bash
sudo firewall-cmd --permanent --add-service=https --add-service=http
sudo firewall-cmd --reload
```

Do not set `BOBOS_BIND=0.0.0.0` on an untrusted network: the API token would cross the network in plain text.

### SELinux

`compose.yaml` runs every container with `no-new-privileges` and without capabilities (Postgres keeps CHOWN, SETUID, SETGID, FOWNER and DAC_OVERRIDE for its entrypoint), with memory and process limits (`BOBOS_SERVER_MEMORY`, `BOBOS_POSTGRES_MEMORY` and the `_PIDS` settings in `.env.example`), and the server with a read-only root file system. It runs the server container with `security_opt: label=disable`, because a container with a normal SELinux label cannot open the host's Podman socket. Only the server gets this. If you mount more host files into the server, for example a file for `BOBOS_API_TOKEN_FILE` in place of the token in `.env`, add `:z` to those volume entries. Never relabel the socket itself with `:z` or `:Z`: that breaks Podman.

## Docker

The bundle works the same with Docker. Set `BOBOS_ENGINE_SOCKET=/var/run/docker.sock` in `.env`, and use `docker` in place of `podman`:

```bash
docker run --rm ghcr.io/bob-sandbox/bobos-server:latest bobos-admin token create
docker compose -f compose.yaml -f compose.sandboxes.yaml up -d
```

The server finds out by itself whether the socket is Podman's or Docker's. Docker runs as root unless you set up rootless Docker; see [Rootless or rootful engine](#rootless-or-rootful-engine). Docker starts the containers at boot when the Docker service is enabled.

## Remove Bob OS

Stop and remove the containers. The data is kept:

```bash
podman compose -f compose.yaml -f compose.sandboxes.yaml down
```

To delete all data as well, remove the volumes, the session volumes and the environment images of the stack (`bobos` here):

```bash
podman compose -f compose.yaml -f compose.sandboxes.yaml down --volumes
podman ps -a --filter name=^bobos-sbx- -q | xargs -r podman rm -f
podman volume ls --filter name=^bobos-sbx- -q | xargs -r podman volume rm
podman network ls --filter name=^bobos-sbx- -q | xargs -r podman network rm
podman images --format '{{.Repository}}:{{.Tag}}' | grep -E '^(localhost/)?bobos-env-' | xargs -r podman rmi
```

## Next steps

- [bobos-admin](admin.md): upgrade, back up and restore, rotate the vault key and the installation key.
- [Troubleshooting](../troubleshooting.md): the error messages and their fixes.
- [Release and pipeline](release-and-pipeline.md): deploy a release with the `deploy.yml` workflow.
