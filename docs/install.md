# Install, update and remove Fleet

The short version is in the [README](../README.md#quick-start). This page has the details.

## Requirements

- Ubuntu 26.04. Other systems are not supported. macOS is [paused](https://github.com/glahoti/harness-fleet/issues/40).
- Git, Bash 5.2 or newer, coreutils, jq 1.8.1 or newer, and bubblewrap with user namespaces available.
- At least one of [Claude Code][claude], [Codex][codex] and [Antigravity][agy] (`agy`), which `fleet init` helps you to install and log in to. A review is independent when a model of another family does it. With Claude Code or Codex that takes a second CLI. With Antigravity a second CLI is optional, because it [runs Gemini and Claude models](cross-model-review.md#with-antigravity-alone); this has not yet been run with the real `agy` ([#41](https://github.com/glahoti/harness-fleet/issues/41)).

Fleet needs no Python. Only its own tests do (3.11 or newer; CI uses 3.14).

The installer and `fleet init` name the Ubuntu packages that are missing, with the `apt-get` command to run. Fleet never runs `sudo` itself. To install them all first:

```sh
sudo apt-get update
sudo apt-get install git jq bubblewrap curl
```

## Install

```sh
curl -fsSL https://raw.githubusercontent.com/glahoti/harness-fleet/main/install.sh | bash
```

Or read the script first, then run it:

```sh
curl -fsSL https://raw.githubusercontent.com/glahoti/harness-fleet/main/install.sh -o install.sh
less install.sh
bash install.sh
```

This installs the latest release, which is the highest `vX.Y.Z` tag, or `main` while there is no tag. From a clone, `./install.sh` installs the clone's committed `HEAD`:

```sh
git clone https://github.com/glahoti/harness-fleet.git
cd harness-fleet
./install.sh
```

Fleet is copied to `~/.local/share/fleet`, and `fleet` is linked into `~/.local/bin`. Without Git the script stops before it writes anything: install the packages it names and run it again.

### PATH

If `~/.local/bin` is not on your `PATH`, the script adds one line, which ends with `# added by the Fleet installer`, to the startup file of your login shell: `~/.zshrc` (or the one in `$ZDOTDIR`), `~/.bashrc`, or `~/.profile` for `sh`, `dash` and `ksh`, which read it at login. For fish it writes `fleet.fish` in `~/.config/fish/conf.d`. New terminals then find `fleet`; for the current one, run the `export PATH` line it prints.

It never creates a startup file. If yours does not exist, cannot be written or has an edited Fleet line, or if you use another shell, it prints the line to add. To keep your files as they are, set `FLEET_NO_MODIFY_PATH`:

```sh
curl -fsSL https://raw.githubusercontent.com/glahoti/harness-fleet/main/install.sh | FLEET_NO_MODIFY_PATH=1 bash
```

Nothing else outside `~/.local` is touched.

## Check the computer

```sh
fleet doctor
fleet doctor --fix
```

The doctor checks the tools, the sandbox, and which CLIs are installed and logged in. With `--fix` it also prints the commands that would fix a problem. It never runs them. A missing or logged-out CLI does not change its exit code.

## Set up your harnesses

`fleet init` shows which of the three CLIs you have. Any two are a complete setup, and [Antigravity alone](cross-model-review.md#with-antigravity-alone) can be one, although `fleet init` still says that a review needs a second harness ([#103](https://github.com/glahoti/harness-fleet/issues/103)). On a terminal it asks before each step, and Enter means no:

- It offers to log in to a CLI that is logged out.
- While fewer than two are logged in, it offers to run the official installer of a missing one, and shows the command first. That installer may ask questions and change your shell files, and `fleet uninstall` does not undo it.

Run `fleet init` again at any time. To handle only one CLI, name it. This also works outside a project, and offers to log in again, for example with another account:

```sh
fleet init codex
```

With `--no-input`, with `CI` set, or without a terminal it asks nothing and prints the commands.

"Logged in" means that the CLI says so and that its login is one the workers can copy (see below). A Codex run can still refuse a login that expires too soon.

## How Fleet finds the CLIs and their logins

Fleet looks on your `PATH`, then in `~/.local/bin`. `CLAUDE_BIN`, `CODEX_BIN`, `AGY_BIN` and `UV_BIN` name another file. Codex must be the standalone version, with `codex-exec-server` beside `codex` in a `bin` directory.

Each worker gets a temporary copy of the login that the CLI already saved:

| CLI | Login that the worker uses |
| --- | --- |
| Claude Code | `~/.claude/.credentials.json`, or a token file: `CLAUDE_TOKEN_FILE`, else `~/.claude/worker-oauth-token` if it exists |
| Codex | `~/.codex/auth.json` with an access token. The copy has no refresh token. |
| Antigravity | `~/.gemini/antigravity-cli/antigravity-oauth-token` |

A Codex login must last for the worker's timeout plus 10 minutes. With the default timeout that is 40 minutes. An expired Claude login does not stop a run, because Claude Code renews it itself. A renewal made inside the box is not copied back. A run whose token expires can therefore leave your own Claude Code logged out; if it asks you to log in, run `claude auth login`. A token file avoids this. API keys in environment variables are not passed on.

## Update

```sh
fleet update
```

This moves to the latest release and keeps the previous version. It changes nothing when you already have the latest. To move a project to the new templates, run [`fleet update --project`](project-setup.md#update-a-project) in it.

## Remove

Remove Fleet from each project first, then from your user account:

```sh
fleet uninstall --project
fleet uninstall
```

`fleet uninstall` deletes only what the install recorded and its own temporary files (`.stage`, `.current.tmp`, `.installed.tmp`). It also removes its [PATH line](#path). If that exact line is not there, it does not touch the startup file. If other programs are in `~/.local/bin`, it prints how to keep the directory on your `PATH`. It looks in the files named above, so set `ZDOTDIR` or `XDG_CONFIG_HOME` as you did for the install. It lists anything else it finds in `~/.local/share/fleet` and does not touch projects. What stays in a project is listed under [Remove Fleet from a project](project-setup.md#remove-fleet-from-a-project).

If the `fleet` link is broken, run `./install.sh --uninstall` from a clone, or the download above with `| bash -s -- --uninstall`.

[claude]: https://code.claude.com/docs/en/overview
[codex]: https://github.com/openai/codex
[agy]: https://antigravity.google/docs/cli/tutorial
