# Safety: what a worker can see and do

Fleet runs coding agents without permission prompts. What protects you is the sandbox around them and the checks on what comes back. Neither makes an untrusted repository or task safe: **use Fleet only for repositories and tasks you trust.**

## What a worker gets

| | |
| --- | --- |
| Your repository | A temporary copy at the same path, with the history of the commit you are on. Reviews and attacks also get the history of the base. Read-only for reviews, attacks, critiques and `task --read-only`. |
| Changed and new files | Copied for tasks and critiques. Files that Git ignores are left out. Reviews and attacks see only commits. |
| Your home directory | Empty, except for the CLI, a temporary copy of its login, and `uv` with its data if you have it |
| The system | `/usr` and `/etc`, read-only. A `.venv` in the worktree, read-only. |
| Network | Open. It shares your computer's network, so it can send data out and reach local services, such as a development database. |
| Environment variables | None of yours |

The sandbox is [bubblewrap](https://github.com/containers/bubblewrap). The temporary copies are deleted after the run. Workers share a memory limit of 20 GB where `systemd` allows it.

## Where your code goes

To the vendor of the CLI you name, as when you use that CLI yourself. Fleet has no server and collects nothing. Because the network is open, a worker that was misled, for example by text in the repository, could send data elsewhere.

## Secrets

- **New files** whose names look secret are not copied. A **changed tracked** file with such a name stops a task or critique. The names: `.env*`, `*.key`, `*.pem`, `*.p12`, `*.pfx`, `secrets*`, `credentials*`, `.npmrc`, `.pypirc`, `id_rsa*`, `id_ed25519*`.
- Other names are not recognized. A new `prod.env` that Git does not ignore is copied ([#74](https://github.com/glahoti/harness-fleet/issues/74)). Add such files to `.gitignore`: ignored files are never copied.
- **A secret that is already committed is in the copy**, also when a later commit removed it, because the history is there. Replace such a secret.
- A worker can read the login of the CLI it runs. It does not get the logins of the others.
- The Claude Code login copy includes its refresh token. A renewal inside the box is not copied back, so a run can leave your own Claude Code logged out. A [token file](install.md) avoids this.

## What happens to a patch

A worker never commits or pushes to your repository. After a task that writes, Fleet refuses the whole patch if it

- touches a dotfile or a path below one (`.github/`, `.gitignore`, `.fleet/`), `CLAUDE.md`, `AGENTS.md` or `GEMINI.md`;
- touches a file that looks secret or that Git ignores;
- adds or changes a symbolic link or a submodule;
- comes from a run that failed, or does not apply cleanly;
- arrives after your worktree changed during the run.

A refused patch is saved, and its path is printed. An accepted one is applied to your worktree and not committed. Then Fleet checks the worktree again. If something changed in that moment, it tells you, saves a copy of the patch and ends with exit code 1. It does not undo anything, so check `git diff`.

**Fleet does not judge whether the code is right or harmless.** Read a patch before you run it.

The check for changes is meant to catch accidental edits by your editor or another agent. It does not see:

- ignored files, and the contents of untracked files that look secret or of untracked nested repositories;
- changes that Git hides, for example through `assume-unchanged`, `core.fileMode=false` or clean filters;
- permission changes on patched files, other than the owner's execute bit;
- edits that were made and reverted between two checks, or made after a file's last check.

## Your own agent

After `fleet init`, a hook stops your agent's edit tools from changing the main checkout and files that look secret. It does not see shell commands, and the sandbox is only for workers. [The edit guard](project-setup.md#the-edit-guard).

## Report a problem

See [Security](../SECURITY.md). Do not put tokens or private code in an issue.
