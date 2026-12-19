# Harness Fleet

Pick the right coding harness for each step. Switch when quota runs low.

Harness Fleet runs Claude Code, Codex, and Google Antigravity (`agy`) in a shared Git workflow on Linux. Use one harness to implement a change and another to review the committed diff. Each worker runs in a disposable bubblewrap environment. The launcher checks any returned patch before applying it to your task worktree.

Harness Fleet is being reshaped into a single `fleet` command that your agent calls for a second opinion. See [Fleet design](docs/design.md) and the [Launch plan](docs/plan.md).

## Install on Linux

You need Ubuntu 26.04, Git, Bash 5.2 or newer, GNU coreutils, jq 1.8.1 or newer, and bubblewrap with user namespaces available. Only the tests need Python (3.11 or newer; CI uses 3.14). Install the system packages, then copy the HTTPS clone URL from this repository's **Code** menu.

```sh
sudo apt-get update
sudo apt-get install git bash coreutils jq bubblewrap
printf 'Repository clone URL: '
read -r repo_url
git clone "$repo_url" harness-fleet
cd harness-fleet
```

Install Fleet for your user. This copies it to `~/.local/share/fleet` and links `fleet` into `~/.local/bin`. Nothing outside `~/.local` is touched and no shell file is edited. From a clone, it installs the clone's committed `HEAD`:

```sh
./install.sh
```

Without a clone, it installs the latest release (the highest `vX.Y.Z` tag, or `main` while there is no tag). To read the script first, download it, inspect it, then run it. To skip that, pipe it:

```sh
curl -fsSL https://raw.githubusercontent.com/GLahotiTech/harness-fleet/main/install.sh -o install.sh
less install.sh
bash install.sh
# or: curl -fsSL https://raw.githubusercontent.com/GLahotiTech/harness-fleet/main/install.sh | bash
```

If `~/.local/bin` is not on your `PATH`, the script prints how to add it. Run `fleet update` to move to the latest release (it says so and changes nothing when you already have it, and it keeps the previous version). Run `fleet uninstall` to remove it. It deletes only what the install recorded and its own temporary files (`.stage`, `.current.tmp`, `.installed.tmp`), lists anything else it finds in `~/.local/share/fleet`, and leaves projects alone (run `fleet uninstall --project` in each one first). If the `fleet` link is broken, run `./install.sh --uninstall` from a clone, or the same download with `bash -s -- --uninstall`.

Install and sign in to at least one native agent CLI. Use the provider's setup guide for [Claude Code][claude], [Codex][codex], or [Google Antigravity][agy]. The Codex launcher requires the standalone layout with `bin/codex` and `bin/codex-exec-server`.

```sh
./scripts/doctor.sh
```

The doctor checks the host and discovers CLI binaries. It reports unavailable CLIs individually. Run `./scripts/doctor.sh --fix` (or `fleet doctor --fix`) to also print the commands that would fix what it found. It never runs them. The launchers use `PATH` and fall back to `~/.local/bin`. Set `CLAUDE_BIN`, `CODEX_BIN`, `AGY_BIN`, or `UV_BIN` to override discovery.

| CLI | File-based login used by the worker |
| --- | --- |
| Claude Code | `~/.claude/.credentials.json` or a token file selected by `CLAUDE_TOKEN_FILE` (default `~/.claude/worker-oauth-token`) |
| Codex | `~/.codex/auth.json` containing an access token that remains valid for the run |
| Antigravity | `~/.gemini/antigravity-cli/antigravity-oauth-token` |

## Run a task and review it

From the toolkit checkout, set the path to your project's primary checkout. Use whichever launcher you installed.

```bash
project="$HOME/src/my-project"
tree=$(./scripts/worktree.sh "$project" docs-example)
brief=$(mktemp)
printf '%s\n' 'Add a short explanation of this project in a new overview.txt file.' > "$brief"

./scripts/claude.sh task "$tree" "$brief"
git -C "$tree" status --short
```

The task worktree is under `.trees/` in the target project. Inspect the resulting files and commit the changes you want reviewed. Reviews read the committed diff.

