# Environment reference

An environment is a YAML file that says what a session's sandbox contains and what it can reach. For a step-by-step guide, see [Configure an environment](../guides/configure-an-environment.md).

## Keys

Any other key is refused: `unknown environment key: '<key>'` (HTTP 422, code `unknown_key`).

| Key | Type | Default | Rules |
|---|---|---|---|
| `name` | string | required | Lowercase letters, digits and dashes, 1 to 63 characters. `default` is the built-in environment. |
| `description` | string | `""` | Any text. |
| `image` | string | the server's sandbox image | The base image, as `registry/name:tag` or with `@sha256:<digest>`, at most 255 characters. Not allowed for `default`. When the server sets `BOBOS_ENV_REGISTRIES`, the registry must be one of those hosts (an image without a registry host is from `docker.io`). |
| `packages.apt` | list of strings | `[]` | Debian packages, installed with `apt-get install --no-install-recommends`. |
| `packages.pip` | list of strings | `[]` | Python packages, installed with `pip install`. |
| `packages.npm` | list of strings | `[]` | Node packages, installed with `npm install -g`. |
| `env` | mapping | `{}` | Variable name to a string value. Names match `[A-Za-z_][A-Za-z0-9_]*`, and must not start with `BOBOS_` or `LD_` or be `BOB_API_KEY`. Values must be strings: quote numbers, for example `CI: "1"`. |
| `secrets` | list of strings | `[]` | Vault secret names that the sandbox gets as environment variables. Names match `[A-Z][A-Z0-9_]*`. |
| `network.mode` | string | `open` | `open` or `restricted`. |
| `network.allow` | list of strings | `[]` | Host names or public IPv4 CIDRs, each open on TCP ports 80 and 443; `host:port` or `cidr:port` opens that one TCP port instead. Used only with `restricted`. |

A package name is 1 to 200 characters of letters, digits and `@ . _ + : / = < > ~ ^ ! * -`, and starts with a letter, a digit or `@`. A version spec such as `pytest==8.3.0` is allowed. Packages come from the package index only: a URL (`https://...`), a repository (`git+...`, `github:user/repo`, `user/repo` for npm) or a path (`file:...`, a `/` in a pip entry) is refused, unless the server sets `BOBOS_ENV_ALLOW_URL_PACKAGES=1`. A scoped npm package such as `@scope/name` is allowed.

## Limits

| Limit | Value |
|---|---|
| Size of the environment, as JSON | 700 KB |
| Image build time | 30 minutes |
| Image build memory and CPU | 2 GB and 2 CPUs for each build step (on Docker with BuildKit, the engine does not apply them) |
| `/tmp` in the sandbox | 1 GB (`BOBOS_SANDBOX_TMP_SIZE`), counted in the sandbox's memory |
| Build log kept for a failed build | The last 64 KB |

## The `default` environment

| Property | Value |
|---|---|
| Exists | Always. The server creates it at start. |
| Image | The server's sandbox image (`BOBOS_SANDBOX_IMAGE`). |
| Archive | Refused: `The default environment cannot be archived`. |
| Rebuild | Refused: `Environment 'default' has no packages: it uses the image <image> as it is`. |

## The image

| Environment has | Image the sandbox uses |
|---|---|
| No `packages` | `image`, or the server's sandbox image, unchanged. |
| `packages` | An image that the server builds on the base image, named `<stack>-env-<name>:<12-character hash>`. A changed environment gets a new hash. |

The build runs `apt-get`, `pip` and `npm` as root, removes the setuid and setgid bits of every file, then the image runs as uid 1000. The sandbox's firewall helpers always run from the server's sandbox image, not from the environment's image.

## Statuses

| Status | Meaning |
|---|---|
| `ready` | A session can use the environment. |
| `building` | The server builds the image. A session that names the environment is refused with HTTP 409 `environment_not_ready`. |
| `failed` | The build failed. `bobos environments get <name>` shows the end of the build log. Apply a fixed file, or run `bobos environments rebuild <name>`. |
| archived | Not a status but a flag: `bobos environments archive <name>` hides the environment, and new sessions are refused with 409 `environment_archived`. `bobos apply` brings it back. |

