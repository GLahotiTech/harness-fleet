# Getting more from your AI subscriptions

[Harness Fleet](../README.md) is a free, open-source tool for Ubuntu 26.04 that runs Claude Code, Codex and Antigravity (`agy`) on your own logins, so that one model can check another's work. It gives you a second view and more use of quota that would sit idle. It does not promise to save money.

## Should I get two $20 AI subscriptions or one bigger one?

Two plans from different AI labs give you two model families, so one can review the other's work, for about $40 a month. One bigger plan, from about $100 a month, gives you more quota from one vendor.

Our advice, which we have not measured: two plans of about $20 suit a mid-sized project. Move to a bigger plan when one tool does most of your work and keeps reaching its limits.

## What do the plans cost?

These are US list prices for monthly billing, checked on 2026-12-20. Taxes may be extra, and prices change, so follow the links before you buy.

| Plan | A month | What it gives Fleet |
| --- | --- | --- |
| [Claude Pro](https://claude.com/pricing) | $20 | Claude Code |
| [ChatGPT Plus](https://learn.chatgpt.com/docs/pricing) | $20 | Codex, with the CLI |
| [Google AI Pro](https://antigravity.google/pricing) | $19.99 | Antigravity with Gemini models and, [not on trials](https://antigravity.google/docs/models), Claude models |
| [Antigravity Individual](https://antigravity.google/pricing) | $0 | Antigravity with smaller Gemini models and a weekly quota |

The bigger plans are [Claude Max](https://claude.com/pricing) ($100), [ChatGPT Pro](https://learn.chatgpt.com/docs/pricing) (from $100) and [Google AI Ultra](https://antigravity.google/pricing) (from $99.99).

## Which subscriptions work well together?

Any two that give you models from different AI labs, and with Google AI Pro one subscription can be enough.

- **Claude Pro and ChatGPT Plus.** Write with one and review with the other.
- **Google AI Pro alone.** Antigravity runs Gemini and Claude models. Fleet has not yet run this with the real `agy`: see the next question.
- **Your main plan and free Antigravity.** A Claude Pro or ChatGPT Plus user can add Gemini reviews at no cost. The free plan [has no Gemini Neon](https://antigravity.google/docs/models) and no Claude, so do not count on it for `fleet attack` or [strict reviews](commands.md#strict-reviews), which need a stronger model.

## Can one Google AI Pro subscription review code with a different model?

Yes: Antigravity on a paid Google AI Pro plan offers Gemini and Claude models, so a Claude model can review what Gemini wrote, and the other way round. You do not need a second harness.

**This setup has not yet been run with the real `agy`.** Fleet accepts these model names and its tests use a stand-in CLI.

Name the reviewing model in every command, because your project can change the defaults:

| Work written by | Review | Strict review |
| --- | --- | --- |
| Gemini | `fleet review agy --model claude-sonnet-5-5` | `fleet review agy --model claude-opus-5-5 --strict` |
| Claude | `fleet review agy --model gemini-4-hydrogen` | `fleet review agy --model gemini-4-neon --strict` |

- Fleet adds the effort to these model names: `medium`, or `high` for a strict review.
- Commit first. A review reads your branch against the default branch, or against `--base <ref>`.
- A change to a [critical path](commands.md#strict-reviews) is always a strict review, so use the strict column. A strict review is one of two: run both commands of that column on the same commit. Fleet ends each by suggesting another CLI; with Antigravity only, run the other command instead.
- `fleet init` may offer to install a second harness. You can say no.
- The limits of one plan: one vendor and one login, so an outage or an account problem stops both families. There are [no Claude models](https://antigravity.google/docs/models) on the Free or Google AI Plus plans, or on a Google AI Pro trial.

## Can Codex review code that Claude Code wrote?

Yes: commit the work and run `fleet review codex`. Codex reads the branch in a [sandbox](safety.md) and returns a list of defects, and `fleet review claude` does it the other way round. [Cross-model review](cross-model-review.md).

## What if one subscription reaches its limit?

Run `fleet quota` to see what is left, then give the work to a subscription that still has room. `fleet handoff <cli>` repeats the last Fleet step of this checkout on a CLI other than the one that ran it, from the beginning: after a step on Claude, `fleet handoff codex`. Your own chat does not move. [Usage limits](usage-limits.md).

For a review, pick a model family that did not write the work. With Antigravity only, `fleet handoff` cannot change the model family. For a task, run your command again with `--model` naming a model of the other family. For a review, wait for the reset, because the other family is the one that wrote the work. Antigravity [counts Gemini and Claude quota separately](https://antigravity.google/docs/models).

## Will I be charged extra when the included quota runs out?

That depends on your settings with the vendor, so check them. Each of these plans can be set up to use paid credits after the included quota:

- Claude: [usage credits](https://support.claude.com/en/articles/12429409-manage-usage-credits-for-paid-claude-plans), billed at API rates once you turn them on.
- ChatGPT: [credits](https://learn.chatgpt.com/docs/pricing), which eligible requests can use automatically if you have them.
- Google AI Pro: [AI credit overages](https://antigravity.google/docs/plans), which you can switch off.

Fleet checks the limits a CLI reports before a run starts. It is not a spending cap: a run can pass a limit half way.

## How do I use less quota?

Use the lowest [model tier](commands.md#models-tiers-and-effort) that can do the job, keep the default `medium` effort, and give the worker a narrow brief. A review is extra work that uses quota too, so spend it where a mistake would cost more. [More ways](usage-limits.md#spend-less-in-the-first-place).

## Is this allowed, and where does my code go?

Check the terms of your plan: the FAQ links [what the vendors say](faq.md#can-my-account-be-blocked-for-using-these-clis-this-way). Your code goes to the vendor of each CLI you run, so check that your project allows that, and read [what a worker can see](safety.md).
