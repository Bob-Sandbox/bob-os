# The Bob OS pipeline

These GitHub Actions workflows build, test, release and deploy Bob OS. The contract is section 6 of `docs/DISTRIBUTION.md`. The repository and its packages are private, and the workflows never change that.

## Workflows

| Workflow | Runs on | Does |
|---|---|---|
| `ci.yml` | Pull requests, pushes to `main`, by hand | Lint, typecheck, tests and build for `cli` and `console` (Node 22). Unit tests for `server` (with a Postgres 17 service), `runtime` and `sandbox`. The `integration` job builds the sandbox images on the runner's Docker and runs the integration tests with fake Bob. The `required` job sums up the result; make it the required check. |
| `images.yml` | Pushes to `main`, pull requests that touch the images, by hand, and from `release.yml` | Builds `ghcr.io/bob-sandbox/bobos-server` and `ghcr.io/bob-sandbox/bobos-sandbox` for `linux/amd64` and `linux/arm64`, each on a native runner, and joins them into one tag. Tags: `sha-<short>` always, `edge` on `main`, and `<version>`, `<major>.<minor>` and `latest` on a release. It adds OCI labels, provenance and an SBOM, and scans with Trivy: the build fails on a critical finding that has a fix. A pull request builds and scans without pushing. By hand you choose whether to push (from a branch only `sha-<short>` is pushed) and whether to build only amd64. |
| `e2e.yml` | After `images.yml` on `main`, by hand with an image tag, and from `release.yml` | Starts `deploy/compose.yaml` on the runner's Docker with those images and fake Bob, then runs `e2e/api-smoke.sh` and `e2e/run.sh` against it. On failure it keeps the compose logs, the sandbox logs and the engine events as an artifact. |
| `release.yml` | Tags `v*` | Checks that the tag is `v` plus `VERSION`, runs `images.yml` and `e2e.yml` for the tag, and creates a GitHub release with `bobos-deploy-<version>.tar.gz`, `bobos-<version>.tgz` (the CLI), `SHA256SUMS` and generated notes. |
| `deploy.yml` | By hand: a version and a GitHub environment | Copies the release bundle to the host over SSH and runs `.github/scripts/deploy-remote.sh` there: pull, `migrate`, `up -d`, wait for health, `bobos-admin doctor`. If a step fails, it restores the previous version. |

Scripts in `.github/scripts/`:

- `version.sh` prints the content of `VERSION`.
- `build-local-images.sh` builds the sandbox images for the integration tests.
- `pytest_docker_known.py` skips, with the reason, the tests known not to work on Docker. Today that is one test of the optional agno backend: on Docker its sandbox network blocks traffic between containers on the same network.
- `deploy-remote.sh` is the host side of `deploy.yml`.

## Setup (once, by a repository admin)

1. **Required check.** In the branch protection of `main`, require the `required` check of `ci`.
2. **Packages.** After the first push, both packages appear under the organization, and they are private. Check in each package's settings that the repository `Bob-Sandbox/bob-os` has Actions access with the **Write** role. Do not change the visibility.
3. **Environment.** Create a GitHub environment, for example `staging`, with required reviewers. Add these environment secrets:

| Secret | Value |
|---|---|
| `DEPLOY_HOST` | The host name or address |
| `DEPLOY_USER` | The SSH user. It runs Podman and owns the deploy folder |
| `DEPLOY_SSH_KEY` | A private key for this user, used only for deploys |
| `DEPLOY_KNOWN_HOSTS` | The host's line(s) for `known_hosts`, from `ssh-keyscan <host>`. Check the fingerprint out of band. Strict host key checking is on |
| `DEPLOY_PATH` | Optional. The deploy folder on the host (default `~/bobos`) |

4. **The host.** Install Bob OS once by hand, as `deploy/README.md` says. The workflow needs the folder with a `.env` and never writes secrets into it. It changes only the `BOBOS_VERSION` line. The host pulls the images with the job's own token, which works only while the job runs.

The workflows use only `GITHUB_TOKEN`; there are no other secrets.

## Cutting a release

1. On `main`, set `VERSION` to the new version, for example `0.2.0`, and merge that change.
2. Tag the merge commit and push the tag:

   ```sh
   git tag -a v0.2.0 -m "Bob OS 0.2.0"
   git push origin v0.2.0
   ```

3. `release.yml` builds and pushes the images, runs the end-to-end test on them, and then creates the release. If the tag and `VERSION` differ, it stops before building anything.
4. To deploy, run `deploy.yml` with the version and the environment, and approve the run.

## Testing workflow changes

`workflow_dispatch` works only for workflows that exist on the default branch. To try a new workflow from a branch, add the branch to its `on.push.branches` for a while, push, and remove it again before merging. Use the `amd64` choice of `images.yml` while iterating; a full two-platform build takes more Actions minutes.
