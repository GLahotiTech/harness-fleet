# Project workflow

Use this workflow for changes that need independent critique and review. The coordinating harness owns the brief, checks the workers' results, and handles Git and GitHub. Workers perform the assigned step and return findings or a patch. The maintainer sets project-specific rules and decides when to merge.

```mermaid
stateDiagram-v2
    [*] --> Issue
    Issue --> Proposal: open point picked up
    Proposal --> Critique
    Critique --> Proposal: revise the approach
    Critique --> PlanQuestions: findings addressed
    PlanQuestions --> Proposal: maintainer changes the plan
    PlanQuestions --> Scenarios: questions answered, plan approved
    Scenarios --> Implementation: scenarios confirmed
    Scenarios --> Proposal: scenarios change the plan
    Implementation --> Verification: inspect the returned changes
    Verification --> Implementation: a check fails
    Verification --> Review: checks pass and changes are committed
    Review --> Implementation: fix findings and verify again
    Review --> ReviewQuestions: review clear or round limit reached
    ReviewQuestions --> Implementation: maintainer asks for changes
    ReviewQuestions --> PullRequest: questions answered
    PullRequest --> [*]
```

## Maintainer decisions and the primary checkout

Make task changes in a linked worktree. Do not edit, commit in, or switch branches in the primary checkout. There are two exceptions. Run `fleet init` to install guards and Fleet's permissions in a project, or `fleet uninstall --project` to remove them. Both work on the checkout you run them in. Keep orchestrator notes as Markdown files directly in `.trees/`, and briefs as Markdown files under `.trees/briefs/`. The edit guard allows these when Git ignores them, so `briefs` is not a valid task name. Run the Harness Fleet launchers from the Harness Fleet primary checkout, which holds the merged code, and not from a branch in progress.

These need the maintainer: approving the plan, confirming the scenarios, answering the review-round questions, merging, work outside the approved plan, and anything irreversible or outward-facing other than pushing task branches, opening pull requests and issues, and commenting on them.

## Track open points as issues

Record every open point, bug, and follow-up as a GitHub issue before work starts, one issue per outcome, using the open-point issue template (`templates/github/`, copied to `.github/`). State the problem, the acceptance goal, and any questions that the code and docs cannot answer. Link related issues. Pick up an issue by commenting on it with the task branch name. Keep the issue the source of truth: post the approved plan, the confirmed scenarios, and the review outcome there. Close it from the pull request (`Closes #N`) and move leftover work to new issues instead of leaving it in the PR.

```bash
gh issue create --title "Short outcome" --body-file issue.md
gh issue view 12 --comments
```

## Prepare the worktree and brief

Read the issue, project instructions, and relevant code. Compare approaches before writing the plan. Use a separate linked worktree and task branch for each independent writer. Start from the project's default branch, after the work the task depends on has merged. Start from an unmerged branch only when the maintainer agrees. If you bring in a newer base during the task, merge it and record the new review base.

Briefs can live in `.trees/briefs/`. Run the examples from the Harness Fleet checkout. The commands below record the worktree's starting commit as the review base.

```bash
project="$HOME/src/my-project"
tree=$(./scripts/worktree.sh "$project" sample-task)
base=$(git -C "$tree" rev-parse HEAD)
```

Keep the brief self-contained. Give each worker the current state, the scope, and the result you want it to return.

```markdown
## Goal
Issue or requested outcome and the current task state.

## Context and scope
Checkout and base, relevant instructions and files, and allowed changes.

## Acceptance scenarios
Inputs, expected behavior, and commands that can verify it.

## Return
Findings or changes, verification actually performed, and remaining gaps.
```

## Choose a model tier and effort

Pick a tier and effort for every step when you write its brief. Start at the lowest tier that can do the step. If the result is weak, narrow the brief or step up one tier, at most twice, then take the blocker to the maintainer. The launchers refuse models that are not in Fleet's list (`fleet models`; a project can change it in `.fleet/tiers`). Choose the tier with `--tier` and the effort with `--effort`, or name one listed model with `--model`.

