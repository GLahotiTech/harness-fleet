# Launch plan

Goal: make onboarding, adoption, and retention easy for a public release. The target product is described in [Fleet design](design.md). Track each phase as a GitHub issue and close it with the pull request for its last feature (`Closes #N`).

## Decisions

- Name: Harness Fleet, with the `fleet` command.
- Ubuntu 26.04 comes first. macOS is paused and has its own plan in [#40](https://github.com/GLahotiTech/harness-fleet/issues/40). Nothing else waits for it.
- Installing and using Fleet needs Bash 5.2 or newer, Git, jq 1.8.1 or newer, and bubblewrap, but no Python. Only the tests use Python.
- The engine is installed at user level. Customizable parts live in the project's `.fleet/`, and skills are linked from there.
- Install with an install script or a manual clone. A Homebrew tap comes with macOS.
- Runs of the same CLI work in parallel, from any project, terminal, or orchestrator. There is no limit of one run per CLI.
- Fleet uses the login that each CLI already has. If a CLI is logged out, Fleet says so and gives its login command. `fleet init` can run that command.
- `fleet` calls the current launcher scripts. They stay as internal parts, and the docs show only `fleet`.
- Instruction file: `CLAUDE.md` by default. Fleet detects the existing setup, appends one marked block, and links the other file to it.
- Strict review on critical paths is opt-in.
- The source project stays anonymous. Its commit count is the public proof.
- No claims about other tools' failures. Comparisons state what Fleet adds.

## Phases

1. **Remove Python** ([#21](https://github.com/GLahotiTech/harness-fleet/issues/21)), done. The quota gate, the launchers, the worktree fingerprint, the edit guard, the hook installer (with `--remove`), and the doc checker run on Bash and jq. The doctor checks for Bash 5.2 and jq 1.8.1. The tests stay in Python.
2. **`fleet` entry point and install** ([#43](https://github.com/GLahotiTech/harness-fleet/issues/43)), done. `fleet` runs today's launchers, the doctor (with `--fix`) and `tree new`. `install.sh` installs a clone's HEAD, or the latest tag (main until the first tag exists). `fleet update` and `fleet uninstall` act on the user install.
3. **Project integration** ([#50](https://github.com/GLahotiTech/harness-fleet/issues/50)), done. Adds `fleet init` (vendor detection and login, instruction block, `.fleet/` templates and project prompts that add to Fleet's own, skill links, permissions for `task`, `review`, `attack`, `tree`, `doctor` and `version` only, with the `agy` rule printed and not written, and the edit guard), `fleet uninstall --project`, and `fleet update --project`. `.fleet/config` and `.fleet/tiers` come in Phase 4.
4. **Tiers and review commands** ([#57](https://github.com/GLahotiTech/harness-fleet/issues/57)). In this order:
   - [#55](https://github.com/GLahotiTech/harness-fleet/issues/55): a table test of today's model rules, then the tier names Entry, General, Expert and SOTA.
   - [#58](https://github.com/GLahotiTech/harness-fleet/issues/58): a model registry in place of the hardcoded lists, with `.fleet/tiers`, `--tier`, `--effort` and `fleet models`.
   - [#59](https://github.com/GLahotiTech/harness-fleet/issues/59): `fleet review` from the current directory, and `fleet critique`.
   - [#60](https://github.com/GLahotiTech/harness-fleet/issues/60): `fleet quota`.
   - [#61](https://github.com/GLahotiTech/harness-fleet/issues/61): `.fleet/config`, critical paths and opt-in `--strict`.
   - [#62](https://github.com/GLahotiTech/harness-fleet/issues/62): `fleet handoff`.
5. **Logins.** When a CLI is logged out or its login is about to expire, every command says so in the same way and gives the login command. Keep runs of the same CLI parallel.
6. **macOS, paused.** See [#40](https://github.com/GLahotiTech/harness-fleet/issues/40). Phase 7 does not wait for it.
7. **Launch.** Rewrite the README around the value proposition and record a demo of an in-chat request starting `fleet review`. Add issue templates, a changelog, the first tagged release, and an announcement.

## How to build the phases

- Open one tracking issue per phase and link it here once it exists. Open one issue per feature outcome, using the open-point template, and link it from the phase issue.
- Open as few pull requests as possible. Build and review each feature on its own branch, as one commit plus fixes. Merge the finished features of a batch into one integration branch, and open one pull request for it.
- Keep each feature small, about 400 changed lines or fewer, excluding tests, so that the pull request can be read feature by feature.
- Follow the phase order. Start a feature only after everything it depends on is on main or on the integration branch of its batch. The maintainer agrees to building on that branch. Any other unmerged branch needs agreement first, as the [workflow](../WORKFLOW.md) says.
- While a pull request waits for the maintainer, plan and critique the next independent feature. Do not build on it before it has merged, unless the maintainer agrees.
- A feature that writes to a project or a home directory ships with its removal ([#34](https://github.com/GLahotiTech/harness-fleet/issues/34)).

## Model tiers for this project's work

Tier names, example models, and effort rules are in [Project workflow](../WORKFLOW.md#choose-a-model-tier-and-effort), and the registry design is in [Fleet design](design.md#model-tiers). Here is how the phases above map to tiers:

- **Entry:** find every use of a command in the scripts, run the test suite and report failures, and rename a flag across files.
- **General:** write a script in Bash and jq with its tests, add a `fleet` subcommand that wraps an existing launcher, and update docs.
- **Expert:** design the `.fleet/tiers` registry and credential binding, debug a sandbox or patch-gate failure, and make the final review of any change to `worker_box.sh`, the quota gate, or the edit guards.
- **SOTA:** none planned. Use it only when the maintainer asks.

Effort follows the workflow rules. Expect `high` mainly on steps at the trust boundary (sandbox, credentials, patch gate). The planned product narrows this further to critical paths, as the design describes.

## Later

- A Claude Code plugin with `/fleet:review`, `/fleet:critique`, and `/fleet:handoff`, plus equivalent custom commands for Codex and `agy` where supported.
- Structured findings (JSON) and a per-vendor ledger of confirmed findings, so users can see what each reviewer caught.
- Automatic stand-in fallback when quota is low.
- `fleet review --pr N --comment` to post findings on a pull request.
- `fleet init --suggest`, and `fleet init --vendor` to pin a copy of the engine in the project.
- Bundled skills: a test-suite trimming skill and a critical-path reviewer agent template.

## Before going public

- Check each vendor's terms for automated, headless use of a subscription login, and document API-key login as an alternative.
- Make the trust boundary prominent: workers share the host network, and edit hooks do not inspect shell commands.
- Add smoke tests against pinned versions of each CLI, and publish the tested versions.

## Open questions

- Verify that Claude Code, Codex, and `agy` follow symlinked skill directories and a symlinked `AGENTS.md` or `CLAUDE.md`. Check which instruction file `agy` reads.
- Find the login-status and login commands for each CLI, and the Codex and `agy` permission-rule formats that let `fleet *` run.