```bash
./scripts/codex.sh review "$tree"
./scripts/agy.sh adversarial "$tree" -- 'Check failure and retry behavior'
```

For the full process, see [Project workflow](WORKFLOW.md) for issues, proposal critique, approvals, verification, review rounds, and quota handoffs.

Review, attack and `critique` also run from a primary checkout or any other checkout of the project, not only from a worktree under `.trees/`: they work on a copy and leave the checkout unchanged. So does `task --read-only`. A task that writes needs a worktree under `.trees/`. A checkout that contains your home directory, or overlaps a path the sandbox mounts (`~/.claude`, `~/.codex`, `~/.gemini`, `~/.local/bin`, `~/.local/share/uv`, the Codex release directory), is refused. Review and attack read the committed diff: they warn how many uncommitted paths they do not see, and refuse when HEAD has no changes since its merge base with the base, before any quota query. `critique <plan.md>` asks a model to test a plan against the checkout, uncommitted and new files included; it uses Fleet's critique prompt, the plan, and the rules in `.fleet/prompts/critique.md` on the default branch, and the General tier unless you pass `--tier`. `codex review` without `--goal` uses Fleet's review prompt with the project's rules when the project has rules, and Codex's own review prompt otherwise.

Use `--base <ref>` to choose the comparison base. The default is the default branch: `origin/HEAD`, else the local `main`, else `master`. It is never the branch that is checked out. Without any of them, pass `--base`. Each launcher has `--help`. `--tier entry|general|expert|sota` and `--effort low|medium|high` choose the model and effort. Without `--tier`, attack uses Expert and the other commands General; SOTA also needs `--sota`. The default effort is medium for every tier. `--effort` wins over `<CLI>_EFFORT`. Inside Claude Code, `CLAUDE_EFFORT` is ignored, because Claude Code sets it to its own session's effort: use `--effort`. `<CLI>_MODEL` names a model and is refused if it contradicts `--tier`; an empty `<CLI>_MODEL` or `<CLI>_EFFORT` counts as not set. With `agy` the effort is part of the model name, so `--effort` picks the model with that effort in the same tier and family as the tier's default. Every run prints its model, tier and effort on stderr. `<CLI>_TIMEOUT` overrides the timeout (default 30m, or `timeout=` in `.fleet/config`). `--base` wins over `base=` in `.fleet/config`. When the quota gate (`scripts/worker_quota.sh`) refuses a run, retry after the reported reset time or choose another CLI.

## The `fleet` command

From a clone, `bin/fleet` is a shorter way to run the scripts. Put `bin` on your `PATH` or call it by path. Run a task that writes from inside its task worktree. `review`, `attack`, `critique` and `task --read-only` work in any checkout of the project. The checkout is the current Git top level.

```bash
cd "$project"
/path/to/harness-fleet/bin/fleet tree new docs-example   # prints the new worktree path
cd .trees/docs-example
fleet task claude brief.md
fleet review codex
fleet attack agy -- 'Check failure and retry behavior'
fleet critique codex plan.md
fleet models
fleet quota
fleet doctor [--fix]
```

`fleet models` prints every model Fleet may run, with its family, tier and effort, and the default of each tier. Inside a project it also shows the changes from `.fleet/tiers`. The list ships in `templates/tiers`. A project adds a model, moves it to another tier, or switches it off with lines in `.fleet/tiers`, in the same form (`<cli> <model> <family> <tier> <effort> [default]`, or `<cli> <model> off`). A `default` ending makes it the tier's default; otherwise Fleet's default stays. Names use letters, digits, `.`, `_` and `-` only. The file is read from the default branch's last commit, so a branch cannot change its own models and a change counts once it is merged. A bad line stops the run and names its line number. A tier with no model is refused when it is used.

