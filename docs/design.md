# Fleet design

Status: **planned**. This page describes the product we are building toward. What works today is in the [README](../README.md), [Commands](commands.md) and [Project workflow](../WORKFLOW.md). The build order and open questions are in the [Launch plan](plan.md).

## What Fleet is

Fleet gives the agent you already use a second opinion from another AI lab, on plans you already pay for.

You keep working in Claude Code, Codex, or Antigravity (`agy`). When the agent needs a plan critiqued, a diff reviewed, or a step handed off because quota ran out, it calls `fleet`. Fleet runs a different vendor's CLI as a boxed worker on a throwaway copy of the repository and returns findings or a checked patch.

Why it works:

- **Independence beats raw strength.** Models from different labs make different mistakes. A General-tier model from another vendor catches defects that the author's model is blind to.
- **Use quota you already pay for.** A consumer plan from a second vendor becomes a critic for your main harness. Tier rules spend frontier quota only where it matters.
- **Keep working when quota runs out.** A stand-in from another vendor picks up the same brief at the same tier.
- **Safe to delegate.** Each worker runs in a sandbox on a disposable copy. Fleet checks every returned patch before it touches your worktree.

More than 2,500 commits have been made with this setup, most of them in a private production system that handles critical financial data.

## Concepts

| Term | Meaning |
| --- | --- |
| Orchestrator | The interactive session you work in (Claude Code, Codex, or `agy`). It owns the plan, briefs, commits, and pull requests. |
| Worker | A headless, boxed CLI run started by `fleet`. It returns findings or a patch. It never commits, pushes, or opens a pull request. |
| Family | The lab behind a model: Claude, GPT, or Gemini. A harness can offer models from several families, such as `agy`'s Claude pool. Reviewer independence counts families, not harnesses. |
| Tier | Entry, General, Expert, or SOTA: how capable a model is. Effort is separate. Every allowed model belongs to one tier. See [Model tiers](#model-tiers). |
| Stand-in | A model in the same tier on another CLI that takes over a step when the chosen CLI's quota is low. |
| Brief | A self-contained Markdown task for a worker: goal, context and scope, acceptance scenarios, and the return format. |
| Critical paths | An opt-in list of path globs (payments, auth, or money code, for example). A diff that touches these paths gets the strict review. |
| Patch gate | Fleet's checks on a worker's patch before it is applied. Fleet refuses dotfiles (including `.fleet/`), instruction files, symlinks, ignored files, and a worktree that changed during the run. |

## How people use it

1. Install Fleet once per user (see [Install](#install)).
2. Run `fleet init` in a project. It checks the computer, writes the project integration for you to commit, and shows which vendor CLIs are installed and logged in. It offers to log in to them or install them.
3. Work in your agent as usual. Ask for "a second opinion on this branch" or "critique this plan". The agent uses the `fleet` skill and the instruction block, and runs something like `fleet review codex`.
4. Run any command from the terminal yourself if you prefer, such as `fleet review agy`.

"Automatic" means the orchestrator chooses to call Fleet, guided by the skill description and the instruction block. No model rewrites your files during setup.

## Install

The user-level install holds the engine. A project install holds the parts you can customize.

```text
~/.local/bin/fleet                 entry point on PATH
~/.local/share/fleet/<version>/    engine: launchers, sandbox, patch gate, quota, templates
~/.local/share/fleet/current       symlink to the active version
~/.local/share/fleet/.installed    record of the directories the install created
```

How to install it:

- **Script:** `curl -fsSL https://raw.githubusercontent.com/GLahotiTech/harness-fleet/main/install.sh | bash`. The script is short and readable. It clones the latest tagged release with Git, or the main branch until the first release exists, links `fleet` into `~/.local/bin`, and adds `~/.local/bin` to `PATH` in the startup file of the login shell if needed, with one marked line that uninstall removes. `docs/install.md` shows the download-inspect-run variant.
- **Manual:** `git clone`, then `./install.sh`. From a clone it installs that clone's `HEAD`.

`fleet uninstall` removes the user install. `fleet uninstall --project` removes the project install. It deletes only what the install record names and its PATH line, lists anything else, and does not look at projects.

Installing and using Fleet does not need Python.

`fleet update` moves `current` to the newest tag. `fleet init` copies templates from the active version into the project.

## Project layout

```text
.fleet/
  config          key=value lines, never run as shell: base, timeout, critical paths (Phase 4)
  tiers           this project's changes to Fleet's model registry (Phase 4)
  prompts/        review.md, adversarial.md, critique.md (editable; critique.md comes with Phase 4). They add to Fleet's own prompts and never replace them.
  skills/fleet/   the fleet skill (canonical copy)
  hooks/          edit guard used by the project's agent settings
  VERSION         engine version that wrote the templates
.claude/skills/fleet   -> ../../.fleet/skills/fleet
.agents/skills/fleet   -> ../../.fleet/skills/fleet
```

- Agents and maintainers can edit everything under `.fleet/` to fit the project. `fleet update --project` shows a diff against the new templates and never overwrites local edits silently.
- Skills are stored once in `.fleet/skills/` and linked per skill, so a project's other skills are left alone. If `.agents/skills` is already a link to `.claude/skills`, only one link is created.
- Fleet reads `config` and `tiers` from the last commit of the default branch, not from the branch under work, so a branch cannot relabel a model or drop a critical path for itself. A change takes effect once it is merged.
- The engine stays at user level. It holds the sandbox, the patch gate, and the quota checks, so an agent constrained by them cannot weaken them by editing project files. Workers can never change `.fleet/`, because the patch gate refuses dotfile paths.
- Later: `fleet init --vendor` would also copy the engine into `.fleet/engine/`, for teams that want a pinned copy with no user install, such as in CI.

## Init

`fleet init` runs these steps. It lists the new files, shows a diff of the ones that existed, and never commits.

1. **Prerequisites.** It checks Git, Bash 5.2 or newer, jq 1.8.1 or newer, and the sandbox: bubblewrap with user namespaces. `fleet init` and `fleet doctor --fix` print the exact remedy for each missing piece. Fleet never runs `sudo`.
2. **Vendors.** For Claude Code, Codex, and `agy`: if the CLI is installed but not logged in, Fleet asks and then runs that CLI's own interactive login. If it is missing and fewer than two are logged in, Fleet shows the official install command and runs it only after a yes. `fleet init <cli>` handles one CLI, and can repeat a login. This step comes last and does not change whether init succeeds. Two families make reviews independent.
3. **Instruction file.** Fleet adds one marked block (`<!-- fleet:start -->` … `<!-- fleet:end -->`) to the project's own instruction file:
   - neither file exists: create `CLAUDE.md` with the block, and link `AGENTS.md` to it;
   - only `CLAUDE.md`: append to it, and link `AGENTS.md` to it;
   - only `AGENTS.md`: append to it, and link `CLAUDE.md` to it;
   - one already links to the other: append to the real file;
   - both are separate files: append the same block to each, and say so.
   The block is a fixed template of about eight lines. It points to the skill and says to critique plans, review with another family before a pull request, and hand off on quota. Running init again leaves it unchanged, and `fleet uninstall --project` removes it.
4. **Permissions and hooks.** Fleet allows only `task`, `review`, `attack`, `tree`, `doctor` and `version`, and from Phase 4 also `critique`, `models`, `quota` and `handoff` (`Bash(fleet <command> *)` in `.claude/settings.json`, and `.codex/rules/fleet-command.rules`), so the orchestrator's own sandbox does not block the nested worker sandbox. `init`, `update`, `uninstall` and `config` still ask. It never writes to the home directory, so for `agy` it prints the rules and the settings file to add them to. It also installs the edit guard at `.fleet/hooks/` with its entries in the three CLI settings files, and tells you to trust the project in Claude Code and Codex.

## Credentials

Fleet uses the login that each CLI already has.

- If a CLI is logged out, Fleet says so and gives that CLI's login command.
- Each run works on its own private copy of the login, which is deleted afterwards. Runs of the same CLI can overlap, from any project, terminal, or orchestrator.
- A worker can read the login it runs with. The limits in [Safety](safety.md) still apply: run workers only on repositories and tasks you trust.

## Commands

```text
fleet init [<cli>] [--no-input] [--diff]   set up this project and the CLIs, or one CLI
fleet doctor [--fix]                   check host, sandbox, CLIs, logins
fleet quota                            remaining quota and reset time per CLI and tier
fleet models                           print the tier registry
fleet critique <cli> <plan.md> [--tier T] [--effort E]   read-only plan critique
fleet review <cli> [--tier T] [--effort E] [--base REF] [--strict]
fleet attack <cli> [--tier T] [--effort E] [--base REF] [-- focus]
fleet task <cli> <brief.md> [--tier T] [--effort E] [--read-only] [--data PATH]
fleet handoff <cli>                    rerun the last step's brief and base on another CLI
fleet tree new|ls|clean                task worktrees under .trees/
fleet config critical add|rm|ls GLOB   opt-in strict review paths
fleet update [--project] | fleet uninstall [--project]
```

The `<cli>` argument is `claude`, `codex`, or `agy`. Commands run from the current directory. Critiques, reviews and read-only tasks do not need a `.trees/` worktree. Tasks that write do.

## Model tiers

Fleet ships a registry that maps every allowed model to a CLI, a family and a tier. A line in `.fleet/tiers` adds a model, changes one, or switches it off. `fleet models` prints the result. The launchers refuse unknown models. `--tier` takes `entry`, `general`, `expert` or `sota`, and SOTA always needs `--sota` too.

| Tier | Examples | Use for |
| --- | --- | --- |
| Entry | Claude Haiku, `gpt-6-luna`, `gemini-4-hydrogen-low` | Reads, fact finding, running a command and reporting, mechanical edits |
| General | Claude Sonnet, `gpt-6.1-terra`, `gemini-4-hydrogen-medium` | Routine code, tests, docs, every review and critique of normal work |
| Expert | Claude Opus, `gpt-6.2-sol`, `gemini-4-neon-medium` | Planning and design, cross-module features, hard debugging, critical paths, the final review |
| SOTA | Claude Fable, `gpt-6.3-astra`, `gemini-4-carbon-*` | Only with the maintainer's explicit `--sota` |

Rules:

- Start at the lowest tier that can do the job. On weak work, retry or step up one tier, at most twice, then ask the maintainer.
- On a quota limit, use a stand-in from the same tier on another CLI. Return to the original CLI after its reset.
- `--effort` takes `low`, `medium` or `high`. It is optional and defaults to medium for every tier. Use high only on critical paths. Never use xhigh, max, or ultra. `agy` sets effort through the model name, so Fleet picks the model that matches.
- Each run prints its model, tier and effort before it starts.

## Review policy

- **Default:** two General reviews at medium effort, at least one from another family than the author, fixed until clean. Then one final Expert review, from another family where possible.
- **Strict (opt-in):** when `.fleet/config` lists critical paths and the diff touches one, or when `--strict` is passed, run two Expert reviews at high effort from two different families. The family that wrote the change may be one of them. Each `fleet review` command runs one of the two, and a diff that touches a critical path becomes strict by itself. If only one family is available, mark the pull request "single-family review".
- **Plan critique:** a read-only worker from another family critiques the plan before the maintainer sees it. The maintainer sees the plan, what the critique changed, and the open questions, each with a recommendation.

## Platforms and dependencies

- **Systems:** Ubuntu 26.04. macOS is paused, and its design (Seatbelt sandbox, tools, Homebrew) is in [#40](https://github.com/GLahotiTech/harness-fleet/issues/40).
- **Shell:** the scripts run under `#!/usr/bin/env bash` and need Bash 5.2 or newer, found first on `PATH`. Your login shell can be zsh, fish, or anything else. Installing and using Fleet does not need Python; only its tests do. Fleet works on repositories in any language.
- **jq:** reads the CLIs' JSON results and quota output, merges hook settings, and parses tool-call input in the edit guard. It needs jq 1.8.1 or newer, from the distribution package.
- **Sandbox:** bubblewrap with user namespaces.
