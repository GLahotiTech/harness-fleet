# Cross-model code review: let another AI check the work

One model writes the code, and a model of another family reviews it: Claude (Anthropic), GPT (OpenAI) or Gemini (Google). This guide shows how to do that with Claude Code, Codex and Antigravity.

## Why another model family

Different reviewers can find different defects, so a second family adds a second view. It is not shown to be a better reviewer than the first model in a new session, it still misses things, and some of its findings are wrong. It adds to your tests and your own reading and does not replace them.

### What research shows

The results are mixed. These are two preprints or workshop papers on particular models and tasks, not on Fleet.

- [When Does a Second Model Help?](https://arxiv.org/abs/2610.01471) (single author, 2026): 150 errors planted in 30 files written by a Claude model (code, tutorials and talk scripts, in Korean). The strongest reviewer of another family did not score significantly differently from the writer's model in a new session, and on the code files the writer's model scored higher. Both together found 56.7% of the errors, against 42.7% for two reviews by the writer's model. That was not significantly more than two reviews by the strongest other model, so the gain may come from that model's strength and not from its family. A small model of another family was no better.
- [Cross-Model LLM Code Review](https://arxiv.org/abs/2607.21656) (2026): 116 competitive programming tasks, with Claude Opus 4.7 and GPT-5.5. Opus reviewing GPT's solutions raised the pass rate from 71.6% to 89.7% (GPT reviewing its own: 84.5%). GPT reviewing Opus's solutions lowered it from 91.4% to 82.8%. The reviewer rewrote the solution without running it. A Fleet reviewer only reports findings, which you check, and this study did not test that or work on a repository.

So a weaker reviewer can do harm if its findings are taken on trust. Choose a capable one and check what it says.

## Pick the reviewer

Count the **model family**, not the tool. Antigravity runs Gemini and Claude models. A Claude model in Antigravity that reviews code written by Claude, in any tool, is the same family.

| Written by | Reviewers of another family |
| --- | --- |
| Claude, in Claude Code or Antigravity | `fleet review codex`, or `fleet review agy --model gemini-helium` |
| GPT, in Codex | `fleet review claude`, `fleet review agy --model claude-sonnet-5-5`, or `fleet review agy --model gemini-helium` |
| Gemini, in Antigravity | `fleet review claude`, `fleet review codex`, or `fleet review agy --model claude-sonnet-5-5` |

Among these, take the first in the ranking of `fleet quota`. The model names are those Fleet ships with; `fleet models` shows the list in your project, which may differ.

## With Antigravity alone

One harness can be enough, because it runs two families. This path has not yet been run with the real `agy` ([#41](https://github.com/glahoti/harness-fleet/issues/41)).

Name the reviewer's model in both directions.

```bash
fleet review agy --model claude-sonnet-5-5    # Gemini wrote it
fleet review agy --model gemini-helium        # Claude wrote it
```

`--effort` works as with the other CLIs: Fleet adds it to the name, so `--model gemini-4-neon --effort high` runs `gemini-4-neon-high`, and without it the effort is medium, or high for a strict review. [Full names work too](commands.md#models-tiers-and-effort).

Without `--model`, Fleet's list picks a Gemini model, also with `--tier` or `--effort`, but a project's [own list](commands.md#change-the-model-list) can change that. So name the model every time. For [critical paths](commands.md#strict-reviews), or with `--strict`, a review needs an Expert model at high effort, and each of these commands is one of the strict reviews:

```bash
fleet review agy --model claude-opus-5-5 --effort high --strict
fleet review agy --model gemini-4-neon --effort high --strict
```

`fleet handoff` cannot move a step from one family to the other, because it refuses the CLI that ran it ([#102](https://github.com/glahoti/harness-fleet/issues/102)). Run the command again with the other `--model` and the same options, such as `--base` and `--goal`.

## Review a branch

Commit your work, then:

```bash
fleet review codex
```

Or ask your agent, in a project [set up with `fleet init`](project-setup.md): "Get a second opinion on this branch from another model." It picks the reviewer, waits, and brings you the findings.

The reviewer reads the branch against your default branch. `--base <ref>` compares with something else, and `--goal <text>` says what the change should do.

## Check a plan before any code exists

A wrong plan costs more than a wrong line. Write the plan and the alternatives to a file:

```bash
fleet critique codex plan.md
```

The critic reads the plan against your code as it is now, uncommitted files included, and returns gaps.

## Attack a risky change

`review` looks for defects. `attack` tries to make the change fail, with a stronger model:

```bash
fleet attack codex -- 'What happens when two requests arrive at once?'
```

For paths where a mistake is expensive, such as login or payments, ask for [strict reviews](commands.md#strict-reviews).

## Use the findings

1. Check each finding against the code. Reviewers can be wrong.
2. Fix what is confirmed, run your tests and commit.
3. Review again if the fix was not small. Set a limit: this project allows two more rounds after the first review of a fix, and then a person decides.

## Teach the reviewer your rules

Write what matters in your project to `.fleet/prompts/review.md`, for example "every database change needs a migration". Fleet adds it to each review once it is on your default branch. [More about review rules](project-setup.md#your-own-review-rules).

The [project workflow](../WORKFLOW.md) shows how this project combines plans, critiques and reviews.