`.fleet/config` holds the project's settings, one `key=value` per line: `base=<ref>` (what a review compares against and `fleet tree new` branches from, when no option names one), `timeout=<int>[s|m|h]` (the worker timeout, at most 7200s; `<CLI>_TIMEOUT` wins) and any number of `critical=<glob>` lines. Fleet reads it from the default branch's last commit, so a branch cannot change its own settings and a change counts once it is merged. The file is only parsed, never run. An unknown key, a bad value or a bad line stops the run and names the line number. Precedence: option, then environment variable, then the file, then the built-in default.

A critical glob matches a whole path, and `*` also matches `/`: `critical=src/auth/*` covers every file below `src/auth`. `fleet config critical add|rm|ls <glob>` edits the file in the current checkout (it must exist; `fleet init` writes it) and says that the change counts once merged. `add` warns when no tracked file matches. A review whose diff changes a critical path, and `fleet review <cli> --strict`, is a strict review: an Expert model at high effort (SOTA is allowed with `--sota`). The run prints the critical paths that caused it. A lower `--tier`, `--effort`, `<CLI>_MODEL` or `<CLI>_EFFORT` is refused before the quota query, and so is an `agy` model whose effort is unknown. Both sides of a rename count. If `--base` leaves out a critical change that the branch has, the run warns that it is not covered. A strict review ends by asking for a second one from a model of another family.

Every run saves its step as soon as its options are valid: mode, whether it is read-only, the text of the brief or plan, the base commit, goal, focus, tier, effort (and whether you chose it), strict, CLI and HEAD. It also records how the run ended: finished, failed, refused for quota or login, or stopped by a signal. The step is one JSON file per CLI in the checkout's own Git directory (`fleet-handoff/`, readable only by you); nothing from a login or the environment goes in, and removing a worktree removes its steps. `fleet handoff <cli> [--from <cli>] [--sota]` takes the newest step, or that of `--from`, shows it and how it ended, and runs it on `<cli>` at the same tier. A review stays strict and a read-only task stays read-only. An effort you did not choose follows the new CLI's default; one you chose is kept, or refused if the new CLI has no such effort. The same CLI is refused, SOTA needs `--sota` again, and the command says when HEAD moved since the step was saved. The base is the saved commit, and the brief is the saved text, even if the file changed. The handed-off run saves its own step, so it can be handed on. `fleet uninstall --project` removes the saved steps of all worktrees, also without `fleet init`.

`fleet quota` shows the limits left on each installed CLI, all queried at the same time: for every window the percent left, when it resets, and the tiers of the models it limits (from the registry, so a window for one model family names only its tiers). It says when a CLI is not installed, not logged in, unreadable or timed out. Claude is read with the same account as the runs (`CLAUDE_TOKEN_FILE`, else `~/.claude/worker-oauth-token`, else the login). It calls no model and prints no token or raw CLI output. It exits 0 if at least one CLI answered, else 1. `WORKER_QUOTA_SECONDS` (default 60) limits each query. Ctrl-C stops all queries.

`fleet help` lists the commands. The `scripts/` examples above keep working.

## Set up a project

```bash
cd "$project"
fleet init
fleet update --project
fleet uninstall --project
```

`fleet init` works on the Git top level of the current directory, a primary checkout or a linked worktree directly under its `.trees/`, and needs no vendor CLI. It shows what it will write as a diff and commits nothing. It writes:

