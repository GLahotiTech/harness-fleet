# Roadmap

What is planned and not built yet. What works today is in the [README](../README.md) and [Commands](commands.md). Names and options of planned commands can still change. Work is tracked in [GitHub issues](https://github.com/glahoti/harness-fleet/issues); an item here without a link gets its issue before work starts.

## Next

- **Logins.** When a CLI is logged out or its login is about to expire, every command says so in the same way and gives the login command.
- **Workers and secrets.** Treat the same file names as secret in the sandbox and in the edit guard ([#74](https://github.com/glahoti/harness-fleet/issues/74)).
- **Workers and the instruction block.** Do not tell Fleet's own workers to use Fleet ([#75](https://github.com/glahoti/harness-fleet/issues/75)).
- **Antigravity.** Check the launcher and the edit guard with the real `agy` ([#41](https://github.com/glahoti/harness-fleet/issues/41)).
- **New models and harnesses.** A clear way to update the model list ([#82](https://github.com/glahoti/harness-fleet/issues/82)) and to add a harness, such as OpenCode or Pi ([#83](https://github.com/glahoti/harness-fleet/issues/83)).

## Before the first release

- Support API keys as an alternative to a subscription login, and document them.
- Add smoke tests against pinned versions of each CLI, and publish the tested versions.
- Verify that Claude Code, Codex and `agy` follow the linked skill directories that `fleet init` creates.
- Verify that Claude Code follows a `CLAUDE.md` that is a link to `AGENTS.md`. The link in the other direction works in Codex and `agy` ([#8](https://github.com/glahoti/harness-fleet/issues/8)).
- Check the vendors' terms for headless use of a subscription login again, and update the [FAQ](faq.md#can-my-account-be-blocked-for-using-these-clis-this-way).
- Add issue templates for bug reports and feature requests.
- Record a demo of a request in a chat that starts `fleet review`.
- Add a changelog, tag the first release and announce it. Make the project easier to find: the [go-to-market and discovery plan](go-to-market.md) ([#70](https://github.com/glahoti/harness-fleet/issues/70)).

## Later

- macOS, which is paused and has its own plan ([#40](https://github.com/glahoti/harness-fleet/issues/40)). Nothing else waits for it.
- Projects that are not code, and projects without Git or a remote: evaluate first ([#85](https://github.com/glahoti/harness-fleet/issues/85)).
- `fleet tree ls` and `fleet tree clean`, to list and remove task worktrees.
- A Claude Code plugin with `/fleet:review`, `/fleet:critique` and `/fleet:handoff`, and equivalent commands for Codex and `agy` where supported.
- Structured findings (JSON) and a record of confirmed findings per vendor, so users can see what each reviewer caught.
- An automatic stand-in on another CLI when quota is low.
- `fleet review --pr N --comment`, to post findings on a pull request.
- `fleet init --suggest`, and `fleet init --vendor` to pin a copy of the engine in the project, for example for CI.
- More bundled skills: one for trimming test suites and a reviewer template for critical paths.
