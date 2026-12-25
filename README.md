<div align="center">

<img src="docs/assets/logo.svg" width="120" alt="Harness Fleet logo">

# Harness Fleet

**Your AI coding harnesses, working as one team and checking each other's work.**<br>
Works today with Claude Code, Codex and Antigravity; support for more is [planned](https://github.com/glahoti/harness-fleet/issues/83).<br>
With models from different AI labs, one can catch what another misses, on the subscriptions you already have.

[![CI](https://github.com/glahoti/harness-fleet/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/glahoti/harness-fleet/actions/workflows/ci.yml)
[![License](https://img.shields.io/github/license/glahoti/harness-fleet?style=flat)](LICENSE)
![Ubuntu 26.04](https://img.shields.io/badge/Ubuntu-26.04-E95420?style=flat)

[Why](#why-use-it) • [Quick start](#quick-start) • [Safety](#safety) • [Commands](#commands) • [Guides](docs/cross-model-review.md) • [FAQ](docs/faq.md) • [Architecture](docs/architecture.md)

<br>

<img src="docs/assets/run.svg" width="800" alt="Another AI model works on a copy of your repository and returns a review or a checked patch.">

*[Every step of a run](docs/architecture.md#what-happens-in-a-run)*

</div>

Harness Fleet is a free, open-source command-line tool that lets Claude Code, Codex and Antigravity review each other's code and do tasks for each other, in a sandbox.

Ask your usual agent for "a second opinion on this branch" or to "have another model do this task". It runs `fleet` for you.

## Why use it

- 🔍 **Catch what your agent misses.** A model from another AI lab can [review, attack or critique](docs/cross-model-review.md) its work.
- 🤝 **Set up each project once for all your agents.** `fleet init` gives them one skill, one instruction block, one set of [review rules](docs/project-setup.md#your-own-review-rules) and one edit guard that keeps their edit tools out of your main checkout ([its limits](#safety)).
- 🔋 **Use the quota you pay for before it expires.** [`fleet quota`](docs/usage-limits.md) ranks your subscriptions, the one about to reset first, and keeps a reserve for the chat you are in. When one runs out, `fleet handoff` repeats the last Fleet run on another CLI.
- 🔑 **Use the subscriptions you already have.** Fleet uses your CLI logins; [API keys do not work today](docs/faq.md#can-i-use-my-claude-chatgpt-and-google-subscriptions-or-do-i-need-api-keys).
- 🎯 **Decide which models each harness may run.** [One list](docs/commands.md#change-the-model-list) names the models and efforts for routine, hard and top-tier work. Fleet refuses everything else, and the strongest models run only with an explicit `--sota`.
- 🏁 **Reviews that end.** The [workflow](WORKFLOW.md#review-and-open-the-pull-request) your agents get reviews finished batches, fixes in one go, and hands what is still open to you after a fixed number of rounds.

Also: a second agent works [on a copy of your project](docs/safety.md), and paths you mark get [strict reviews](docs/commands.md#strict-reviews).

A real example: Claude's review of its own `fleet update --project` passed over a defect. Codex found that the command could replace a file that Fleet had not created ([fix](https://github.com/glahoti/harness-fleet/commit/4da9efd), [review rounds](https://github.com/glahoti/harness-fleet/pull/56)).

**Used on real work.** This workflow has helped build financial systems that are used for investing. It built this project too.

**Small on purpose.** Today's best models work out most things themselves, and too many rules, tools and skills [can hold them back](https://vercel.com/blog/we-removed-80-percent-of-our-agents-tools). Fleet adds only what a model cannot give itself: a second view, a sandbox and a check on the result.

## Requirements

You need Ubuntu 26.04 and [Claude Code][claude], [Codex][codex] or [Antigravity][agy] (`agy`). An independent review needs a model from another AI lab: from a second one of these, or from [Antigravity on a paid Google AI Pro plan](docs/subscriptions.md#can-one-google-ai-pro-subscription-review-code-with-a-different-model). Your project must use Git; a remote is optional.

macOS and Windows are not supported yet.

No harness yet? Install one from the links above, or see how [`fleet init` helps](docs/install.md#set-up-your-harnesses). Want another harness? [Ask for yours](https://github.com/glahoti/harness-fleet/issues/83).

## Quick start

1. Install Fleet:

   ```sh
   curl -fsSL https://raw.githubusercontent.com/glahoti/harness-fleet/main/install.sh | bash
   ```

   It names missing Ubuntu packages. Want to read it first? [Download it](docs/install.md#install).

2. Set up your project:

   ```sh
   cd my-project
   fleet init
   ```

   It checks your computer and offers to log in to your harnesses. Add another later with `fleet init codex`, `claude` or `agy`.

   From then on **your agent edits in worktrees under `.trees/`, not in your main checkout**. You can still edit anything yourself.

3. Read the new files, commit them to your default branch, and push if you have a remote. Agents work in [new task folders](docs/commands.md#where-to-run-them), and those only get committed files.
4. Open the project in your agent, trust it when asked, and work as usual. When a change is ready, say:

   > Commit this and get a second opinion on the branch from another model.

Or by hand. A review needs a branch with a commit of its own:

```sh
fleet tree new my-change     # a new branch in .trees/my-change
cd .trees/my-change
# change something and commit it
fleet review codex
```

More: [install, update and remove](docs/install.md), [what `fleet init` changes](docs/project-setup.md).

## Safety

**An agent that Fleet starts** runs in a sandbox without your home directory. But:

- That agent's copy holds the Git history and all tracked files, including any secret you committed.
- The agent can read its own CLI login, and it uses your network. It could send data out or reach services on your computer. Use Fleet only for repositories and tasks you trust.
- A patch that Fleet accepts lands uncommitted in your worktree. Fleet checks its paths and file types, not whether the code is right. Read it before you run it.

**Your own agent** gets the [edit guard](docs/project-setup.md#the-edit-guard), not the sandbox. In all three harnesses it stops edit tools from changing your main checkout (except ignored notes in `.trees/`) or secret-looking files. Claude Code and Codex must trust the project first. It does not see shell commands.

[What a worker can see and do](docs/safety.md).

## Commands

`<cli>` is `claude`, `codex` or `agy`.

| Command | What it does |
| --- | --- |
| `fleet review <cli>` | Finds defects in the branch |
| `fleet attack <cli>` | Tries to break the change |
| `fleet critique <cli> <plan.md>` | Tests a plan against the code before you build it |
| `fleet task <cli> <brief.md>` | Does a task in a worktree and returns a checked patch |
| `fleet handoff <cli>` | Runs the last step again on another CLI |
| `fleet quota` | Shows what is left on each subscription, and which to use first |
| `fleet models` | Shows the models and efforts that may run, by tier |
| `fleet tree new <name>` | Makes a worktree for a task |
| `fleet config critical add <glob>` | Marks paths that need a strict review |
| `fleet init`, `fleet doctor` | Sets up a project and your harnesses, checks both |
| `fleet update`, `fleet uninstall` | For your user account, or with `--project` for a project |

Choose the model with `--tier entry|general|expert|sota` and `--effort low|medium|high`, or name one with `--model`. A SOTA model also needs `--sota`, and `xhigh` runs only with `--effort xhigh`. Reviews, attacks and critiques change no files and run in your main checkout or any worktree. Only a task that writes needs a worktree under `.trees/`. [All commands, options and exit codes](docs/commands.md).

## Good to know

- Runs use the quota of your subscriptions. Fleet refuses to start when almost none is left. It never switches CLI by itself.
- Check that your plan allows this use. [What the vendors say](docs/faq.md#can-my-account-be-blocked-for-using-these-clis-this-way).
- Fleet is young and has no tagged release yet.

## More

- Guides: [getting more from your AI subscriptions](docs/subscriptions.md), [cross-model code review](docs/cross-model-review.md), [usage limits](docs/usage-limits.md)
- [Fleet compared](docs/alternatives.md) with the Codex plugin for Claude Code, Antigravity plugins and others
- [Project workflow](WORKFLOW.md): from issue to pull request with several models
- [Roadmap](docs/plan.md): where Fleet is going
- [Contributing](CONTRIBUTING.md), [security reports](SECURITY.md)

[claude]: https://code.claude.com/docs/en/overview
[codex]: https://github.com/openai/codex
[agy]: https://antigravity.google/docs/cli/tutorial
