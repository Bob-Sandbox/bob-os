---
name: open-pull-request
description: Pushes the current branch to GitHub and opens a pull request with bobos-pr. Use it when the work is committed and you must open a pull request.
---

# Open a pull request

The sandbox has `git` and `bobos-pr`. Neither needs a token: Bob OS adds the
credentials outside the sandbox. A push or a pull request that the session may
not make fails with a message that starts with `Bob OS:`.

Run all commands in the repository folder.

## 1. Check the state

```bash
git status --short && git branch --show-current && git log --oneline -5
```

You are on a branch that Bob OS made for this session (`bobos/...`). Stay on
it. If files are not committed, commit them first:

```bash
git add -A && git commit -m "<what changed>"
```

## 2. Push the branch

```bash
git push -u origin HEAD
```

## 3. Open the pull request

Write the description to a file outside the repository, then create the pull
request. The base is the branch the session started from:

```bash
bobos-pr create --title "<short title>" --body-file /tmp/pr-body.md
```

The description has these parts:

- **What this is:** two or three sentences.
- **How to run it:** the commands.
- **Acceptance checks:** one line for each check in the specification, with
  the command you ran and the result.
- **Decisions:** each place where the specification was unclear and what you chose.
- **Not done:** anything missing. Write "Nothing" if all is done.

Add `--draft` when something does not work.

## 4. Confirm

`bobos-pr create` prints the URL of the pull request. `bobos-pr view <number>`
shows it again. Report the URL. If a command fails with a `Bob OS:` message or
an authentication error, do not try other ways to get access. Report the error
text.