- `.fleet/skills/fleet/SKILL.md`, a skill that tells an agent when and how to call `fleet`, linked from `.claude/skills/fleet` and `.agents/skills/fleet`.
- A short block between `<!-- fleet:start -->` and `<!-- fleet:end -->` in `CLAUDE.md` and `AGENTS.md`, so an agent knows when to open the skill. A missing file is created, and the other name is linked to it. A `CLAUDE.md` that imports `@AGENTS.md` gets no block.
- `.fleet/prompts/review.md`, `.fleet/prompts/adversarial.md` and `.fleet/prompts/critique.md`, where you write the project's own review, attack and critique rules. `fleet review`, `fleet attack` and `fleet critique` add them to Fleet's prompts. Review and attack read them from the base commit (`--base`, or the default base), critique from the default branch, not from the branch, so a branch cannot weaken its own review. The base is trusted input. One-line comments, such as the one `init` writes, do not count as rules. A rules file must be a regular text file of at most 32 KiB, or the run stops.
- `.fleet/hooks/portable-edit-guard.sh`, the edit guard, and its `PreToolUse` entry in `.claude/settings.json`, `.codex/hooks.json` and `.agents/hooks.json`. The guards refuse edits to secret-like paths and to the primary checkout outside its `.trees/` worktrees. The exception is Markdown notes that Git ignores, directly in `.trees/` or under `.trees/briefs/`. They check matched direct-edit tools, including symlink destinations. Shell commands and other tools use the CLI's normal permissions. In a worktree outside `.trees/` the guard refuses every edit, so `init` refuses to run there.
- Permissions that let an agent run `fleet task`, `review`, `attack`, `critique`, `tree`, `doctor`, `version`, `models`, `quota` and `handoff` without asking, so the orchestrator's own sandbox does not stop them: ten `Bash(fleet <command> *)` entries in `.claude/settings.json`, and `.codex/rules/fleet-command.rules`. `init`, `update`, `uninstall` and `config` still ask. For `agy`, `init` only prints the `command(fleet <command>)` rules and the file to add them to, `~/.gemini/antigravity-cli/settings.json`, because Fleet does not write to your home directory.
- `.fleet/tiers`, with comments only, for the project's changes to the model list.
- `.fleet/config`, with comments only, for the project's settings (see below).
- `.fleet/VERSION` and `.fleet/installed.json`, the record of what init created.

Other settings keep their values and order. `init` refuses, and writes nothing, when a settings file is not one UTF-8 JSON document, has duplicate keys or a number that `jq` would round, or holds a null or wrong type where an object or list belongs. It needs jq 1.8.1 or newer. Claude Code and Codex ignore a project's permissions and hooks until you trust the project in them, so do that after `init`. Inspect and commit the generated files before you create a task worktree.

When the files are written, `fleet init` checks each vendor CLI. It prints the install command of one that is missing, and checks the login of the others (`claude auth status`, `codex login status`, `agy login --status`, discarding their output). On a terminal it asks `Log in to Codex now? [y/N]` for each one that is logged out and runs its login after `y`; otherwise it prints the command. It warns when fewer than two CLIs are logged in, since reviews by one vendor are not independent. This never changes whether `init` succeeded.

Running `fleet init` again changes nothing, adds back what is missing and leaves edited files alone. It refuses, and writes nothing, when the checkout is your home directory (its settings apply to every project), a target holds other content, a link goes elsewhere, the markers are broken or the record is invalid. Git-ignored paths get a warning, because other checkouts would not receive them.

`fleet update --project` moves a project that `init` set up to the templates of the installed Fleet. For each file and the instruction block it compares the file, the record's baseline and the new template. A file that equals the new template is done. An unedited file is replaced (the guard keeps its execute bit). An edited file is kept; when the template changed too, the diff from your file to the new template is shown, and nothing is merged. A kept file keeps its baseline, so the next update still sees the edit. A template Fleet no longer has is deleted if unedited, otherwise kept and no longer recorded. Like `init`, it adds back what is missing, but it does not change settings entries that already exist. `.fleet/VERSION` always moves to the new version. Additions are recorded first and new baselines last, so a killed update can be repeated, and `fleet uninstall --project` after one still removes files that equal the current template. Without an install it exits 2 and writes nothing. It shows the change as a diff and commits nothing.

`fleet uninstall --project` removes only what the record names and Fleet's fixed paths: its links, the block if you did not edit it, files that still equal what init wrote, and then the directories init made. It removes the settings entries and the empty lists and objects that the record says init added, and nothing else, so an equal entry or empty list that was there before stays. A settings file comes back byte for byte when nobody changed it since init and it was `{}` or in `jq`'s two-space layout; with any other formatting its values and order are equal but the spacing is `jq`'s. A file init created goes only when nothing else is in it. The edit guard stays, and is listed, while any command in the three files still names it, also when a file cannot be read as JSON. It lists edited files and blocks and leaves them. An instruction file that init created goes only when nothing else is in it. Keep `.fleet/installed.json` in Git: without it, `update --project` and `uninstall --project` refuse to run. `.fleet/.tmp` is reserved for staging, and each run deletes what is in it. Another `init`, `update --project` or `uninstall --project` in the same checkout is refused while one is running.

