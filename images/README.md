# Bob OS images

Bob OS publishes two images. Both are built from this repository, with the repository root as the build context.

| Image | Containerfile | Target | Content |
|---|---|---|---|
| `ghcr.io/bob-sandbox/bobos-server` | `images/server/Containerfile` | (the only stage that is published) | The server, the web console, `bobos-admin`, the Postgres client, `podman-remote` and `docker-cli` |
| `ghcr.io/bob-sandbox/bobos-sandbox` | `images/sandbox/Containerfile` | `native` (the default, last stage) | Bob Shell, the runtime and the native sandbox runner |

The sandbox Containerfile also has the target `agno`: the image for `BOBOS_SANDBOX_BACKEND=agno`, with the Agno patches. It is not published. Both targets build on the stage `base`.

## Build for this machine

```bash
images/sandbox/build.sh                    # bobos-sandbox:<VERSION>
images/server/build.sh                     # bobos-server:<VERSION>
BOBOS_REGISTRY=ghcr.io/bob-sandbox/ BOBOS_TAG=dev images/server/build.sh   # ghcr.io/bob-sandbox/bobos-server:dev
images/server/build.sh my.registry/bobos-server:test                       # any reference
BOBOS_SANDBOX_TARGET=agno images/sandbox/build.sh                          # bobos-sandbox:<VERSION>-agno
BOBOS_AGNO_PATCHES=1 images/server/build.sh                                # bobos-server:<VERSION>-agno
```

The scripts use Podman if it is installed, else Docker (`BOBOS_ENGINE` overrides). They copy only what the Containerfiles need into a temporary context, so no virtualenv or `node_modules` of the checkout is sent to the engine. With `--platform <list>` or `--push` they run `docker buildx build` instead and do not keep a local image.

## Build in CI (`docker buildx`)

CI calls `docker buildx build` on the Containerfiles directly, from a clean checkout:

```bash
VERSION=$(cat VERSION)
COMMON="--platform linux/amd64,linux/arm64 \
  --build-arg BOBOS_VERSION=$VERSION \
  --build-arg VCS_REF=$(git rev-parse --short HEAD) \
  --build-arg BUILD_DATE=$(date -u +%Y-%m-%dT%H:%M:%SZ) \
  --build-arg SOURCE_URL=https://github.com/Bob-Sandbox/bob-os"

docker buildx build $COMMON -f images/server/Containerfile \
  -t ghcr.io/bob-sandbox/bobos-server:$VERSION --push .
docker buildx build $COMMON -f images/sandbox/Containerfile --target native \
  -t ghcr.io/bob-sandbox/bobos-sandbox:$VERSION --push .
```

| Build argument | Required | Meaning |
|---|---|---|
| `BOBOS_VERSION` | yes | Must equal the content of `VERSION`; the build fails otherwise. It becomes the label `org.opencontainers.image.version`, which the server's version guard reads. |
| `VCS_REF` | no | The commit, label `org.opencontainers.image.revision` (default `unknown`). |
| `BUILD_DATE` | no | RFC 3339 time, label `org.opencontainers.image.created` (default `unknown`). |
| `SOURCE_URL` | no | Label `org.opencontainers.image.source` (default `https://github.com/Bob-Sandbox/bob-os`). |
| `BOB_VERSION` | no | Sandbox only: the `@ibm/bob` version (default `2.1.0`). |
| `AGNO_PATCHES` | no | Server only: `1` applies the Agno patches (the agno backend). Default `0`. |

The build context is the repository root. The Containerfiles copy `VERSION`, `runtime/`, `sandbox/`, `server/`, `console/`, `examples/` (the console bundles them as templates) and `images/server/entrypoint.sh` only. A checkout in CI has no virtualenvs or `node_modules`, so no ignore file is needed.

Both files build for `linux/amd64` and `linux/arm64`. Every download goes through `apt`, `pip` or `npm`, or comes from a multi-arch base image, so nothing depends on `TARGETARCH`. The console stage of the server runs on the build platform (`--platform=$BUILDPLATFORM`), because its output is plain files.

## Labels

Each image carries the OCI labels `org.opencontainers.image.source`, `.revision`, `.version`, `.created`, `.title` and `.description`, and `io.bobos.image` (`server`, `sandbox`, `sandbox-agno`) and `io.bobos.version`. The sandbox also carries `io.bobos.bob-version`. An environment image that the server builds on the sandbox image inherits the labels.

## The server image

- **Entrypoint.** With no arguments it runs the server. With arguments it runs them as a command, so `podman run --rm <image> bobos-admin token create` works.
- **Engine.** The server reaches the engine through the socket mounted at `/var/run/docker.sock` (`CONTAINER_HOST` and `DOCKER_HOST` point there). Without `BOBOS_ENGINE`, it uses `podman-remote` if that answers on the socket, else `docker`. On a Docker host `podman-remote` does not answer, so `docker` is used.
- **Environment images.** The server builds an environment image from a generated Containerfile that has only `FROM <sandbox image>` and package installs. The build needs the sandbox image (the engine pulls it when it is missing), not the Bob OS sources.
- **Health check.** The image has a `HEALTHCHECK` on `/v1/health` (Docker format only: Podman builds in OCI format drop it). `deploy/compose.yaml` sets the same check itself.
- **Backup.** `postgresql-client` (version 17, from Debian trixie) is in the image, so `bobos-admin backup` and `restore` use `pg_dump`, `pg_restore` and `psql`.

### Why the server runs as root in its container

The server must open the engine socket, and the socket's owner decides who may:

- **Rootless Podman** (the RHEL setup): the socket belongs to the host user. In a rootless container, root is that host user, and every other container uid maps to a subordinate uid of the host, which the socket refuses. So only root in the container can use it. This root has no more rights than the host user.
- **Rootful Podman and Docker**: the socket belongs to root, or to the `docker` group on Docker hosts. A non-root user would need that group's id, which differs from host to host, so the image cannot fix it.

The sandboxes do not run as root: the sandbox image runs as uid 1000.
