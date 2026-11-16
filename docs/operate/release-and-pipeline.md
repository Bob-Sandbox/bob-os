# Release and pipeline

Five GitHub Actions workflows in `.github/workflows/` build, test, release and deploy Bob OS. This page says what each one does, what a repository admin sets up once, and how to cut a release. The repository and its packages are private, and the workflows never change that.

## The workflows

| Workflow | Runs on | Does |
|---|---|---|
| `ci.yml` | Pull requests, every Monday at 06:00 UTC on `main`, by hand. Not for a change that touches only `docs/`, `research/`, top-level Markdown files or `README.md` files. In a pull request, its first job lists the changed files, and each job below runs only when a file it depends on changed; a change to `ci.yml` or `VERSION` runs every job | Lint, type check, tests and build for `cli` and `console` (Node 22). Unit tests for `server` (with a Postgres 17 service), `runtime` and `sandbox`. The `integration` job builds the sandbox images on the runner's Docker and runs the integration tests with fake Bob. The `required` job sums up the result. |
| `images.yml` | Pushes to `main`, pull requests that touch the images, by hand, and from `release.yml` | Builds `ghcr.io/bob-sandbox/bobos-server` and `ghcr.io/bob-sandbox/bobos-sandbox` for `linux/amd64` and `linux/arm64`, each on a native runner, and joins them into one tag. Adds OCI labels, provenance and an SBOM. Scans with Trivy: the build fails on a critical finding that has a fix. A pull request builds and scans `linux/amd64` only, without pushing. |
| `e2e.yml` | After `images.yml` on `main`, by hand with an image tag, and from `release.yml` | Starts `deploy/compose.yaml` on the runner's Docker with those images and fake Bob, then runs `e2e/api-smoke.sh` and `e2e/run.sh` against it. On failure it keeps the compose logs, the sandbox logs and the engine events as an artifact. |
| `release.yml` | Tags `v*` | Checks that the tag is `v` plus the content of `VERSION`, runs `images.yml` and `e2e.yml` for the tag, and creates a GitHub release with `bobos-deploy-<version>.tar.gz`, `bobos-<version>.tgz` (the CLI), `SHA256SUMS` and generated notes. |
| `deploy.yml` | By hand: a version and a GitHub environment | Copies the release bundle to the host over SSH and runs `.github/scripts/deploy-remote.sh` there: pull, `migrate`, `up -d`, wait for health, `bobos-admin doctor`. If a step fails, it restores the previous version. |

`release.yml` and `deploy.yml` have not run yet, because no release exists. Treat the first release and the first deploy as tests.

### Image tags

| Tag | When |
|---|---|
| `sha-<short commit>` | Every pushed build |
| `edge` | Every push to `main` |
| `<version>`, `<major>.<minor>`, `latest` | A release |

By hand, `images.yml` asks whether to push (from a branch only `sha-<short>` is pushed) and whether to build only `amd64`.

### Scripts

| Script | Does |
|---|---|
| `.github/scripts/version.sh` | Prints the content of `VERSION`. |
| `.github/scripts/build-local-images.sh` | Builds the sandbox images for the integration tests. |
| `.github/scripts/pytest_docker_known.py` | Skips, with the reason, the tests known not to work on Docker. Today that is one test of the optional `agno` backend. |
| `.github/scripts/deploy-remote.sh` | The host side of `deploy.yml`. |

## Set up the repository (once)

A repository admin does these steps.

1. **Required check.** In the branch protection of `main`, require the `required` check of `ci`.
2. **Packages.** After the first push, both packages appear under the organization as private packages. In each package's settings, give the repository `Bob-Sandbox/bob-os` Actions access with the **Write** role. Do not change the visibility.
3. **Deploy environment.** Create a GitHub environment, for example `staging`, with required reviewers. Add the secrets in the table below.
4. **The host.** Install Bob OS on the host once by hand, as [Deploy Bob OS on a server](deploy.md) says. `deploy.yml` needs the folder with a `.env`. It changes only the `BOBOS_VERSION` line and never writes secrets into the file. The host pulls the images with the job's own token, which works only while the job runs.

Secrets of the deploy environment:

| Secret | Value |
|---|---|
| `DEPLOY_HOST` | The host name or address. |
| `DEPLOY_USER` | The SSH user. It runs Podman and owns the deploy folder. |
| `DEPLOY_SSH_KEY` | A private key for this user, used only for deploys. |
| `DEPLOY_KNOWN_HOSTS` | The host's lines for `known_hosts`, from `ssh-keyscan <host>`. Check the fingerprint out of band. Strict host key checking is on. |
| `DEPLOY_PATH` | Optional. The deploy folder on the host. Default `~/bobos`. |

The workflows use no other secret than `GITHUB_TOKEN`. No workflow prints a secret. Third-party actions are pinned to a commit.

## Cut a release

1. On `main`, set `VERSION` to the new version, written `<version>` below (for example `1.2.0`), and merge that change. The READMEs and the user docs name no version, so they need no change.
2. Tag the merge commit and push the tag:

   ```bash
   git tag -a v<version> -m "Bob OS <version>"
   git push origin v<version>
   ```

3. `release.yml` builds and pushes the images, runs the end-to-end test on them, and creates the release. If the tag and `VERSION` differ, it stops before it builds anything.
4. To deploy, run `deploy.yml` with the version and the environment, and approve the run.

## Test a change to a workflow

`workflow_dispatch` works only for workflows that exist on the default branch. To try a new workflow from a branch, add the branch to its `on.push.branches` for a while, push, and remove it again before you merge. Use the `amd64` choice of `images.yml` while you iterate: a two-platform build takes more Actions minutes.