`bobos environments rebuild <name>` builds the image again without the build cache, so packages are downloaded again.

## Network

| Mode | The sandbox can reach |
|---|---|
| `open` | Every public IPv4 address. |
| `restricted` | Only TCP, to the addresses that the `allow` hosts resolve to when each turn starts and to the public CIDRs in `allow`, on ports 80 and 443 (or the one port of a `host:port` entry); and Bob's service hosts on port 443: `api.us-east.bob.ibm.com`, `bob.ibm.com`, `iam.platform.saas.ibm.com`, `iam.cloud.ibm.com` (and the hosts of `BOB_GATEWAY_URL` and `BOB_WEB_LOGIN_URL` when the environment sets them). The session's repository host is not on this list: only the turn's git proxy reaches it (see [Security](../security.md)), so Bob's own commands cannot connect to it unless `allow` names it. |

The allow list works by address, not by name: every other site on an allowed address is reachable on the same ports. Bob's model API is on shared Cloudflare addresses, so other sites on those addresses are reachable on port 443 in every restricted sandbox.

In both modes:

| Rule | Detail |
|---|---|
| Never reachable | Private, shared, link-local, loopback, multicast and reserved IPv4 ranges: other sandboxes, the server, the database and the host. The addresses in the server's `BOBOS_EGRESS_BLOCK` (the host's public and VPN addresses, internal networks). IPv6 except loopback. A private address in `allow` is not allowed either. |
| DNS | Open to the name servers of the sandbox, in both modes, for any name. On Docker this includes the upstream servers of Docker's own resolver, which sends its queries from the sandbox. Port 53 only. |
| Incoming connections | Dropped. |
| Check before Bob starts | The sandbox checks that the rules are in place. If the check fails, the turn ends and Bob does not run. |

`apply` of a restricted environment shows this warning: `network.mode 'restricted': allowed hosts are resolved to IP addresses when each turn starts, and DNS queries stay open; Bob OS adds Bob's own service hosts to the list (only the git proxy reaches the repository host)`.

## Custom base image and version

| Base image | Result |
|---|---|
| Carries the label `org.opencontainers.image.version` with the server's version | Used. |
| Carries that label with another version | The turn is refused with HTTP 409 `sandbox_version_mismatch`, unless the server runs with `BOBOS_ALLOW_VERSION_MISMATCH=1`. |
| Has no version label | Used. The server writes a warning in its log. |

An image built `FROM` the Bob OS sandbox image keeps its labels. A custom base image must contain Bob Shell and the Bob OS sandbox runner, so build it `FROM` the sandbox image of the same release.

## Errors

| Message | Cause |
|---|---|
| `name is required: lowercase letters, digits and dashes` | Bad or missing `name`. |
| `image must be an image reference such as registry/name:tag` | An invalid `image`. |
| `packages.<kind> must be a list of package names` | A package name with spaces or other characters that are not allowed. |
| `env must be an object of NAME -> string` | A value that is not a string, or a bad variable name. |
| `env may not set <NAME>: ...` | A name that starts with `BOBOS_` or `LD_`, or `BOB_API_KEY`. |
| `packages.<kind>: '<entry>' installs from a URL, a repository or a path; ...` (code `url_package_not_allowed`) | A URL, repository or path package without `BOBOS_ENV_ALLOW_URL_PACKAGES=1`. |
| `image: the registry <host> is not allowed here ...` (code `registry_not_allowed`) | An `image` from a registry that is not in `BOBOS_ENV_REGISTRIES`. |
| `secrets must be a list of names matching [A-Z][A-Z0-9_]*` | A bad secret name. |
| `network.mode must be 'open' or 'restricted'` | Another mode. |
| `network: Invalid allow entry '<entry>'` and other `network: ...` messages | An allow entry that is not a host name or CIDR with an optional `:port` (1 to 65535). |
