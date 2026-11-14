# Environment reference

An environment is a YAML file that says what a session's sandbox contains and what it can reach. For a step-by-step guide, see [Configure an environment](../guides/configure-an-environment.md).

## Keys

Any other key is refused: `unknown environment key: '<key>'` (HTTP 422, code `unknown_key`).

| Key | Type | Default | Rules |
|---|---|---|---|
| `name` | string | required | Lowercase letters, digits and dashes, 1 to 63 characters. `default` is the built-in environment. |
| `description` | string | `""` | Any text. |
| `image` | string | the server's sandbox image | The base image, as `registry/name:tag` or with `@sha256:<digest>`, at most 255 characters. Not allowed for `default`. |
| `packages.apt` | list of strings | `[]` | Debian packages, installed with `apt-get install --no-install-recommends`. |
| `packages.pip` | list of strings | `[]` | Python packages, installed with `pip install`. |
| `packages.npm` | list of strings | `[]` | Node packages, installed with `npm install -g`. |
| `env` | mapping | `{}` | Variable name to a string value. Names match `[A-Za-z_][A-Za-z0-9_]*`. Values must be strings: quote numbers, for example `CI: "1"`. |
| `secrets` | list of strings | `[]` | Vault secret names that the sandbox gets as environment variables. Names match `[A-Z][A-Z0-9_]*`. |
| `network.mode` | string | `open` | `open` or `restricted`. |
| `network.allow` | list of strings | `[]` | Host names or public IPv4 CIDRs. Used only with `restricted`. |

A package name is 1 to 200 characters of letters, digits and `@ . _ + : / = < > ~ ^ ! * -`, and starts with a letter, a digit or `@`. A version spec such as `pytest==8.3.0` is allowed.

## Limits

| Limit | Value |
|---|---|
| Size of the environment, as JSON | 700 KB |
| Image build time | 30 minutes |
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

The build runs `apt-get`, `pip` and `npm` as root, then the image runs as uid 1000.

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
| `restricted` | Only the addresses that the `allow` hosts resolve to when each turn starts, the public CIDRs in `allow`, the session's repository host, and Bob's service hosts: `api.us-east.bob.ibm.com`, `bob.ibm.com`, `iam.platform.saas.ibm.com`, `iam.cloud.ibm.com` (and the hosts of `BOB_GATEWAY_URL` and `BOB_WEB_LOGIN_URL` when the environment sets them). |

In both modes:

| Rule | Detail |
|---|---|
| Never reachable | Private, shared, link-local, loopback, multicast and reserved IPv4 ranges: other sandboxes, the server, the database and the host. IPv6 except loopback. A private address in `allow` is not allowed either. |
| DNS | Open to the name servers of the sandbox, in both modes. On Docker this includes the upstream servers of Docker's own resolver, which sends its queries from the sandbox. Port 53 only. |
| Incoming connections | Dropped. |
| Check before Bob starts | The sandbox checks that the rules are in place. If the check fails, the turn ends and Bob does not run. |

`apply` of a restricted environment shows this warning: `network.mode 'restricted': allowed hosts are resolved to IP addresses when each turn starts, and DNS queries stay open; Bob OS adds the repository host and Bob's own service hosts to the list`.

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
| `secrets must be a list of names matching [A-Z][A-Z0-9_]*` | A bad secret name. |
| `network.mode must be 'open' or 'restricted'` | Another mode. |
| `network: Invalid allow entry '<entry>'` and other `network: ...` messages | An allow entry with spaces, quotes or `; { } \`. |
