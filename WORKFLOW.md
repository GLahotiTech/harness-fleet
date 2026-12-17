# Project workflow

Use this workflow for changes that need independent critique and review. The coordinating harness owns the brief, checks the workers' results, and handles Git and GitHub. Workers perform the assigned step and return findings or a patch. The maintainer sets project-specific rules and decides when to merge.

```mermaid
stateDiagram-v2
    [*] --> Proposal
    Proposal --> Critique
    Critique --> Proposal: revise the approach
    Critique --> PlanApproval: findings addressed
    PlanApproval --> Proposal: maintainer changes the plan
    PlanApproval --> Scenarios: plan approved
    Scenarios --> Implementation: scenarios confirmed
    Scenarios --> Proposal: scenarios change the plan
    Implementation --> Verification: inspect the returned changes
    Verification --> Implementation: a check fails
    Verification --> Review: checks pass and changes are committed
    Review --> Implementation: fix findings and verify again
    Review --> PullRequest: review rounds clear
    PullRequest --> [*]
```

## Prepare the worktree and brief

Read the issue, project instructions, and relevant code. Compare approaches before writing the plan. Use a separate linked worktree and task branch for each independent writer. Start from the project's default branch or the branch the task depends on. If you bring in a newer base during the task, merge it and record the new review base.

Run the examples from the Harness Fleet checkout. The commands below record the worktree's starting commit as the review base.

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

## Critique and approve the plan

Put the proposed approach, alternatives, and acceptance goal in the brief. Ask a read-only worker to test the plan against the code and report concrete gaps with file and line references. Use a different model family from the planner where available.

```bash
./scripts/agy.sh task "$tree" /path/to/proposal-critique.md --read-only
```

Check findings against the source and revise the plan where needed. Share the revised proposal and any unresolved decisions with the maintainer. After plan approval, write the acceptance scenarios and confirm them with the maintainer before implementing. Cover the main path and relevant failures or regressions.

## Implement and verify

Give the writer the approved plan and scenarios in its brief.

```bash
./scripts/claude.sh task "$tree" /path/to/implementation-brief.md
git -C "$tree" status --short
git -C "$tree" diff HEAD
```

Inspect the returned changes before running them. Set up dependencies in the task worktree and use the target project's test, lint, and format commands. Use synthetic fixtures for new behavioral tests. Use [doc-update](.agents/skills/doc-update/SKILL.md) when the change affects docs or behavior. Record the checks you ran and any verification gaps. Stage and commit the reviewed files before handing off to reviewers.

## Review and open the pull request

Review the committed diff against the recorded base. A default review sequence is two standard reviews at medium effort, with at least one from a different model family than the writer, followed by a final review with a more capable model at medium effort. Prefer another family for that final pass where available. Count the underlying model family when a harness offers models from several providers.

If Claude wrote the change, this is one possible lineup.

```bash
CODEX_EFFORT=medium ./scripts/codex.sh review "$tree" --base "$base"
AGY_MODEL=gemini-4-hydrogen-medium ./scripts/agy.sh review "$tree" --base "$base"
AGY_MODEL=gemini-4-neon-medium ./scripts/agy.sh review "$tree" --base "$base"
```

Work through findings before advancing to the next round. Check each finding against the diff, fix confirmed issues, rerun affected checks, commit the fixes, and repeat the affected review round. When the review is clear, publish the task branch and open one pull request. Link the original issue and record the checks, reviewer families, and verification gaps.

## Hand off a step

If quota blocks a run, record the reset time. Give another harness the same brief, recorded base, and current worktree state. Choose a substitute that fits the step and preserves reviewer independence where available. Include any accepted changes and unresolved findings in the handoff. Inspect any saved patch before applying it.

For a weak result, narrow the brief or use a more capable model. After two unsuccessful revisions, bring the specific blocker to the maintainer.

After the pull request merges, use [git-cleanup](.agents/skills/git-cleanup/SKILL.md) to inventory completed worktrees and branches.
