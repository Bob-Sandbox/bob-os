# Configure an environment

This guide creates an environment for Node projects with a restricted network, builds it, and runs a session in it. Every key has a row in the [environment reference](../reference/environment.md).

You need a running Bob OS and the `bobos` CLI (see the [Quickstart](../quickstart.md)).

## What an environment is

An environment is a recipe for a sandbox: the image, extra packages, environment variables, vault secrets, and the hosts the sandbox can reach. A session names one environment when it starts. One environment serves many agents and many repositories, because the repository belongs to the session.

Every installation has the environment `default`: the base sandbox image, unchanged. It has Bob Shell, git, Node 22 and common tools. A session without `--env` uses it.

## Write the environment

Create `node-tools.yaml`:

```yaml
name: node-tools
description: Node tools, restricted network.

packages:
  npm: [prettier]

env:
  CI: "1"

secrets: [NPM_TOKEN]

network:
  mode: restricted
  allow: [registry.npmjs.org]
```

- `packages` lists `apt`, `pip` and `npm` packages. The server builds an image with them on top of the base image.
- `env` sets variables. Values are strings, so quote numbers.
- `secrets` names vault secrets. The sandbox gets them as environment variables. Store `NPM_TOKEN` first with `bobos secrets set NPM_TOKEN`, or remove the line.
- `network.mode: restricted` limits where the sandbox can connect. See [What a restricted network blocks](#what-a-restricted-network-blocks).

## Apply it and wait for the build

Apply the file and wait until the image is built:

```bash
bobos apply node-tools.yaml --yes --wait
```

```text
+ environment node-tools (create)
    warning: network.mode 'restricted': allowed hosts are resolved to IP addresses when each turn starts, and DNS queries stay open; Bob OS adds Bob's own service hosts to the list (only the git proxy reaches the repository host)
Success: Created environment node-tools (building)
· environment node-tools is building (0s)
· environment node-tools is ready
```

The first build of an environment takes a few minutes. Without `--wait`, `apply` returns at once and the build continues on the server.

## Check the status and the build log

List the environments:

```bash
bobos environments list
```

```text
  NAME         STATUS   IMAGE                                     DESCRIPTION
 ─────────────────────────────────────────────────────────────────────────────────────────
  default      ready    ghcr.io/bob-sandbox/bobos-sandbox:<version>   The base sandbox image, unchanged
  node-tools   ready    bobos-env-node-tools:<hash>               Node tools, restricted network.
```

A session can use an environment only when its status is `ready`. When a build fails, `apply --wait` exits with code 1 and prints the end of the build log. `bobos environments get <name>` shows the full status and, after a failure, the build log:

```text
Error: The image of environment docs-broken failed to build.
End of the build log:
...
E: Unable to locate package no-such-package
```

Fix the file and apply it again.

## Use it in a session

Name the environment when you start a session:

```bash
bobos sessions start hello --env node-tools \
    --repo https://github.com/octocat/Hello-World --message "Format the README with prettier"
```

A session keeps the name of its environment. Each turn uses the environment as it is at that moment, so after you change an environment, the next turn of every session that uses it runs on the new image.

## Rebuild the image

Run a rebuild when you want newer package versions. It builds without the build cache:

```bash
bobos environments rebuild node-tools
```

```text
Success: Rebuilding environment node-tools (building). Check it with `bobos environments get node-tools`.
```

An environment without `packages` has nothing to build, and the rebuild is refused.

## What a restricted network blocks

With `restricted`, the sandbox reaches only:

- the addresses that the `allow` hosts have when the turn starts,
- the host of the session's repository,
- Bob's own service hosts, which Bob OS adds for you.

Know these limits:

- **Addresses are resolved when each turn starts.** A host that changes its address during a long turn can become unreachable. A CDN host with many addresses can fail for the same reason.
- **DNS stays open.** Bob can look up any name. A program can send data out through DNS queries.
- **The rules are per address, not per name.** Another site on the same address as an allowed host is reachable too.

In every mode, a sandbox cannot reach other sandboxes, the Bob OS server, the database, the host, or any private address. Secrets are inside the sandbox, so the network rules are the main control on where a secret can go. See [Security](../security.md).

## Use your own base image

Set `image` to start from another image:

```yaml
name: team-base
image: registry.example.com/team/bobos-sandbox-plus:<version>
```

Build that image `FROM ghcr.io/bob-sandbox/bobos-sandbox:<version>` of the same release as the server. The server refuses an image whose version label differs from its own version, with the error `sandbox_version_mismatch`. An image without a version label is allowed.

## Archive an environment

Archive an environment that sessions must not use any more:

```bash
bobos environments archive node-tools
```

A new session with `--env node-tools` is refused, and so is a new message to a session that uses it. The event logs stay readable. `bobos apply node-tools.yaml` brings the environment back.

## Edit in the console

The console's **Environments** page lists the environments with their status. **Create environment** and **Edit** open a form and the same YAML, two views of one environment; a dry run after each edit shows what the apply will do. A failed environment shows its build log there. See [The console](console.md).

## Next steps

- [Environment reference](../reference/environment.md): every key, the statuses and the network rules.
- [Run sessions](run-sessions.md): start sessions, approvals and results.
- [Secrets](secrets.md): store the secrets an environment names.
