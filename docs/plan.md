# Launch plan

Goal: make onboarding, adoption, and retention easy for a public release. The target product is described in [Fleet design](design.md). Track each phase as a GitHub issue and close it with the pull request for its last feature (`Closes #N`).

## Decisions

- Name: Harness Fleet, with the `fleet` command.
- macOS sandbox: Seatbelt, with a Lima VM as the fallback.
- No Python. Bash 5.2 or newer, Git, and jq 1.8.1 or newer, on the latest Ubuntu LTS and the latest macOS. Tests use bats-core.
- The engine is installed at user level. Customizable parts live in the project's `.fleet/`, and skills are linked from there.
- Install with an install script, Homebrew, or a manual clone.
- No token copies. `fleet init` runs missing vendor logins with each CLI's own login command.
- Instruction file: `CLAUDE.md` by default. Fleet detects the existing setup, appends one marked block, and links the other file to it.
- Strict review on critical paths is opt-in.
- The source project stays anonymous. Its commit count is the public proof.
- No claims about other tools' failures. Comparisons state what Fleet adds.

## Phases

1. **Remove Python** ([#21](https://github.com/GLahotiTech/harness-fleet/issues/21)). Port `worker_quota.py`, `install-hooks.py` (now `install-hooks.sh`, with `--remove`), the JSON handling in each launcher, the edit guard, and the doc checker to Bash and jq. Require Bash 5.2 or newer and jq 1.8.1 or newer, and check both in the doctor. Add a `timeout` fallback and replace GNU-only options. Move the tests to bats-core. Behaviour stays the same.
2. **`fleet` entry point and install.** Add `install.sh`, the user-level layout, `fleet doctor --fix`, `fleet update`, and a Homebrew tap.
3. **Project integration.** Add `fleet init` (vendor detection and login, instruction block, `.fleet/` templates, skill links, permissions, hooks), `fleet uninstall`, and `fleet update --project`.
4. **Tiers and review commands.** Add the `.fleet/tiers` registry in place of the hardcoded model lists, `--tier`, `fleet models`, `fleet quota`, `fleet critique`, `fleet review` from the current directory, opt-in `--strict` with critical paths, and `fleet handoff`.
5. **Credentials without copies.** Bind the CLI's own login and allow one worker per CLI at a time.
6. **macOS.** Add the Seatbelt backend and APFS clones, plus macOS CI.
7. **Launch.** Rewrite the README around the value proposition and record a demo of an in-chat request starting `fleet review`. Add issue templates, a changelog, the first tagged release, and an announcement.

## How to build the phases

- Open one tracking issue per phase and link it here once it exists. Open one issue per feature outcome, using the open-point template, and link it from the phase issue.
- Keep each feature small enough for a reviewable pull request: about 400 changed lines or fewer, excluding tests.
- Follow the phase order. Start a feature only after everything it depends on has merged to main.
- While a pull request waits for the maintainer, plan and critique the next independent feature.
- Do not stack a branch on an unmerged one unless the maintainer agrees.
- A feature that writes to a project or a home directory ships with its removal ([#34](https://github.com/GLahotiTech/harness-fleet/issues/34)).

## Model tiers for this project's work

Tier names, example models, and effort rules are in [Project workflow](../WORKFLOW.md#choose-a-model-tier-and-effort), and the registry design is in [Fleet design](design.md#model-tiers). Here is how the phases above map to tiers:

- **Low:** find every use of `python3` in the scripts, run the test suite and report failures, and rename a flag across files.
- **Mid:** port one script from Python to Bash and jq, write a bats test, add a `fleet` subcommand that wraps an existing launcher, and update docs.
- **High:** design the `.fleet/tiers` registry, the Seatbelt backend, and credential binding, debug a sandbox or patch-gate failure, and make the final review of any change to `worker_box.sh`, the quota gate, or the edit guards.
- **SOTA:** none planned. Use it only when the maintainer asks.

Effort follows the workflow rules. Expect `high` mainly on steps at the trust boundary (sandbox, credentials, patch gate). The planned product narrows this further to critical paths, as the design describes.

## Later

- A Claude Code plugin with `/fleet:review`, `/fleet:critique`, and `/fleet:handoff`, plus equivalent custom commands for Codex and `agy` where supported.
- Structured findings (JSON) and a per-vendor ledger of confirmed findings, so users can see what each reviewer caught.
- Automatic stand-in fallback when quota is low.
- `fleet review --pr N --comment` to post findings on a pull request.
- `fleet init --suggest`.
- Bundled skills: a test-suite trimming skill and a critical-path reviewer agent template.

## Before going public

- Check each vendor's terms for automated, headless use of a subscription login, and document API-key login as an alternative.
- Make the trust boundary prominent: workers share the host network, and edit hooks do not inspect shell commands.
- Add smoke tests against pinned versions of each CLI, and publish the tested versions.

## Open questions

- Verify that Claude Code, Codex, and `agy` follow symlinked skill directories and a symlinked `AGENTS.md` or `CLAUDE.md`. Check which instruction file `agy` reads.
- Find the login-status and login commands for each CLI, and the Codex and `agy` permission-rule formats that let `fleet *` run.
- Decide whether one worker per CLI at a time is acceptable, or whether parallel runs need a per-run token strategy.