| Tier | Claude | Codex | `agy` | Use for |
| --- | --- | --- | --- | --- |
| Entry | `haiku` | `gpt-6-luna` | `gemini-helium` at low | Reading and fact finding, running a command and reporting, mechanical edits |
| General | `sonnet` | `gpt-6.1-terra` | `gemini-helium` at medium or above, `claude-sonnet-5-5` | Routine changes, tests, docs, and the review and critique of a normal change |
| Expert | `opus` | `gpt-6.2-sol` | `gemini-4-neon`, `claude-opus-5-5` | Planning and design, changes across modules, hard debugging, work where a mistake is costly, strict reviews, and adversarial review |
| SOTA | `fable` | `gpt-6.3-astra` | `gemini-4-carbon` | Only when the maintainer explicitly allows it, with `--sota` |

The launchers accept only these models, at the efforts that `fleet models` shows. The list is `templates/tiers`: change it there when a vendor releases models, and compare it with the CLIs with `fleet models --check`. Fleet runs no orchestrator models. When a harness offers another family's models, such as `agy` with Claude models, the model's own family and tier apply.

Effort is separate from tier:

- `--effort low|medium|high`, or for Claude and Codex `CLAUDE_EFFORT` and `CODEX_EFFORT`. Use `medium` for every tier. Raise it to `high` only after a weak answer, on a hard problem, or where a mistake is costly, and set it explicitly. The option wins over the variable.
- `agy` has no effort variable, because its effort is the end of the model name. `--model` takes the name with or without it: `--model gemini-4-neon --effort high` runs `gemini-4-neon-high`.
- `xhigh` is like SOTA: only when the maintainer explicitly asks for it, with `--effort xhigh`. Nothing else picks it. `max` and `ultra` are refused.
- Adversarial review requires an Expert or SOTA model and not `low` effort.

Apply the same split to the project's own work: reading and mechanical edits use the Entry tier, routine changes General, and design, risky changes, and their review Expert. In Harness Fleet, for example, finding every use of a command is Entry work, a Bash and jq script with its tests is General, and debugging the sandbox or reviewing a change to `scripts/worker_box.sh`, the quota gate or the edit guard is Expert.

## Choose by quota

Read the quota live with `fleet quota` before each review or worker run, not from an earlier reading. Its last lines rank the subscriptions: quota that is about to reset comes first, and the harness that runs your session keeps a reserve. Take the first one whose model family and tier fit the step. If none is left, ask the maintainer which one to use up.

A run is refused when less than 3.5% is left. `--low-quota` skips that check: use it only when the maintainer allows it for that run. A harness's own subagents have no such check, so look at its lines first.

## Critique, ask, and approve the plan

Put the proposed approach, alternatives, and acceptance goal in the brief. Ask a read-only worker to test the plan against the code and report concrete gaps with file and line references. Use a different model family from the planner where available. A normal change needs one critique at the General tier. A plan for a critical path needs two at the Expert tier and `high` effort, from two families.

```bash
./scripts/agy.sh critique "$tree" /path/to/proposal.md
fleet critique agy /path/to/proposal.md
```

`critique` runs in any checkout of the project, on a copy that includes uncommitted and new files, and adds the project's `.fleet/prompts/critique.md` from the default branch. The plan text is the file you pass. `task --read-only` with a brief still works.

Check findings against the source and revise the plan where needed. Ask the maintainer only what the code, docs, and issue cannot answer, each question with a recommendation. Show the proposal, what the critique changed, and the questions, not the raw critique. When the maintainer changes the plan, critique the changed plan again before implementing it. After plan approval, write the acceptance scenarios and confirm them with the maintainer before implementing. Cover the main path and relevant failures or regressions.

## Implement and verify

Give the writer the approved plan and scenarios in its brief.

```bash
./scripts/claude.sh task "$tree" /path/to/implementation-brief.md
git -C "$tree" status --short
git -C "$tree" diff HEAD
```

