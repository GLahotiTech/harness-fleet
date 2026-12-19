# Install, update and remove Fleet

The short version is in the [README](../README.md#quick-start). This page has the details.

## Requirements

- Ubuntu 26.04. Other systems are not supported. macOS is [paused](https://github.com/GLahotiTech/harness-fleet/issues/40).
- Git, Bash 5.2 or newer, coreutils, jq 1.8.1 or newer, and bubblewrap with user namespaces available.
- At least one of [Claude Code][claude], [Codex][codex] and [Antigravity][agy] (`agy`), installed and logged in. Two model families make reviews independent.

Fleet needs no Python. Only its own tests do (3.11 or newer; CI uses 3.14).

```sh
sudo apt-get update
sudo apt-get install git bash coreutils jq bubblewrap curl
```

## Install

Read the script first, then run it:

```sh
curl -fsSL https://raw.githubusercontent.com/GLahotiTech/harness-fleet/main/install.sh -o install.sh
less install.sh
bash install.sh
```

Or in one step:

```sh
curl -fsSL https://raw.githubusercontent.com/GLahotiTech/harness-fleet/main/install.sh | bash
```

This installs the latest release, which is the highest `vX.Y.Z` tag, or `main` while there is no tag. From a clone, `./install.sh` installs the clone's committed `HEAD`:

```sh
git clone https://github.com/GLahotiTech/harness-fleet.git
cd harness-fleet
./install.sh
```

Fleet is copied to `~/.local/share/fleet`, and `fleet` is linked into `~/.local/bin`. Nothing outside `~/.local` is touched and no shell file is edited. If `~/.local/bin` is not on your `PATH`, the script prints how to add it.

## Check the computer

```sh
fleet doctor
fleet doctor --fix
```

The doctor checks the tools, the sandbox and which CLIs it finds. With `--fix` it also prints the commands that would fix a problem. It never runs them.

## How Fleet finds the CLIs and their logins

Fleet looks on your `PATH`, then in `~/.local/bin`. `CLAUDE_BIN`, `CODEX_BIN`, `AGY_BIN` and `UV_BIN` name another file. Codex must be the standalone version, with `codex-exec-server` beside `codex` in a `bin` directory.

Each worker gets a temporary copy of the login that the CLI already saved:

| CLI | Login that the worker uses |
| --- | --- |
| Claude Code | `~/.claude/.credentials.json`, or a token file: `CLAUDE_TOKEN_FILE`, else `~/.claude/worker-oauth-token` if it exists |
| Codex | `~/.codex/auth.json` with an access token. The copy has no refresh token. |
| Antigravity | `~/.gemini/antigravity-cli/antigravity-oauth-token` |

A Codex login, and a Claude login that records when it expires, must last for the worker's timeout plus 10 minutes. With the default timeout that is 40 minutes. API keys in environment variables are not passed on.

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

`fleet uninstall` deletes only what the install recorded and its own temporary files (`.stage`, `.current.tmp`, `.installed.tmp`). It lists anything else it finds in `~/.local/share/fleet` and does not touch projects. What stays in a project is listed under [Remove Fleet from a project](project-setup.md#remove-fleet-from-a-project).

If the `fleet` link is broken, run `./install.sh --uninstall` from a clone, or the download above with `| bash -s -- --uninstall`.

[claude]: https://code.claude.com/docs/en/overview
[codex]: https://github.com/openai/codex
[agy]: https://antigravity.google/docs/cli/tutorial
