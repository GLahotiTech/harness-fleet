# Set up a project

```bash
cd my-project
fleet init                  # set up; --diff shows the full content of the new files
fleet update --project      # move to the templates of the installed Fleet
fleet uninstall --project   # remove
```

All three work on the Git checkout you are in, show what they change and commit nothing. `fleet init` names the new files and shows a diff of those you already had. Only one of them can run in a checkout at a time.

## What changes for you

After `fleet init`, your agent knows when and how to call `fleet`, and may run most `fleet` commands without asking. It also edits in worktrees under `.trees/`, not in your main checkout, because the edit guard refuses direct edits there. You can still edit anything yourself.

Two steps are yours:

1. **Get the files onto the default branch.** Read the diff, commit it, and push or merge it if the project has a remote. New worktrees start from the remote's default branch as your computer last saw it. A commit that you did not push does not reach them, and after a merge on the remote you need `git fetch` first. [Where a worktree starts](commands.md#where-to-run-them). Fleet also reads its settings from the default branch.
2. **Trust the project in Claude Code and Codex.** They ignore a project's permissions and hooks until you do.

## What `fleet init` writes

| File | Purpose |
| --- | --- |
| `.fleet/skills/fleet/SKILL.md`, linked from `.claude/skills/fleet` and `.agents/skills/fleet` | Tells an agent when and how to call `fleet` |
| A block between `<!-- fleet:start -->` and `<!-- fleet:end -->` in `CLAUDE.md` and `AGENTS.md` | Points the agent to the skill |
| `.fleet/prompts/review.md`, `adversarial.md`, `critique.md` | Your own rules, see [Your own review rules](#your-own-review-rules) |
| `.fleet/hooks/portable-edit-guard.sh` and its entry in `.claude/settings.json`, `.codex/hooks.json` and `.agents/hooks.json` | The [edit guard](#the-edit-guard) |
| Ten `Bash(fleet <command> *)` entries in `.claude/settings.json`, and `.codex/rules/fleet-command.rules` | [Permissions](#permissions) |
| `.fleet/tiers` and `.fleet/config`, with comments only | [Models](commands.md#change-the-model-list) and [settings](commands.md#project-settings) |
| `.fleet/VERSION` and `.fleet/installed.json` | The record of what `init` created. Keep both in Git: without the record, update and uninstall refuse to run. |

- A missing `CLAUDE.md` or `AGENTS.md` is created, and the other name is linked to it. A `CLAUDE.md` that imports `@AGENTS.md` gets no block.
- Other settings keep their values and order.
- `init` first checks the computer, and at the end shows your CLIs and [helps to install and log in to them](install.md#set-up-your-harnesses). It does the last step even if the project step failed. Its exit code is that of the project step.

Running `init` again adds back what is missing and leaves edited files alone.

## When `fleet init` refuses

It then writes nothing to the project and exits with 2. The reasons:

- You are not in a Git project. On a terminal this is no error: it still helps with your CLIs.
- It is a bare repository or a submodule.
- The checkout is your home directory, where the settings would apply to every project.
- It is a worktree outside `.trees/`, where the edit guard would block every edit.
- A file with other content, or a link to somewhere else, is in the place of one of Fleet's files.
- The markers of the block are broken, or the record is not valid.
- A settings file is not one UTF-8 JSON document, has duplicate keys or a number that `jq` would round, or has a wrong type where an object or list belongs.

Paths that Git ignores only cause a warning, because other checkouts would not receive them. `.fleet/.tmp` is reserved: each run deletes what is in it.

## Permissions

Your agent may run `fleet task`, `review`, `attack`, `critique`, `handoff`, `tree`, `models`, `quota`, `doctor` and `version` without asking. `init`, `update`, `uninstall` and `config` still ask.

For `agy`, `init` only prints the rules and the file to add them to (`~/.gemini/antigravity-cli/settings.json`), because Fleet does not write to your home directory.

`agy` has its own terminal sandbox (`enableTerminalSandbox`, and always in Auto mode). It hides the logins and the network, so `fleet` commands that use a CLI must run outside it. The rules above allow that without asking, and the `fleet` skill tells the agent to do it. A command without a rule still asks, and is refused when nobody can answer. If a run says `Antigravity's terminal sandbox`, or `fleet: command not found` although `fleet` works in your terminal, tell the agent to run it again with `BypassSandbox`. `agy` also accepts these commands with a variable in front, such as `CLAUDE_BIN=... fleet review claude`, so the rules are a convenience and not a security boundary.

`templates/permissions/` has optional templates for your own interactive sessions, `claude-settings.json`, `codex.rules` and `agy-settings.json`. They allow routine Git and `gh` commands, and deny or ask about destructive ones. `fleet init` does not install them, and they do not apply to workers. They are guardrails, not a complete security boundary.

- **Claude Code:** the template also clears the attribution lines of commits and pull requests.
- **Codex:** it reads `.codex/rules/*.rules` once the project is trusted. Its rules match only the beginning of a command, so a normal `git push` asks. Common forms of force pushes, remote deletions and pushes to `main` or `master` are forbidden.
- **Antigravity:** it does not load a file from the project. Use `agy --settings <file>`, `/permissions`, or add the rules to your own settings file.

## Optional skills

`fleet init` installs only the `fleet` skill. This repository has more that you can copy as whole directories into a project, to `.agents/skills/` for Codex and Antigravity or `.claude/skills/` for Claude Code:

- [git-cleanup](../.agents/skills/git-cleanup/SKILL.md) lists and removes finished worktrees and branches.
- [doc-update](../.agents/skills/doc-update/SKILL.md) checks documentation and its links.
- [lean-tests](../.agents/skills/lean-tests/SKILL.md) makes a test suite faster and smaller. Its commands are for this repository, so adapt them.

## The edit guard

The guard is a hook that runs before your agent's direct-edit tools. It refuses an edit to:

- the main checkout, outside its `.trees/` worktrees. Markdown notes directly in `.trees/` or below `.trees/briefs/` are allowed when Git ignores them;
- a path that looks secret, such as `.env`, `*.pem` or anything in `credentials/`;
- either of these through a symbolic link;
- anything, when your agent runs in a worktree outside `.trees/`.

It does not see shell commands. Those follow the CLI's own permissions.

## Your own review rules

Write what a reviewer should check or ignore in `.fleet/prompts/`: `review.md` for `fleet review`, `adversarial.md` for `fleet attack`, `critique.md` for `fleet critique`. Fleet adds them to its own prompts.

- Review and attack read them from the commit they compare against, critique from the default branch. A branch cannot weaken its own review.
- One-line comments do not count as rules.
- A rules file must be a regular text file of at most 32 KiB, or the run stops.

## Update a project

`fleet update --project` compares each file with the version that Fleet wrote and with the new template:

| Your file | Result |
| --- | --- |
| Not edited | Replaced |
| Edited | Kept. If the template changed too, you see the difference. Nothing is merged. |
| Missing | Added back |
| No longer part of Fleet, not edited | Deleted |
| No longer part of Fleet, edited | Kept and no longer recorded |

Settings entries that already exist are not changed. An update that was interrupted can be repeated. In a project without Fleet it stops with exit code 2.

## Remove Fleet from a project

`fleet uninstall --project` removes Fleet's links, its settings entries, the files and the block you did not edit, the directories it made, and the steps saved for `fleet handoff` in all worktrees.

These stay:

- files and blocks that you edited. They are listed;
- an instruction or settings file that has other content. A settings file that `init` found in another layout than `jq`'s keeps its values and order, but not its spacing;
- the edit guard, while a command in one of the three settings files still names it;
- your worktrees and branches, and the `/.trees/` line that `fleet tree new` may have added to `.git/info/exclude`. Remove a worktree with `git worktree remove .trees/<name>`;
- rules that you added to `agy` yourself.
