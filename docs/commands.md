# Commands

`fleet help` prints every command and option. This page explains them. `<cli>` is `claude`, `codex` or `agy` (Antigravity).

| Request | Command | Sees | Changes your files |
| --- | --- | --- | --- |
| Find defects in a branch | `fleet review <cli>` | Committed changes | No |
| Try to break a change | `fleet attack <cli> [-- <focus>]` | Committed changes | No |
| Test a plan before building | `fleet critique <cli> <plan.md>` | The checkout as it is now | No |
| Answer a question about the code | `fleet task <cli> <brief.md> --read-only` | The checkout as it is now | No |
| Do a task | `fleet task <cli> <brief.md>` | The checkout as it is now | Yes, if the patch passes the checks |
| Run the last step on another CLI | `fleet handoff <cli>` | As the saved step | As the saved step |

More commands: `fleet tree new <name> [base]` makes a worktree `.trees/<name>` on the branch `task/<name>` and prints its path. `fleet quota` and `fleet models` show limits and models. `fleet config critical` edits the [critical paths](#strict-reviews). `fleet init`, `update --project` and `uninstall --project` are in [Set up a project](project-setup.md), and `fleet doctor`, `update` and `uninstall` in [Install](install.md).

## Where to run them

Fleet works on the Git checkout you are in, also from one of its subdirectories.

- **Read-only runs** work in the main checkout or in any worktree, and leave it unchanged.
- **A task that writes** needs a worktree directly under `.trees/`. Make it with `fleet tree new`.

`fleet tree new <name>` starts from `[base]`, else `base=` in `.fleet/config`, else the remote's default branch (`origin/HEAD`). Without one, it starts from what the main checkout has checked out. It does not fetch, so run `git fetch` first to get what was merged on the remote.

Refused are submodules, checkouts with a separate Git directory, a checkout that contains your home directory, and one that overlaps a path the sandbox mounts (`~/.claude`, `~/.codex`, `~/.gemini`, `~/.local/bin`, `~/.local/share/uv`, the Codex release directory).

## Review and attack

Both compare the branch with a base: `--base <ref>`, else `base=` in `.fleet/config`, else the default branch (`origin/HEAD`, else `main`, else `master`). If there is none of these, you must pass `--base`. They read **committed** changes only. They warn how many uncommitted paths they leave out, and refuse a branch without changes.

`--goal <text>` tells the reviewer what the change should achieve. `attack` also takes a focus after `--`:

```bash
fleet review codex --goal 'Retry failed uploads three times'
fleet attack agy -- 'Check failure and retry behavior'
```

Every review uses Fleet's prompt and adds your [project rules](project-setup.md#your-own-review-rules).

## Tasks and critiques

A worker sees only your brief and the repository, and remembers nothing from earlier runs. Write down the goal, the files that matter, what may change, how to check it and what to return.

A worker cannot change dotfiles and paths below them (`.github/`, `.gitignore`), `CLAUDE.md`, `AGENTS.md` or `GEMINI.md`: a patch with one of them is refused as a whole. Say in the brief to leave them out. `fleet` does not exist inside the sandbox, so do not ask a worker to call it.

A worker does not get files that Git ignores, such as `node_modules` or build output. The one exception is a `.venv` directory in the worktree, which is mounted read-only, so prepare it first. If the checks need other dependencies, say in the brief how to install them, or run those checks yourself afterwards.

## Models, tiers and effort

| Tier | Use it for | Claude | Codex | `agy` |
| --- | --- | --- | --- | --- |
| `entry` | Finding facts, running a command, mechanical edits | `haiku` | `gpt-6-luna` | `gemini-helium-low` |
| `general` | Routine code, tests, docs, normal reviews | `sonnet` | `gpt-6.1-terra` | `gemini-helium-medium` |
| `expert` | Design, hard debugging, risky changes, `attack` | `opus` | `gpt-6.2-sol` | `gemini-4-neon-medium` |
| `sota` | Only with your explicit yes, `--sota` | `fable` | `gpt-6.3-astra` | `gemini-4-carbon-medium` |

These are the defaults. `fleet models` prints the full list with this project's changes. **Nothing else runs:** a model, an effort or a pair of them that is not in the list is refused. The list covers the workers that Fleet starts, not the model you pick in your own chat or a harness's own subagents.

- `--tier` chooses the tier. Without it and without a named model, `attack` and [strict reviews](#strict-reviews) use `expert` and the others `general`. `sota` also needs `--sota`.
- `--model <name>` names one model of the list instead, on `task`, `review`, `attack` and `critique`. The rules for its tier apply: a `--tier` that contradicts it is refused.
- `--effort low|medium|high` chooses how much the model thinks. The default is `medium`, also for `expert`. `attack` refuses `low`.
- `--effort xhigh` runs a model above `high`, if the list allows it. Like `sota` it needs an explicit yes: no default, strict review, variable or handoff picks it.
- With `agy` the effort is the end of the model's name. `--model gemini-4-neon --effort high` and `--model gemini-4-neon-high` run the same model, and a contradicting `--effort` is refused. One model can be in two tiers with different efforts, such as `gemini-helium`: the effort then decides the tier, or `--tier` decides the effort.
- `CLAUDE_MODEL`, `CODEX_MODEL` and `AGY_MODEL` name a model too, under the same rules, and `--model` wins. `CLAUDE_EFFORT` and `CODEX_EFFORT` set the effort, and `--effort` wins. An empty variable counts as not set. Inside Claude Code, `CLAUDE_EFFORT` is ignored because Claude Code sets it for itself.

Every run prints its model, tier and effort before it starts.

### Change the model list

Write lists in `.fleet/tiers`, one section per harness:

```ini
[codex]
general = gpt-6.1-terra gpt-6.1-sol

[agy]
efforts = low medium high
general = claude-sonnet-5-5 gemini-helium:medium,high
sota    =
```

- A line **replaces** Fleet's whole list for that harness and tier. Tiers you leave out stay as Fleet ships them, and an empty one has no models.
- The first model is the default of its tier.
- `name:medium,high` gives the efforts a model may use. Without it, the `efforts` line of the section applies, else Fleet's. An `efforts` line covers only the lists you write in that section, not the ones that stay as Fleet ships them.
- For `agy`, write the name without its effort. Fleet reads the family from the start of the name: `gemini-`, `claude-` or `gpt-`.
- Orchestrator models are refused. A bad line stops the run and is named by its number.

`fleet models --check` asks `agy` and Codex which models they offer. It names listed ones that are gone (exit code 1) and offered ones that are not listed. Claude Code has no command for this. No model is called.

## Strict reviews

Some paths deserve more care. Name them once:

```bash
fleet config critical add 'src/auth/*'
fleet config critical ls
fleet config critical rm 'src/auth/*'
```

A glob matches a whole path, and `*` also matches `/`, so this covers everything below `src/auth`. The command edits `.fleet/config` in the checkout you are in, which `fleet init` must have written. `add` warns when no tracked file matches.

A review that touches a critical path, or has `--strict`, uses an Expert model at high effort. Lower choices are refused. The run prints the paths that caused it, counts both sides of a rename, and warns when `--base` leaves out a critical change. A critical change needs strict reviews from two model families, so it ends by naming the commands for another family. Fleet does not start one: you or your agent do.

## Project settings

`.fleet/config` has one `key=value` per line:

- `base=<ref>`: what a review compares against and `fleet tree new` starts from.
- `timeout=<number>[s|m|h]`: how long a worker may run, at most two hours.
- `critical=<glob>`: see [Strict reviews](#strict-reviews).

An option wins over an environment variable, which wins over this file, which wins over the built-in default. A bad line stops the run and is named by its number.

Fleet reads `.fleet/config` and `.fleet/tiers` from the last commit of the default branch, and never runs them. A branch cannot change its own rules, and a change counts once it is merged.

## Time

A run takes minutes. It is stopped after 30 minutes unless `CLAUDE_TIMEOUT`, `CODEX_TIMEOUT`, `AGY_TIMEOUT` or `timeout=` says otherwise (`45m`, `2h`; two hours at most). An agent should start it in the background or with a long timeout, wait, and not start it twice.

Runs can overlap, also of the same CLI. Give each task that writes its own worktree.

## Results and exit codes

The answer is on stdout. Messages, such as the model or a refusal, are on stderr. `fleet handoff` first prints one line about the step on stdout.

| Exit code of a run | Meaning | What to do |
| --- | --- | --- |
| 0 | The run finished. A review that found defects also ends with 0. | Read the answer. |
| 1 | The run failed, its patch was not applied, or the patch was applied but could not be confirmed. | Read the message and `git diff` before you repeat it. |
| 2 | Refused before the worker started, or a wrong option. | See the next table. |
| 129, 130, 143 | Stopped by a signal, such as Ctrl-C. During the quota check this ends with 2. | |

An accepted patch is already in your worktree, uncommitted. Read it before you run it. A refused patch is saved in the temporary directory, and its path is printed.

## Why a run was refused

| Message contains | Reason | What to do |
| --- | --- | --- |
| `Quota is below 3.5%` | The CLI has too little quota left. | Wait for the reset that is printed, or `fleet handoff <other cli>`. After a run in `agy`, `fleet handoff agy` uses its other model family. `--low-quota` runs anyway. |
| `run codex in a terminal once` | The Codex login is missing or ends too soon. | Start `codex` once, or `codex login`. |
| `Antigravity's terminal sandbox` | `agy` ran `fleet` inside its own sandbox. | Run it [outside that sandbox](project-setup.md#permissions). |
| `is not logged in` | There is no saved login. | Log in to that CLI. |
| `Expected a Codex release` | Codex is not the standalone version. | `fleet doctor --fix` |
| `Nothing to review` | The branch has no committed changes. | Commit first, or check `--base`. |
| `Expected a linked worktree directly under` | A task that writes was started elsewhere. | `fleet tree new <name>`, then run it there. |
| `is SOTA; pass --sota` | The most capable tier needs an explicit yes. | Ask the person who pays for it. |
| `xhigh needs an explicit` | A variable or a full `agy` name asked for `xhigh`. | Ask the person who pays for it, then add `--effort xhigh`. |
| `may not run at` | The list does not allow this effort for the model. | Another `--effort`, or [change the list](#change-the-model-list). |
| `A strict review needs` | The tier or effort is too low for a critical path. | Leave out `--tier`, `--effort` and `--model` (or unset `<CLI>_MODEL`), or name a model that is strong enough. |
| `secret-like path` | A changed tracked file looks secret. | Keep it out of Git. See [Safety](safety.md#secrets). |

## Quota and handoff

Before each run Fleet asks the CLI for its limits, without calling a model. It refuses when less than 3.5% is left in a window that applies to the model. A limit that cannot be read causes only a warning. `--low-quota` skips the check for one run; an agent should use it only with your yes. `WORKER_QUOTA_MIN` changes the 3.5, and 0 turns the check off.

`fleet quota` shows all limits of all installed CLIs: percent left, reset time, and the tiers they affect. It exits with 0 if at least one CLI answered. Each query may take 60 seconds (`WORKER_QUOTA_SECONDS`). Claude's limits are those of the [account that the workers use](install.md#how-fleet-finds-the-clis-and-their-logins).

It ends with a ranking, so that quota that would expire is used first. The score is the weekly percent left, divided by the hours until it resets (at least 5). It is scaled down when the short window has less than 20% left or the week less than 10%.

- Gemini and Claude in `agy` count separately, and so does a Claude model with a weekly limit of its own.
- The harness that runs your session ranks last once it has less than 30% of its short window or 10% of its week, so that your chat can go on. Fleet recognizes it by the variables it sets; `--orchestrator claude|codex|agy|none` says it by hand. A worker token file for Claude is taken for another account, which has no reserve; if it is the same one, pass `--orchestrator claude`.
- Not ranked: SOTA models, anything below 3.5%, and limits that cannot be read.

Fleet never picks a harness from it. You or your agent do, because a review also needs another model family.

A run saves its step once its place, options and model are accepted: the brief or plan, the base commit, goal, focus, tier, effort, and how it ended. `fleet handoff <cli>` runs the newest step again on another CLI at the same tier, whether it was refused, failed or finished, and `--from <cli>` takes the newest step of that CLI. `--model <name>` names the model, which must be of the same tier.

- `fleet handoff agy` also takes a step that `agy` ran, and runs it on its other model family, Gemini or Claude. For a step of another CLI it takes the family that is first in the quota ranking (the first in the model list if the quota cannot be read), unless `AGY_MODEL` is set. It prints the model. `--model <name>` chooses it yourself. The family that Fleet takes can be the one that wrote the work, so name a model when you need a second opinion. Claude and Codex have one family and cannot take their own step. Fleet lists no Claude model for `agy` at the Entry and SOTA tiers or at `xhigh`, so such a step cannot move from Gemini to Claude.
- It starts from the beginning and does not continue a half-done run.
- The brief is the saved text, even if the file changed. You are told when `HEAD` has moved.
- A strict review stays strict, and a read-only task stays read-only. `sota` needs `--sota` again, and `xhigh` becomes high unless you add `--effort xhigh`. `--low-quota` is not saved.
- An effort you chose is kept, or refused if the other CLI does not have it. Otherwise the other CLI's default applies.
- A run that was refused earlier, for example with `Nothing to review`, saves nothing. `fleet handoff` would then take an older step, so read the line it prints about the step.
- A checkout keeps one step per CLI. It is in the checkout's Git directory (`fleet-handoff/`), readable only by you, without anything from a login. Removing the worktree removes it.

## Use the scripts without installing

From a clone, `bin/fleet` works like the installed command. The launchers below it take the checkout as an argument:

```bash
tree=$(./scripts/worktree.sh /path/to/my-project docs-example)
./scripts/claude.sh task "$tree" brief.md
./scripts/codex.sh review "$tree"
./scripts/agy.sh adversarial "$tree" -- 'Check failure and retry behavior'
```

`adversarial` is the launchers' name for `attack`. Each launcher has `--help`.
