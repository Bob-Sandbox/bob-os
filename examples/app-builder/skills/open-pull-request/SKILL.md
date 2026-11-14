---
name: open-pull-request
description: Pushes the current branch to GitHub and opens a pull request with the gh CLI. Use it when the work is committed and you must open a pull request.
---

# Open a pull request

The sandbox has `git` and the GitHub CLI `gh`. The GitHub token is in the
environment variable `GIT_TOKEN`. Each command runs in a new shell, so every
command that talks to GitHub starts with `GH_TOKEN="$GIT_TOKEN"`. Never print
the token and never put it in a URL, a file or a commit.

Run all commands in the repository folder.

## 1. Check the state

```bash
git status --short && git branch --show-current && git log --oneline -5
```

You are on a branch that Bob OS made for this session (`bobos/...`). Stay on
it. If files are not committed, commit them first:

```bash
git add -A && git -c user.name="Bob" -c user.email="bob@bobos.local" commit -m "<what changed>"
```

## 2. Let git use the token

```bash
GH_TOKEN="$GIT_TOKEN" gh auth setup-git
```

## 3. Push the branch

```bash
GH_TOKEN="$GIT_TOKEN" git push -u origin HEAD
```

## 4. Open the pull request

Write the description to a file outside the repository, then create the pull
request against the default branch:

```bash
GH_TOKEN="$GIT_TOKEN" gh pr create --base main --title "<short title>" --body-file /tmp/pr-body.md
```

The description has these parts:

- **What this is:** two or three sentences.
- **How to run it:** the commands.
- **Acceptance checks:** one line for each check in the specification, with
  the command you ran and the result.
- **Decisions:** each place where the specification was unclear and what you chose.
- **Not done:** anything missing. Write "Nothing" if all is done.

Add `--draft` when something does not work.

## 5. Confirm

```bash
GH_TOKEN="$GIT_TOKEN" gh pr view --json url,state,title
```

Report the URL. If a command fails with an authentication error, do not try
other ways to get access. Report the error text.
