# bobos

`bobos` is the command line interface of Bob OS. It is a client of a Bob OS server: it holds the server's address and an API token. `bobos local` also runs a Bob OS server on your own machine.

The user documentation is in [`docs/`](../docs/README.md). Every command and option is in the [CLI reference](../docs/reference/cli.md).

## Install

You need Node 22 or later. For `bobos local` you also need Podman or Docker with compose.

From a release:

```bash
gh release download v0.4.0 --repo Bob-Sandbox/bob-os --pattern 'bobos-0.4.0.tgz'
npm install -g ./bobos-0.4.0.tgz
```

From this checkout:

```bash
cd cli
npm ci
npm run build   # needs the repository's VERSION file and the deploy/ bundle
npm link        # puts `bobos` on your PATH
```

## Develop

```bash
npm run dev -- <command>     # run from source
npm run lint                 # type check
npm test                     # unit tests and CLI tests against a mock API server
```

The CLI, the images and the bundle have one version, from the `VERSION` file at the repository root. `npm run build` reads it and copies `deploy/` into `dist/deploy/`, so the CLI package carries the bundle for its own version. The build fails if either is missing.
