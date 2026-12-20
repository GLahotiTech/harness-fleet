# Frequently asked questions

Harness Fleet lets Claude Code, Codex and Antigravity do tasks for each other and review each other's work. New here? Start with the [README](../README.md).

## Reviews and quality

### How do I get Codex to review code that Claude Code wrote?

Commit the work and run `fleet review codex` on the branch. Codex reads the changes in a sandbox and returns a list of defects. The other way round it is `fleet review claude`. In a project set up with `fleet init` you can also ask your agent for "a second opinion from another model". [Cross-model review](cross-model-review.md).

### Is a review by a different AI model better than asking the same one again?

Not necessarily better, but different reviewers can find different defects, and the research is mixed. In [one preprint](https://arxiv.org/abs/2610.01471) with planted errors, one review by the writer's model and one by another found more than two by the writer's model, but a strong reviewer of another family was not significantly better on its own. In [a study of programming puzzles](https://arxiv.org/abs/2607.21656), where the reviewer rewrote the solution, a stronger second model helped and a weaker one made results worse. Both are small and specific: [what they tested](cross-model-review.md#what-research-shows). In this project, Codex found [a defect](https://github.com/glahoti/harness-fleet/commit/4da9efd) that a review by Claude, the writer, had passed over.

### Does the reviewer have to be another tool?

No. It has to be another model family. Antigravity runs Gemini and Claude models, so it can review its own work if you name a model of the other family, such as `fleet review agy --model claude-sonnet-5-5` for code that Gemini wrote. This has not yet been run with the real `agy` ([#41](https://github.com/glahoti/harness-fleet/issues/41)). [With Antigravity alone](cross-model-review.md#with-antigravity-alone).

### Can I merge when two AI models agree that the code is fine?

Agreement is not proof. Two models can miss the same bug, and neither knows everything you want. Run your tests and read the change. For risky parts such as login or payments, `fleet attack` and [strict reviews](commands.md#strict-reviews) look harder.

### Can another AI check my plan before any code is written?

Yes. Save the plan to a file and run `fleet critique codex plan.md`. The critic compares it with your code and returns gaps. This is often the cheapest moment to find a mistake.

## Quota and cost

### Should I get two $20 AI subscriptions or one bigger one?

Two plans from different AI labs let one model family review the other's work; one bigger plan gives more quota from one vendor. For a mid-sized project we would start with two, which is advice and not a measured result. [Plans and prices](subscriptions.md).

### Is one Google AI Pro subscription enough for a review by another model?

A paid plan offers both Gemini and Claude models in Antigravity, so one can review the other; trials have no Claude. Fleet has not yet run this setup with the real `agy`. [The commands](subscriptions.md#can-one-google-ai-pro-subscription-review-code-with-a-different-model).

### Claude Code hit its usage limit. Can Codex or Antigravity take over?

Yes, with a short brief. `fleet quota` shows who has quota left. `fleet task codex brief.md` gives the work to Codex, and `fleet handoff codex` repeats a Fleet step that was refused or failed. The conversation itself does not move, and nothing switches by itself. [Usage limits](usage-limits.md).

### How do I use cheaper models for simple tasks and save the best one for hard work?

Choose a tier for each run: `--tier entry` for lookups and mechanical edits, `general` for routine code, `expert` for design and hard bugs. Each tier maps to a model of the CLI you name, and your project can change the list. [Models and tiers](commands.md#models-tiers-and-effort).

### Can I use my Claude, ChatGPT and Google subscriptions, or do I need API keys?

Fleet uses the login that each CLI already has, so your subscriptions work. API keys do not work today. You need one CLI to start, and two model families for independent reviews.

### What does it cost?

Fleet is free and open source (Apache 2.0). Each run uses quota of the subscription it runs on. `fleet quota` shows what is left. Small branches and narrow briefs give the model less to read.

### Can my account be blocked for using these CLIs this way?

Only the vendor can answer that for your plan. Fleet starts each vendor's own, unmodified CLI with your login, and gives the login to nothing else. This is what their pages said on 2026-12-19:

- **Antigravity** [permits](https://antigravity.google/docs/faq/) running its unmodified CLI in headless mode and calling it from another agent tool. It forbids using its logins inside other software.
- **Claude Code** [documents](https://code.claude.com/docs/en/headless) running without a terminal session. Its [terms page](https://code.claude.com/docs/en/legal-and-compliance) says that plan limits "assume ordinary, individual usage". It does not say where that ends.
- **Codex** [documents](https://learn.chatgpt.com/docs/non-interactive-mode) `codex exec`, which uses the saved login. OpenAI recommends API keys for automation such as CI.

Use your own account for your own work, and read the current terms.

## Safety and privacy

### How do I let an AI agent work without permission prompts and without risking my repository?

Give it a copy instead of the original. Fleet runs the agent in a sandbox on a temporary copy, without your home directory. It checks the patch and applies it, uncommitted, to a separate worktree. The network stays open, so use it for code you trust. [Safety](safety.md).

### Can an AI coding agent read my `.env` file and other secrets?

A Fleet worker does not get files that Git ignores, and new files with names like `.env` are not copied to it. It can read any secret that was ever committed, and its own login. So keep secrets out of Git, and list your secret files in `.gitignore`. [The exact rules](safety.md#secrets).

### Where does my code go?

To the vendor of the CLI you name, as when you use that CLI directly. Fleet has no server and no telemetry. Before you add a second vendor, check that your company allows it.

## Daily use

### How do I run several coding agents at once without conflicts?

Give each one its own Git worktree. `fleet tree new <name>` makes one on a new branch, and `fleet task` works in it. Reviews never change your files, so they can run beside anything. Several runs of the same CLI can overlap too, and share its quota.

### Why does my agent no longer edit my main checkout?

`fleet init` installs a guard that refuses it, so that an agent's unfinished work never mixes with yours. Your agent should run `fleet tree new <name>` and work there. `fleet uninstall --project` removes the guard. [The edit guard](project-setup.md#the-edit-guard).

### Why was my run refused?

Most often the quota is too low, a login ends too soon, or the work is not committed. The message says which. [All reasons and what to do](commands.md#why-a-run-was-refused).

### Does it work on macOS or Windows?

No. Only Ubuntu 26.04 is supported, because the sandbox needs Linux. macOS is [planned but paused](https://github.com/glahoti/harness-fleet/issues/40). Your project can use any programming language, but a worker does not get ignored dependencies such as `node_modules`. [What it gets](commands.md#tasks-and-critiques).

### Can Fleet work with documents and images, not only code?

Yes, in a Git project. In [a small trial](https://github.com/glahoti/harness-fleet/issues/85), Claude Code and Codex workers read and changed Word, Excel, PDF and PNG files in the sandbox, with scripts and the tools installed system-wide on that computer, such as LibreOffice. Libraries installed only in your home directory are not there. A worker may rebuild a file instead of editing it in place, so open the result before you keep it. Antigravity is [not tried yet](https://github.com/glahoti/harness-fleet/issues/96).

Git shows these files only as changed, and a review can miss what changed inside them ([#95](https://github.com/glahoti/harness-fleet/issues/95)). In the trial, a Codex review found none of four planted errors without the rule below, and all four with it. Add it to your [review rules](project-setup.md#your-own-review-rules):

```markdown
Git shows Word, Excel, PDF and image files only as "binary files differ". For each changed one, extract the old version with `git show <base>:<path>` into /tmp, read the text or view the image of both versions, and compare every difference with what the commit messages say was meant to change.
```

### Can Fleet use OpenCode, Pi or another harness?

Not today. Fleet runs Claude Code, Codex and Antigravity. Support for more, such as OpenCode and Pi, is planned. [Ask for yours](https://github.com/glahoti/harness-fleet/issues/83).

### How do I remove it completely?

Run `fleet uninstall --project` in each project, then `fleet uninstall`. Files you edited and your worktrees stay. [What is left](project-setup.md#remove-fleet-from-a-project).

## Still stuck?

Run `fleet doctor --fix`, then [open an issue](https://github.com/glahoti/harness-fleet/issues). For a security problem, follow [Security](../SECURITY.md).
