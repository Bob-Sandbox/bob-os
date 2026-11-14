# Secrets

The vault holds the credentials that sessions need, such as your Bob API key. You store a value once under a name. Agents and environments name the secret, never the value. A value can be set and deleted, but never read back.

## Set a secret

The value comes from one of three places. It is never a command argument and is never printed.

A hidden prompt, when you type the value:

```bash
bobos secrets set BOB_API_KEY
```

Standard input, for scripts:

```bash
printf %s "$TOKEN" | bobos secrets set GIT_TOKEN
```

An environment variable:

```bash
bobos secrets set BOB_API_KEY --from-env BOB_API_KEY
```

Each prints `Success: Stored secret <NAME>.` Setting a name again replaces the value.

| Rule | Detail |
|---|---|
| Name | Capital letters, digits and `_`, starting with a letter: `[A-Z][A-Z0-9_]*`. |
| Value | At least 8 characters and at most 64 KB. |

A shorter value is refused:

```text
Error: Secret value must be at least 8 characters: every stored value is replaced with [secret:NAME] wherever it appears, and a short one would also hit ordinary words
```

## List and delete

```bash
bobos secrets list
```

```text
  NAME          UPDATED
 ────────────────────────
  BOB_API_KEY   2m ago
  DEMO_TOKEN    just now
```

```bash
bobos secrets delete DEMO_TOKEN
```

In the console, the **Secrets** page does the same: set a name and a value, see the names, delete.

## Which secrets a sandbox gets

A sandbox gets these secrets as environment variables, and no others:

| Secret | When |
|---|---|
| `BOB_API_KEY` | Always. Bob calls its model service with it. |
| The names in the agent's `secrets` | Always, for that agent. |
| The names in the environment's `secrets` | Always, for that environment. |
| `GIT_TOKEN` | When the session has a repository and the vault holds `GIT_TOKEN`. |

A session does not start when a named secret is missing:

```text
Error: No BOB_API_KEY secret is stored. Run: bobos secrets set BOB_API_KEY
Error: Secrets not in the vault: DOCS_TOKEN. Run: bobos secrets set DOCS_TOKEN
```

## `BOB_API_KEY`

Every session needs it. Each turn uses the value that is in the vault when the turn starts, so a new key takes effect with the next turn. One installation has one `BOB_API_KEY`, and all its sessions use it.

## `GIT_TOKEN`

The sandbox uses `GIT_TOKEN` to clone a private repository and to push the session branch (`bobos sessions push`). Git gets it through a credential helper, never in a URL or a file. The app-builder example also uses it for the GitHub CLI.

> **Warning:** Bob can read `GIT_TOKEN` in every session that has a repository. Store a token with only the access that these sessions need, for example a fine-grained token for the repositories you give to agents.

## Redaction

Bob OS replaces every stored secret value with `[secret:NAME]` in everything a session reports: messages, tool calls and results, titles and approval requests. The value never reaches the event log. A message that contains the value of `DEMO_TOKEN` is stored like this:

```text
you> Repeat this text exactly: [secret:DEMO_TOKEN]
```

Redaction is the reason for the 8-character minimum: a short value would also replace ordinary words.

Redaction matches the exact value only. A changed form of the value, for example the value in base64, reversed, or split by other text, is not replaced and reaches the log.

Redaction protects the log, not the sandbox. Inside the sandbox, Bob and every program it runs can read the values the sandbox gets. This includes the agent's own shell commands: they can read `BOB_API_KEY` and every secret that the agent declares. The environment's network rules are the main control on where a value can go. See [Security](../security.md).

## Where the values live

The server encrypts each value with the vault key before it stores it in Postgres. The vault key is a setting of the server (`BOBOS_VAULT_KEY`), and no client holds it. On a local stack it is in `~/.bobos/local/<stack>/.env`. Keep that file: without the key, the stored secrets cannot be read. Operators rotate the key with `bobos-admin vault rotate-key`, see [bobos-admin](../operate/admin.md#rotate-the-vault-key).
