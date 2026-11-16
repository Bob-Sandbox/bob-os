# Environment reference

Contents: keys, package rules, limits, the `default` environment, the image, statuses, network, custom base images, commands, errors.

An environment is a YAML file. One environment serves many agents and repositories, because the repository belongs to the session. Every member of the project can apply, rebuild and archive environments.

## Keys

Any other key fails with `unknown environment key: '<key>'` (HTTP 422).

| Key | Type | Default | Rules |
|---|---|---|---|
| `name` | string | required | Lowercase letters, digits and dashes, 1 to 63 characters. `default` is the built-in environment. |
| `description` | string | `""` | Any text. |
| `image` | string | the server's sandbox image | A base image as `registry/name:tag` or with `@sha256:<digest>`, at most 255 characters. Not allowed for `default`. The server can limit the registries. |
| `packages.apt` | list | `[]` | Debian packages (`apt-get install --no-install-recommends`). |
| `packages.pip` | list | `[]` | Python packages (`pip install`). |
| `packages.npm` | list | `[]` | Node packages (`npm install -g`). |
| `env` | mapping | `{}` | Name to string value. Names match `[A-Za-z_][A-Za-z0-9_]*`, must not start with `BOBOS_` or `LD_`, and must not be `BOB_API_KEY`. Quote numbers: `CI: "1"`. |
| `secrets` | list | `[]` | Vault secret names that the sandbox gets as environment variables. `[A-Z][A-Z0-9_]*`. |
| `network.mode` | string | `open` | `open` or `restricted`. |
| `network.allow` | list | `[]` | Host names or public IPv4 CIDRs, open on TCP 80 and 443; `host:port` or `cidr:port` opens that one port instead. Used only with `restricted`. |

Package names: 1 to 200 characters of letters, digits and `@ . _ + : / = < > ~ ^ ! * -`, starting with a letter, digit or `@`. Version specs such as `pytest==8.3.0` and scoped npm packages such as `@scope/name` are allowed. Packages come from the package index only: URLs, git repositories, `github:user/repo`, `user/repo` for npm, and paths are refused unless the server allows them.

## Limits

| Limit | Value |
|---|---|
| Size as JSON | 700 KB |
| Image build time | 30 minutes |
| Build memory and CPU | 2 GB and 2 CPUs per build step |
| `/tmp` in the sandbox | 1 GB by default, counted in the sandbox's memory |
| Build log kept after a failure | The last 64 KB |

## The `default` environment

Always present: the base sandbox image unchanged, with Bob Shell, git, Node 22 and common tools. It cannot be archived or rebuilt.

## The image

| Environment has | Image |
|---|---|
| No `packages` | `image`, or the server's sandbox image, unchanged. Nothing to build; a rebuild is refused. |
| `packages` | An image that the server builds on the base image, named `<stack>-env-<name>:<hash>`. A changed environment gets a new hash. |

The build runs the installers as root and removes setuid and setgid bits. The sandbox then runs as uid 1000.

## Statuses

| Status | Meaning |
|---|---|
| `ready` | Sessions can use it. |
| `building` | The image builds. A session that names it is refused (`environment_not_ready`). |
| `failed` | The build failed. `bobos environments get <name>` shows the end of the build log. Apply a fixed file, or rebuild. |
| archived (a flag) | `bobos environments archive <name>` hides it. New sessions and new messages to its sessions are refused (`environment_archived`). `bobos apply` brings it back. |

## Network

| Mode | The sandbox can reach |
|---|---|
| `open` | Every public IPv4 address. |
| `restricted` | Only TCP to the addresses that the `allow` hosts resolve to when each turn starts, and to the CIDRs in `allow`, on 80 and 443 (or the one named port); plus Bob's own service hosts on 443, which Bob OS adds. The session's repository host is reached only by the git proxy, so Bob's own commands cannot connect to it unless `allow` names it. |

In both modes: private, loopback, link-local and other reserved addresses (other sandboxes, the server, the database, the host) are never reachable, IPv6 is blocked except loopback, incoming connections are dropped, and DNS stays open for any name. A private address in `allow` is refused.

Know the limits of `restricted`:

- Addresses are resolved when each turn starts. A host that changes its address during a long turn can become unreachable.
- Rules are per address, not per name. Every other site on an allowed address is reachable too; shared CDN addresses make this wide.
- DNS stays open, so data can leave through DNS queries.

`bobos apply` of a restricted environment prints a warning that says this. It is expected.

## Custom base image

Set `image` to start from another image. Build that image `FROM` the Bob OS sandbox image of the same release as the server: it must contain Bob Shell and the Bob OS sandbox runner. An image whose version label differs from the server's version is refused when a turn starts (`sandbox_version_mismatch`). An image without a version label is used.

## Commands

| Command | Does |
|---|---|
| `bobos apply node-tools.yaml --dry-run` | Shows the plan. Changes nothing. |
| `bobos apply node-tools.yaml --yes --wait` | Applies and waits until the image is `ready`. Exit code 1 and the end of the build log if the build fails. |
| `bobos environments list` | Name, status, image, description. The table hides archived environments; the JSON output includes them with `archived: true`. |
| `bobos environments get node-tools` | Status, packages, variables, secrets, network rules, and the build log after a failure. |
| `bobos environments rebuild node-tools` | Builds again without the build cache, to get newer package versions. |
| `bobos environments archive node-tools` | Archives. No prompt: confirm with the user first. |

`envs` is an alias of `environments`.

## Errors

| Message | Fix |
|---|---|
| `name is required: lowercase letters, digits and dashes` | Fix `name`. |
| `image must be an image reference such as registry/name:tag` | Fix `image`. |
| `packages.<kind> must be a list of package names` | Remove spaces and characters that are not allowed. |
| `packages.<kind>: '<entry>' installs from a URL, a repository or a path` | Use a package from the index. |
| `image: the registry <host> is not allowed here` | Use an allowed registry; ask the operator. |
| `env must be an object of NAME -> string` | Quote values; fix names. |
| `env may not set <NAME>` | Rename the variable. |
| `secrets must be a list of names matching [A-Z][A-Z0-9_]*` | Use capital letters. |
| `network.mode must be 'open' or 'restricted'` | Fix the mode. |
| `network: Invalid allow entry '<entry>'` | Use a host name or CIDR with an optional `:port` (1 to 65535). |
| `The image of environment <name> failed to build.` | Read the build log, for example `E: Unable to locate package ...`. Fix the package name and apply again. |
