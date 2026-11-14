---
name: review-checklist
description: A checklist for reviewing a code change. Use it on every pull request review, before you report findings.
---

# Review checklist

Go through each point for every changed file. Note a finding only when you can
point to a line.

## Correctness

- Does the change do what its commit message or pull request says?
- Are there off-by-one errors, wrong comparisons, or inverted conditions?
- Are errors handled, or can an exception escape where the caller does not expect one?
- Are `None`, `null`, empty lists and empty strings handled?

## Risk

- Does the change touch authentication, permissions, payments or data deletion?
- Does it change a public API, a database schema or a file format? Is it backward compatible?
- Does it add a dependency? Is it maintained, and is its license acceptable?
- Can user input reach a shell command, an SQL query or a file path without checks?

## Tests

- Is there a test for the new behavior?
- Does a test for the old behavior still exist where the behavior did not change?

## Severity

Rank each finding:

| Severity | Meaning |
|---|---|
| high | Wrong results, data loss, or a security problem. |
| medium | A bug in an edge case, or a missing test for risky code. |
| low | Clarity or style. Report only when there is nothing more serious. |