Inspect the returned changes before running them. Set up dependencies in the task worktree and use the target project's test, lint, and format commands. Use synthetic fixtures for new behavioral tests. Use [doc-update](.agents/skills/doc-update/SKILL.md) when the change affects docs or behavior. Record the checks you ran and any verification gaps. Stage and commit the reviewed files before handing off to reviewers.

## Review and open the pull request

```mermaid
stateDiagram-v2
    [*] --> Kind: batch finished, checks pass, committed
    Kind --> OneReview: normal change
    Kind --> Areas: critical change
    Areas --> Areas: more than about six areas, split into stacked pull requests
    Areas --> Fixes: all area reviews are in, findings to fix
    Areas --> EndToEnd: several areas, all clean
    Areas --> Done: one area, both reviews clean
    OneReview --> Fixes: findings to fix
    Fixes --> EndToEnd: fixed in one batch, checks pass
    EndToEnd --> Fixes: findings to fix, at most two more rounds
    OneReview --> Done: clean
    EndToEnd --> Done: clean
    EndToEnd --> Maintainer: still open after two more rounds
    Done --> [*]
    Maintainer --> [*]
```

Finish a batch of changes, run the checks and commit. Then review it once, not after each commit. If the change moves numbers or measurements, check them against a known value before a model reads the diff.

**Normal change**, docs included: one review of the whole diff by a model family that did not write it. A General-tier model at medium effort is fine. Count the underlying model family when a harness offers models from several providers. If no other family is available, say so in the pull request. For example, when Claude wrote the change:

```bash
./scripts/codex.sh review "$tree" --base "$base"
```

**Critical change** (a path of `critical=` in `.fleet/config`, a safety boundary such as the sandbox, the patch check or the edit guard, or any change where a mistake is costly):

1. List the areas where a mistake does harm, for example secrets in the copy, or what a refused patch leaves behind. Merge small ones. With more than about six, split the change into stacked pull requests.
2. Run one strict review per area on the same commit, at most three at a time, and use at least two model families. Name the area in the goal: `--strict --goal 'Area: what a refused patch leaves behind'`. With a single area, run two strict reviews of it, from two families. Put a review that failed back in the queue.
3. Wait for all of them. Remove repeated findings, check each one, and fix them in one batch.
4. Run one strict review of the whole diff in a new session, preferably by a family that did not write it. With a single area, this is needed only if you fixed something.

**When to stop.** After the first review that follows a fix, at most two more rounds of fix and review. Then bring what is open to the maintainer. A model does not review the same diff twice, except when its run failed.

**What to fix.** Check each finding against the diff. Fix it if it can happen in real use, or if it breaks a safety boundary even when nobody has hit it yet. Do not fix a scenario that is only hypothetical: list it in the pull request under "Known limits", with what must happen first.

**Record.** The pull request has one line per review: the model, the commits it read, and what is still open. It also names the fixes that no reviewer has seen. Open an issue for each point the maintainer wants done later.

When the review is clear or the limit is reached, bring the maintainer the remaining questions: decisions the reviewers raised, trade-offs you accepted, and verification gaps. Give a recommendation with each, answer them on the issue, and fix whatever the answers change, then verify the affected part again, and review it again if rounds are left. Then publish the task branch and open one pull request with `gh pr create --head task/<name> --body-file pr.md`. Link the original issue (`Closes #N`) and record the checks, reviewer families, verification gaps, and any workflow step you skipped and why. The maintainer merges.

## Hand off a step

If quota blocks a run, record the reset time. `fleet handoff <cli>` runs the saved step of the last run (same brief, base, goal, tier and strictness) on another CLI, or, after a step in `agy`, with `fleet handoff agy` on its other model family. Without a saved step, give another harness the same brief, recorded base, and current worktree state. Choose a substitute that fits the step and preserves reviewer independence where available. Include any accepted changes and unresolved findings in the handoff. Inspect any saved patch before applying it.

For a weak result, narrow the brief or use a more capable model. After two unsuccessful revisions, bring the specific blocker to the maintainer.

After the pull request merges, use [git-cleanup](.agents/skills/git-cleanup/SKILL.md) to inventory completed worktrees and branches.
