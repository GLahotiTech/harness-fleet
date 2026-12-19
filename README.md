<div align="center">

<img src="docs/assets/logo.svg" width="120" alt="Harness Fleet logo">

# Harness Fleet

**The right AI model for every task, a different one to review it.**<br>
Claude Code, Codex and Antigravity do tasks for each other and review each other's work,<br>
on the subscriptions you already have.

[![CI](https://github.com/GLahotiTech/harness-fleet/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/GLahotiTech/harness-fleet/actions/workflows/ci.yml)
[![License](https://img.shields.io/github/license/GLahotiTech/harness-fleet?style=flat)](LICENSE)
![Ubuntu 26.04](https://img.shields.io/badge/Ubuntu-26.04-E95420?style=flat)

[Quick start](#quick-start) • [Commands](#commands) • [Safety](#safety) • [Guides](docs/cross-model-review.md) • [FAQ](docs/faq.md) • [Architecture](docs/architecture.md)

<br>

<img src="docs/assets/run.svg" width="800" alt="Another AI model works on a copy of your repository and returns a review or a checked patch.">

*[Every step of a run](docs/architecture.md#what-happens-in-a-run)*

</div>

Ask your usual agent for "a second opinion on this branch" or to "have another model do this task". It runs `fleet` for you.

**For you if** you use Ubuntu 26.04 and at least two of [Claude Code][claude], [Codex][codex] and [Antigravity][agy] (`agy`). One is enough to run Fleet, but only a model from another AI lab gives an independent review. macOS and Windows are not supported.

**Used on real work.** More than 2,500 commits have been made with this setup, most of them in a system that handles critical financial data.

**Small on purpose.** Today's best models work out most things themselves, and too many rules, tools and skills [can hold them back](https://vercel.com/blog/we-removed-80-percent-of-our-agents-tools). Fleet adds only what a model cannot give itself: a second view, a sandbox and a check on the result.

## Why

- 🔍 **A model tends to miss its own mistakes.** The assumptions that caused a bug also hide it in review. A model from another AI lab brings different ones.
- 🎯 **Not every task needs your best model.** Give routine work to a cheaper one, and keep the strongest for design and hard problems.
- 🔋 **One subscription runs out while another sits unused.** See who has quota left, and hand a step to another model with one command.
- 🛡️ **A second agent loose in your repository is a risk.** Fleet gives it a copy and checks its patch.

A real example: Claude wrote `fleet update --project`, and a review by Claude passed over a defect. Then Codex found that the command could replace a file that Fleet had not created. See [the fix](https://github.com/GLahotiTech/harness-fleet/commit/4da9efd) and [the review rounds](https://github.com/GLahotiTech/harness-fleet/pull/56).

## Quick start

1. Install the packages Fleet needs, then Fleet itself. The CLIs you want to use must be installed and logged in.

   ```sh
   sudo apt-get update
   sudo apt-get install git jq bubblewrap curl
   curl -fsSL https://raw.githubusercontent.com/GLahotiTech/harness-fleet/main/install.sh -o install.sh
   less install.sh      # read it first
   bash install.sh
   fleet doctor --fix   # checks your computer and prints what to fix
   ```

   If `fleet` is not found, run the `export PATH` line that the installer printed.

2. Set up a project. From then on **your agent edits in worktrees under `.trees/`, not in your main checkout**. You can still edit anything yourself. `fleet init` adds a skill, a guard, permissions and a `.fleet/` directory.

   ```sh
   cd my-project
   fleet init
   ```

3. Read the diff and commit it. Get the commit onto your default branch, and push it if the project has a remote: new worktrees start from there.
4. Open the project in your agent, trust it when asked, and work as usual. When a change is ready, say:

   > Commit this and get a second opinion on the branch from another model.

Or do it yourself. A review needs a branch with at least one commit of its own:

```sh
fleet tree new my-change     # a new branch in .trees/my-change
cd .trees/my-change
# change something and commit it
fleet review codex
```

For an existing branch, check it out and run `fleet review codex` there.

More: [install, update and remove](docs/install.md), [what `fleet init` changes](docs/project-setup.md).

## Commands

`<cli>` is `claude`, `codex` or `agy`.

| | Command | What it does |
| --- | --- | --- |
| 🔍 | `fleet review <cli>` | Finds defects in the branch |
| ⚔️ | `fleet attack <cli>` | Tries to break the change |
| 🧭 | `fleet critique <cli> <plan.md>` | Tests a plan against the code before you build it |
| 🛠️ | `fleet task <cli> <brief.md>` | Does a task in a worktree and returns a checked patch |
| 🤝 | `fleet handoff <cli>` | Runs the last step again on another CLI |
| 🔋 | `fleet quota` | Shows what is left on each subscription |
| 🧠 | `fleet models` | Shows the models and their tiers |
| 🌳 | `fleet tree new <name>` | Makes a worktree for a task |
| 🚨 | `fleet config critical add <glob>` | Marks paths that need a strict review |
| 🩺 | `fleet init`, `fleet doctor` | Sets up a project, checks the computer |
| 📦 | `fleet update`, `fleet uninstall` | For your user account, or with `--project` for a project |

Choose the model with `--tier entry|general|expert|sota` and `--effort low|medium|high`. Reviews, attacks and critiques change no files and run in your main checkout or any worktree. Only a task that writes needs a worktree under `.trees/`. [All commands, options and exit codes](docs/commands.md).

## Safety

**The worker** runs in a sandbox without your home directory. But:

- Its copy holds the Git history and all tracked files, including any secret you committed.
- It can read its own CLI login, and it uses your network. It could send data out or reach services on your computer. Use Fleet only for repositories and tasks you trust.
- An accepted patch lands uncommitted in your worktree. Fleet checks its paths and file types, not whether the code is right. Read it before you run it.

**Your own agent** is stopped from editing your main checkout and files that look secret. That guard covers its edit tools, not shell commands.

[What a worker can see and do](docs/safety.md).

## Good to know

- Runs use the quota of your subscriptions. Fleet refuses to start when almost none is left. It does not switch to another CLI by itself: you or your agent decide.
- Check that your plan allows this use. [What the vendors say](docs/faq.md#can-my-account-be-blocked-for-using-these-clis-this-way).
- Fleet is young and has no tagged release yet.

## More

- Guides: [cross-model code review](docs/cross-model-review.md), [usage limits](docs/usage-limits.md), [safety](docs/safety.md)
- [Project workflow](WORKFLOW.md): from issue to pull request with several models
- [Design](docs/design.md) and [launch plan](docs/plan.md): where Fleet is going
- [Contributing](CONTRIBUTING.md), [security reports](SECURITY.md)

[claude]: https://code.claude.com/docs/en/overview
[codex]: https://github.com/openai/codex
[agy]: https://antigravity.google/docs/cli/tutorial
