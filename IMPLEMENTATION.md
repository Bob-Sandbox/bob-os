# Bob OS: how the work is done

> Status: draft from 2026-11-14. This document says how Bob OS is built, not what is built. `SPEC.md` says what is built.

## Roles

| Role | Who | Does |
|---|---|---|
| **Owner** | Adam | Decides product intent. Agrees on each section of the spec. Approves anything that leaves this machine. |
| **Orchestrator** | Claude Fable | Owns the architecture and the code. Splits the work, briefs the subagents, talks to them while they work, reviews and joins their results, and reports to Adam. |
| **Implementers** | Subagents on Claude Opus 5.5 | Do the implementation and the grunt work: reading code, research, writing code, writing tests. |
| **Verifiers** | Workflows | Test and verify finished work. Workflows are not used to implement. |

## Why the roles are split this way

- **Implementation uses subagents that the orchestrator can talk to.** Each implementer has a name. The orchestrator sends it questions, corrections, and new information while it works, and the implementer keeps its context. A piece of work is steered, not thrown over a wall.
- **Verification uses workflows.** A workflow runs the same checks every time and does not depend on the judgment of the agent that wrote the code. It is the independent second look.
- **The orchestrator does not do the grunt work.** It keeps its context for the design, the spec, and the state of the whole project.

## The loop for one piece of work

1. **Agree.** The spec section for the work is agreed with Adam. If it is not, the work does not start.
2. **Brief.** The orchestrator writes a brief for one implementer: the goal, what is already known, the files in scope, the rules, and what "done" means.
3. **Implement.** An Opus 5.5 subagent does the work. The orchestrator answers its questions and corrects it as it goes.
4. **Verify.** A workflow tests the result and reviews it. It runs the tests, checks the result against the spec, and tries to break it.
5. **Fix.** Findings go back to the same implementer, which still has the context. Steps 4 and 5 repeat until the checks pass.
6. **Confirm.** The orchestrator reads the change and runs it. A subagent's report is a claim, not proof.
7. **Report.** The orchestrator tells Adam what is now true, what was verified by running it, and what is not done.

## Rules

- **The spec has priority.** If the code must differ from the spec, the spec changes first, with Adam's agreement.
- **Product questions go to Adam. Architecture questions do not.** The orchestrator decides the architecture and records each main choice in the spec.
- **One writer for each set of files.** Two implementers never change the same files at the same time. Work that can run in parallel is split by files.
- **Each piece of work ends in something that runs.** No piece is "done" on the strength of code that was never executed.
- **Every change is reviewable.** The work lives in git. Each piece of code is a change of its own, on a branch of its own.
- **Documents go straight to the main branch.** During the spec stage, edits to the spec and the other documents are committed to main without a branch.
- **The code lives in the `Bob-Sandbox` GitHub organization.** The orchestrator creates the repositories that the work needs there. Every repository is private until Adam says otherwise.
- **Nothing goes anywhere else without Adam.** Pushing a branch to a private `Bob-Sandbox` repository is allowed. A merge to the main branch, a release, a public repository, or a message to another person needs his approval.
- **Secrets stay secret.** No agent prints, logs, or stores a key or a token.
- **Other projects are read, not changed.** Ixora, the Agno fork, `bob-agent-sdk`, and Omnara are sources. A change to one of them is a decision for Adam.
- **Failures are reported as failures.** A partial or negative result is stated plainly, with the evidence.

## When Adam is asked

- Before work starts on a part of the spec that is not agreed.
- When the work shows that an agreed part of the spec is wrong.
- When a choice changes what a user sees or does.
- Before anything leaves this machine.

Adam is not asked to choose between technical options. He gets a recommendation and the reason.

## What Adam sees

- A short report at the end of each piece of work.
- The spec, kept current with every decision.
- The state of the work, on request, in plain language.
