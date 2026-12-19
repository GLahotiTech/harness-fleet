---
name: fleet
description: Get a second opinion from another AI model. Use for plain requests such as "second opinion", "critique this plan", "review this branch", "check my work", "attack this change" or "have another model do this task". Runs Claude, Codex or Antigravity workers through the fleet command.
---

# Fleet

`fleet` runs Claude Code, Codex and Antigravity (`agy`) as headless workers in a sandbox, so one model can write and a different one can review.

## When to use it

- Someone asks for a second opinion, a critique of a plan or design, a review of a branch, or an attack on a change.
- You finished a change and need a review before you open a pull request.
- A task should be done by another model, with the result checked by you.

Pick a worker CLI from a different model family than the one that wrote the work: `claude` is Anthropic, `codex` is OpenAI, `agy` is Google (it can also run Claude models, which count as Anthropic). If you are Claude, pick `codex` or `agy`. If you are Codex, pick `claude` or `agy`. Run `fleet doctor` to see which CLIs are installed.

## Commands

```bash
fleet tree new <name> [base]                  # new worktree .trees/<name> on branch task/<name>
fleet review <claude|codex|agy> [--base <ref>] [--goal <text>]
fleet attack <claude|codex|agy> [--base <ref>] [--goal <text>] [--] [focus text]
fleet task <claude|codex|agy> <brief.md> [--read-only]
fleet models                                  # the models, tiers and defaults, with this project's changes
fleet quota                                   # the limits left on each CLI and the tiers they affect; no model is called
fleet doctor
```

- Workers run only in a linked worktree under `.trees/` of the primary checkout. Run `fleet review`, `attack` and `task` from inside one. Make it with `fleet tree new`. Do not edit files in the primary checkout.
- `review` and `attack` read the COMMITTED changes against the base (default: the default branch, that is origin/HEAD, else main, else master). Commit first. Uncommitted work is not reviewed.
- `review` looks for defects. `attack` tries to break the change; use it for risky changes.
- `task` runs a worker on a brief and returns a patch. `--read-only` makes it answer without changing files; use it to critique a plan (put the plan in the brief).
- `--tier entry|general|expert|sota` and `--effort low|medium|high` choose the model and effort on `task`, `review` and `attack`. Defaults: General (Expert for `attack`) at medium effort. SOTA also needs `--sota`; ask the maintainer first. `.fleet/tiers` changes the model list.
- A run takes minutes. Use a long timeout or run it in the background and wait for it. Do not start the same run twice.

## Write a brief

Make it self-contained, because the worker sees only the brief and the repository:

```markdown
## Goal
The outcome, and the state of the work now.

## Context and scope
The base commit, the files that matter, what may change.

## Acceptance scenarios
Inputs, expected behavior and commands that check it.

## Return
Findings or changes, the checks it ran and what it could not verify.
```

For a plan critique, put the plan and the alternatives in the brief and ask for concrete gaps with file and line references.

## Use the result

- Check each finding against the code before you act on it. Reviewers can be wrong.
- Fix what is confirmed, run the project's checks, commit, and review again if needed.
- For a `task` patch, read it before you run it. A refused patch is saved and its path is printed; inspect that file.
- Report what you did not verify.

The project's own review rules are in `.fleet/prompts/`. Fleet adds them to its prompts for `review` and `attack`, and reads them from the base commit.