## Interactive project permissions

`fleet init` writes only the Fleet command permissions described above. Portable permission templates for interactive sessions live in `templates/permissions/` (`claude-settings.json`, `codex.rules`, and `agy-settings.json`). They cover routine Git and `gh` operations while denying or prompting on destructive commands, and do not apply to boxed workers (`scripts/{claude,codex,agy}.sh`). Command rules are guardrails rather than a complete shell security boundary.

- **Claude Code:** This repository installs `.claude/settings.json` (template permissions plus repository checks). The template also clears commit and PR attribution lines.
- **Codex:** This repository installs `.codex/rules/fleet.rules` (copied from `templates/permissions/codex.rules`) and `.codex/rules/harness-fleet.rules` (repository checks); Codex reads project `.codex/rules/*.rules` when the repository is trusted. Because Codex `prefix_rule` matches positional prefixes only, `git push` prompts rather than auto-allowing.
- **Antigravity (`agy`):** `agy` CLI does not auto-load a repo-local permissions file. Pass `agy --settings templates/permissions/agy-settings.json` for a session, add rules interactively with `/permissions`, or merge the rules into `~/.gemini/antigravity-cli/settings.json`.

## What the worker can access

The worker receives the required Git history, eligible local changes in task mode, and a temporary copy of its CLI login. It shares the host network, can reach local services, and can send data out. Run it on repositories and tasks you trust. Keep private inputs out of your commits and briefs. Use Git ignore rules for local project files that should stay on the host. Prepare dependencies in the target worktree before launching a worker that needs them. An existing worktree-local `.venv` can be mounted read-only.

If a patch is refused, the launcher prints where it saved the patch. Inspect it there before applying it manually.

The launcher refuses a non-empty patch when your worktree changed while it was copied or while the worker ran. It checks again after applying a patch. If the worktree changed during the apply, or cannot be verified, the launcher reports that, saves a copy of the patch, and exits nonzero. It does not undo the patch or your edit; check `git diff` before committing.

These checks are meant to catch accidental edits by your editor or another CLI, as Git sees them: HEAD, the branch, the tracked diff, and the paths, modes, and contents of untracked files. They do not cover:

- Ignored files, and the contents of secret-like untracked files or untracked nested repositories.
- Changes Git hides, for example through `assume-unchanged`, `core.fileMode=false`, or clean filters.
- Permission changes on patched files other than the owner's execute bit.
- Edits made and reverted between checks, or made to a file after its last check, including after the launcher exits.

## Project skills

Use [git-cleanup](.agents/skills/git-cleanup/SKILL.md) to inventory and remove completed Git work, and [doc-update](.agents/skills/doc-update/SKILL.md) to check project documentation. To use them in another project, copy the full skill directories into its `.agents/skills/` for Codex or agy, or into `.claude/skills/` for Claude Code. [Codex skill locations][codex-skills], [Antigravity skill locations][agy-skills], [Claude Code skills][claude-skills].

[lean-tests](.agents/skills/lean-tests/SKILL.md) makes this repository's test suite faster and smaller. Its commands are specific to Harness Fleet, so adapt them before using it elsewhere.

## Contributing

Run `python3 -B tests/run.py` from the repository root. See [Contributing](CONTRIBUTING.md) and [Security](SECURITY.md) for reporting guidance. The toolkit is licensed under the [Apache License 2.0](LICENSE).

[claude]: https://code.claude.com/docs/en/overview
[codex]: https://github.com/openai/codex
[agy]: https://antigravity.google/docs/cli/tutorial
[codex-skills]: https://developers.openai.com/api/reference/cli
[agy-skills]: https://antigravity.google/docs/skills/
[claude-skills]: https://code.claude.com/docs/en/skills
