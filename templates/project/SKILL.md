---
name: fleet
description: Get a second opinion from another AI model. Use for plain requests such as "second opinion", "critique this plan", "review this branch", "check my work", "attack this change" or "have another model do this task". Runs Claude, Codex or Antigravity workers through the fleet command.
---

# Fleet

`fleet` runs Claude Code, Codex and Antigravity (`agy`) as headless workers in a sandbox, so one model can write and a model of another family can review.

## When to use it

- Someone asks for a second opinion, a critique of a plan or design, a review of a branch, or an attack on a change.
- You finished a change and need a review before you open a pull request.
- A task should be done by another model, with the result checked by you.

## Choose the reviewer by model family

For a second opinion, pick a model of another family than the one that wrote the work. The tool does not matter.

1. Find the family of the model that did the writing: Claude (Anthropic), GPT (OpenAI) or Gemini (Google). If that model is you, use your own model, not the tool you run in: Antigravity (`agy`) runs Gemini and Claude models.
2. Pick another family. `claude` runs Claude models and `codex` runs GPT models. `agy` runs both, so it can review its own harness's work: name its model with `--model` on every run. Without it, Fleet's list picks a Gemini model, but a project's `.fleet/tiers` can change that. Fleet adds the effort to an `agy` name: `--model gemini-4-neon --effort high` runs `gemini-4-neon-high` (default medium, high for a strict review), and full names work too.
3. Prefer a model with quota left (`fleet quota`). Run `fleet doctor` to see which CLIs are installed, and `fleet models` to see the models, because a project can change the list.

| Written by | Reviewer |
| --- | --- |
| Claude, in Claude Code or `agy` | `fleet review codex`, or `fleet review agy --model gemini-4-hydrogen` |
| GPT | `fleet review claude`, or `fleet review agy` with `--model claude-sonnet-5-5` or `--model gemini-4-hydrogen` |
| Gemini, in `agy` | `fleet review claude`, `fleet review codex`, or `fleet review agy --model claude-sonnet-5-5` |

So a Claude writer never counts a Claude model in `agy` as a second family, and a Gemini writer never runs `fleet review agy` without naming a Claude model. If more than one family wrote the work, pick one that wrote none of it, or say in your report that none was available. `--model` works the same way on `critique`, `task` and `attack` (`attack` needs an Expert model).

A strict review (`--strict`, or a diff that changes a critical path) needs an Expert model at high effort, so the `--model` names above are refused (`claude` and `codex` pick a strict model themselves). With `agy`, use `fleet review agy --model claude-opus-5-5 --effort high --strict` or `fleet review agy --model gemini-4-neon --effort high --strict`.

## Commands

```bash
fleet tree new <name> [base]                  # new worktree .trees/<name> on branch task/<name>
fleet review <claude|codex|agy> [--base <ref>] [--goal <text>] [--strict]
fleet attack <claude|codex|agy> [--base <ref>] [--goal <text>] [--] [focus text]
fleet critique <claude|codex|agy> <plan.md>   # test a plan against the code, uncommitted files included
fleet task <claude|codex|agy> <brief.md> [--read-only]
fleet models                                  # the models, tiers and defaults, with this project's changes
fleet quota                                   # the limits left on each CLI and the tiers they affect; no model is called
fleet config critical <add|rm|ls> [<glob>]     # paths that need a strict review, in .fleet/config
fleet handoff <claude|codex|agy> [--from <cli>] [--sota]   # run the saved step of the last run on another CLI
fleet doctor
```

- `review`, `attack`, `critique` and `task --read-only` run right where you are, in the primary checkout or a worktree, and leave it unchanged. A `task` that writes runs only in a linked worktree under `.trees/`: make it with `fleet tree new`, and do not edit files in the primary checkout.
- `review` and `attack` read the COMMITTED changes against the base (default: the default branch, that is origin/HEAD, else main, else master). Commit first: uncommitted work is not reviewed (the run warns how many paths it skips), and a branch with no changes is refused.
- `review` looks for defects. `attack` tries to break the change; use it for risky changes.
- `task` runs a worker on a brief and returns a patch. `--read-only` makes it answer without changing files.
- `critique` takes a plan file and returns concrete gaps in it. It sees the checkout as it is now, uncommitted and new files included. Use it before you build.
- `--tier entry|general|expert|sota` and `--effort low|medium|high` choose the model and effort on `task`, `review`, `attack` and `critique`. Defaults: General (Expert for `attack`) at medium effort. `--model <name>` names one model of the list instead (it wins over `<CLI>_MODEL`, and a contradicting `--tier` is refused). SOTA also needs `--sota`; ask the maintainer first. `.fleet/tiers` changes the model list.
- A `review` whose diff changes a critical path of `.fleet/config`, or that has `--strict`, runs an Expert model at high effort and prints the paths that caused it; a lower tier or effort is refused. A strict review ends by asking for a second one from another family: run it. The hint names `claude` or `codex`; the other family in `agy` counts too. `fleet config critical add|rm|ls <glob>` edits the list in this checkout, and a change counts once it is merged. Do not edit `.fleet/config` to avoid a strict review.
- `handoff` takes the step that the newest run saved (or that of `--from`), shows how it ended, and runs it on the CLI you name at the same tier, with the same brief, base, goal and focus. Use it when a run is refused for quota or login. It does not check the writer's family: before you hand off a review, make sure the new model is of another one. It cannot switch family inside `agy`: run the command again with another `--model` and the same options (`--base`, `--goal`, `--strict`). The same CLI is refused, SOTA needs `--sota` again, and a read-only task stays read-only. An effort that was not chosen follows the new CLI's default.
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

For a `critique`, put the plan and the alternatives in the plan file and ask for concrete gaps with file and line references.

## Use the result

- Check each finding against the code before you act on it. Reviewers can be wrong.
- Fix what is confirmed, run the project's checks, commit, and review again if needed.
- For a `task` patch, read it before you run it. A refused patch is saved and its path is printed; inspect that file.
- Report what you did not verify.

The project's own review rules are in `.fleet/prompts/`. Fleet adds them to its prompts for `review`, `attack` and `critique`. It reads them from the base commit, and for `critique` from the default branch.
