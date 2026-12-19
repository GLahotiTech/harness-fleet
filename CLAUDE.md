# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Harness Fleet: Bash and jq toolkit (Linux only, Python only for the tests) that runs Claude Code, Codex, and Antigravity (`agy`) as headless workers inside bubblewrap, so one harness can implement and another can review. It is being reshaped into a single `fleet` command; `docs/design.md` and `docs/plan.md` describe that planned product, while `README.md` and `WORKFLOW.md` describe the current scripts. Don't document planned behavior as current.

## Workflow

Follow [WORKFLOW.md](WORKFLOW.md) for every change to this repo, docs included. Before editing, have a GitHub issue and work in a linked `.trees/` worktree on a task branch, and get the plan critiqued by another model family. Before opening a pull request, verify the change and get a review from a different model family than the writer. If you skip a step, say which and why, in your reply and in the pull request.

## Commands

CI (and CONTRIBUTING.md) run exactly these from the repo root:

```bash
for script in bin/fleet install.sh scripts/*.sh templates/hooks/*.sh; do bash -n "$script" || exit; done
python3 -B tests/run.py
```

`tests/run.py [jobs]` runs the discovered tests in parallel, and `python3 -B -m unittest discover -s tests -v` runs them one after another. CI sets `FLEET_REQUIRE_BWRAP=1`, so the real bwrap test fails there instead of skipping. Single test: `python3 -B -m unittest tests.test_setup.<Class>.<test_name> -v`. Tests use temp Git repos, fake logins and fake CLI binaries; the real bwrap smoke test skips without user namespaces. `./scripts/doctor.sh` checks the host and CLI discovery.

## Architecture

- `install.sh` (repository root, all code in functions, `main` last) installs Fleet under `~/.local` (from a clone its HEAD, otherwise the latest release tag), `--latest` moves an existing install to the latest release, and `--uninstall` removes it; `fleet update` and `fleet uninstall` run them. It keeps a record of what it created and deletes nothing else. Run it only with a temporary `HOME` in tests.
- `bin/fleet` is the entry point: `fleet task|review|attack|critique <cli> ...` runs the launcher on the current Git top level, `fleet tree new` calls `scripts/worktree.sh`, `fleet models` prints the registry, `fleet doctor` calls `scripts/doctor.sh`, `fleet init`, `fleet update --project` and `fleet uninstall --project` call `scripts/project_setup.sh`. It sets `FLEET_USAGE` so launcher usage shows the `fleet` form.
- `scripts/{claude,codex,agy}.sh` are per-CLI launchers (`task`, `review`, `adversarial`, `critique` modes). Each defines its CLI specifics and then sources the shared `scripts/worker_box.sh`, which owns arg parsing, the bubblewrap sandbox (private home, temp copy of the CLI login, shared network), the temporary worktree copy, and the patch gate. Shared behavior belongs in `worker_box.sh`; keep launcher differences small.
- Runs that write only run against linked worktrees directly under `<primary checkout>/.trees/` (created by `scripts/worktree.sh`; resolved via `scripts/project.sh`). Read-only runs (review, attack, critique, `task --read-only`) accept any checkout `project_at` accepts; `check_location` in `scripts/worker_box.sh` refuses one that contains the home directory or overlaps a path the box mounts. Review and attack refuse an empty diff and warn about uncommitted paths. `critique` copies the checkout like a read-only task and adds the plan to `worker_prompts/critique.md` and the default branch's `.fleet/prompts/critique.md`. Reviews read the committed diff against a base (`--base`, default the default branch: `origin/HEAD`, else local `main`, else `master`; `default_branch` in `scripts/project.sh`).
- Task mode stages the worker's result in a separate Git dir and checks the patch before applying it to the originating worktree; refused patches are saved and their path printed. Workers never commit or push.
- `scripts/worker_quota.sh` (Bash and jq) is the quota gate that refuses runs when a CLI's quota is low. `scripts/worker_prompts/` holds review/adversarial/critique prompts.
- `scripts/project_setup.sh` (`fleet init`, `fleet update --project` and `fleet uninstall --project`, Bash and jq) writes the project integration: the skill, instruction block and prompts from `templates/project/`, `templates/hooks/portable-edit-guard.sh` at `.fleet/hooks/` with its entries in the three CLI settings files, the eight `Bash(fleet <command> *)` allow entries, `.fleet/tiers`, and `.codex/rules/fleet-command.rules`. It takes a `flock`, stages in `.fleet/.tmp` and places each file with one `mv`. The record `.fleet/installed.json` lists what it added; it is untrusted, and removal touches only Fleet's fixed paths whatever it says. `read_review_prompt` in `scripts/worker_box.sh` adds `.fleet/prompts/<mode>.md` from the base commit.
- `scripts/vendor_login.sh` runs after a successful `fleet init`: for each CLI it prints the install command (the list in `scripts/project.sh`, shared with doctor), checks the login with a timeout and discards the output, and offers `<cli> login` on a terminal. It always exits 0.
- `scripts/registry.sh` (sourced by `worker_box.sh` and `bin/fleet`) is the model registry: `templates/tiers` plus the project's `.fleet/tiers`, read from the default branch's last commit with `project_blob` (`scripts/project.sh`, also used for the review rules). `select_model <cli>` picks model, tier and effort for the three launchers from `--tier`, `--effort` and `<CLI>_MODEL`/`<CLI>_EFFORT`; `fleet models` prints it. The quota gate takes the `agy` pool from the registry family. Lines are parsed, never sourced.
- Env overrides: `CLAUDE_BIN`/`CODEX_BIN`/`AGY_BIN`/`UV_BIN`, `<CLI>_MODEL`, `<CLI>_TIMEOUT`, `<CLI>_EFFORT` (Claude, Codex); an empty value counts as not set.
- `AGENTS.md` is a symlink to this file, so Codex and `agy` read the same instructions. Edit `CLAUDE.md` only.
- Project skills live in `.agents/skills/` (`doc-update`, `git-cleanup`, `lean-tests`); `.claude/skills/*` are symlinks to them. `tests/test_doc_refs.py` runs `doc-update/check_refs.sh` (Bash and jq) to verify doc references, so keep doc links/paths valid when editing docs.
- `templates/` holds files meant to be copied into other projects, so it is part of the release: `templates/hooks/` (the edit guard, installed by `fleet init`), `templates/project/` (what `fleet init` writes), `templates/github/` (issue and pull request templates, no installer yet), and `templates/permissions/` (interactive session permissions for Claude Code, Codex, and `agy`, no installer yet). The copies in this repo (`.claude/hooks/`, `.claude/settings.json`, `.codex/hooks.json`, `.codex/rules/fleet.rules`, `.agents/hooks.json`, `.github/`) are tracked output that tests keep aligned with the templates: change the template first, then in the task worktree copy it over the generated guard with `cp -p templates/hooks/portable-edit-guard.sh .claude/hooks/portable-edit-guard.sh`. Do not use `fleet init` for this: it writes the guard to `.fleet/hooks/` and its entries, not these copies. This repo also keeps repository-specific interactive check allows in `.claude/settings.json` and `.codex/rules/harness-fleet.rules`; boxed workers (`scripts/{claude,codex,agy}.sh`) do not use these interactive permissions.
