# Cross-model code review: let another AI check the work

One model writes the code, and a model from another AI lab reviews it. This guide shows how to do that with Claude Code, Codex and Antigravity.

## Why another model

A model that reviews its own code starts from the assumptions it wrote the code with. A new session helps a little, but it is still the same model. A model from another lab was trained differently and makes other mistakes, so it has a better chance to see what the first one missed. It still misses things, and some of its findings are wrong. It adds to your tests and your own reading and does not replace them.

Count the **model family**, not the tool. Antigravity can also run Claude models. A Claude model in Antigravity that reviews code from Claude Code is not an independent review.

| Written by | Good reviewers |
| --- | --- |
| Claude Code | `codex`, or `agy` with its default Gemini models |
| Codex | `claude` or `agy` |
| Antigravity with Gemini | `claude` or `codex` |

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
3. Review again if the fix was not small. Set a limit: this project stops after three rounds.

## Teach the reviewer your rules

Write what matters in your project to `.fleet/prompts/review.md`, for example "every database change needs a migration". Fleet adds it to each review once it is on your default branch. [More about review rules](project-setup.md#your-own-review-rules).

The [project workflow](../WORKFLOW.md) shows how this project combines plans, critiques and reviews.
