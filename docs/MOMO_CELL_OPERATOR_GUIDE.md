# MOMO CELL operator guide

One task, one Issue, one human approval, one candidate pull request. This page is the
step-by-step version of [MOMO_CELL_TASK_CONTRACT](MOMO_CELL_TASK_CONTRACT.md).

## What MOMO CELL will not do

- It does not choose its own task. No Issue, no work.
- It does not start without an approval comment from the repository owner that carries the
  current plan digest.
- It does not run shell commands copied from an Issue, and it does not merge anything. The
  pull request it opens waits for a human.

## Before the first task

- The repository secret `GEMINI_API_KEY` must exist, and the variable `GEMINI_MODEL` must name a
  model. Without the key the cycle fails at its first step with
  `Configure GEMINI_API_KEY secret and GEMINI_MODEL variable`.
- The repository must be clean at the start of the run. The worker refuses a dirty tree.

## Step 1: write the Issue

Create an Issue with the contract from [MOMO_CELL_TASK_CONTRACT](MOMO_CELL_TASK_CONTRACT.md):
six sections, and `Files in Scope` listing one to eight exact, existing, tracked paths, one per
bullet, with or without backticks. Add the `momo-cell:ready` label.

## Step 2: dispatch

Actions, then `MOMO CELL supervised engineering worker`, then `Run workflow`, and give it the
Issue number. Pushing a new `task_issue_number` into `.momo-cell/dispatch.json` on `main`
dispatches the same way.

## Step 3: read the plan

The `publish-plan` job posts one comment on the Issue:

```
## MOMO CELL PLAN — task #<number>
**Digest:** <64 hex characters>
### Files in scope
### Steps
### Limits
```

The digest is computed from the plan's content, so it changes the moment the scope or the
acceptance criteria change. The engineering cycle is skipped on this first run.

## Step 4: approve

Comment on the Issue:

```
approved <digest>
```

Rules the gate enforces, all of them:

- the comment author must be the repository owner;
- the comment must contain the current digest;
- the comment must be newer than the plan comment;
- an approval that predates the plan, or that names another digest, does not count.

A label is not an approval path. There is no second route.

## Step 5: dispatch again

Dispatch the workflow with the same Issue number. This time `autonomous-cycle` runs: it reads the
scoped snapshot, produces one patch limited to the files in scope, runs the repository's fixed
validation suite, commits a candidate branch, and opens a pull request against `main`.

## Step 6: review

The pull request is the deliverable. Two records go with it:

- `.momo-cell/memory/journal.jsonl` in the candidate commit: every stage the run passed, each line
  chained to the previous one;
- the `momo-cell-journal` workflow artifact: the same file, uploaded even when the cycle fails.

Read the journal before you merge. A missing or edited line is visible because each entry carries
the digest of the entry before it.

## What stops a run

| Situation | Result |
| --- | --- |
| Issue missing, closed, or without `momo-cell:ready` | refusal, no plan |
| Contract section empty, or scope not one to eight exact paths | refusal, no plan |
| A path outside the Stage 1 allowlist, even if the Issue asks for it | refusal, no plan |
| No plan comment carrying the current digest | cycle skipped |
| No approval, approval from someone else, wrong digest, or approval older than the plan | cycle skipped |
| Repository dirty at the start | refusal before any model call |
| Validation suite fails after the one permitted repair | refusal, no pull request |

## When you change the scope

Editing the Issue changes the plan, which changes the digest, which invalidates the old approval.
The next dispatch posts the new plan and waits for a new `approved <digest>` comment.
