# Architecture

How Fleet works inside, for contributors and for anyone who wants to check what it does before trusting it. Fleet is a set of Bash scripts that use `git`, `jq` and [bubblewrap](https://github.com/containers/bubblewrap). It has no server, no database and no background process: each command starts, does its work and ends.

## The parts

```mermaid
flowchart LR
    you[You or your agent] --> fleet[bin/fleet]
    fleet --> launcher[Launcher<br>claude.sh, codex.sh, agy.sh]
    fleet --> other[Other commands<br>init, tree, quota, handoff, doctor]
    launcher --> box[worker_box.sh]
    box --> registry[registry.sh<br>models and tiers]
    box --> config[config.sh<br>project settings]
    box --> gate[worker_quota.sh<br>quota check]
    box --> sandbox[[Sandbox<br>vendor CLI on a copy]]
    sandbox --> check[Patch check]
    check --> tree[Your worktree]
```

| File | Responsibility |
| --- | --- |
| `bin/fleet` | Reads the command, finds the project and starts the right script |
| `scripts/claude.sh`, `codex.sh`, `agy.sh` | What is special about one CLI: its login, its options and how to read its result |
| `scripts/worker_box.sh` | Everything the launchers share: arguments, the saved step, the copy, the sandbox and the patch check |
| `scripts/registry.sh`, `templates/tiers` | Which models and efforts each CLI may run, by tier |
| `scripts/models_check.sh` | `fleet models --check`: the list against what the CLIs offer |
| `scripts/config.sh` | `.fleet/config` and the critical paths |
| `scripts/worker_quota.sh`, `quota.sh` | The check before a run, and `fleet quota` with its ranking |
| `scripts/handoff.sh` | Runs a saved step on another CLI, or a step of `agy` on its other model family |
| `scripts/worktree.sh` | `fleet tree new` |
| `scripts/project_setup.sh` | `init`, `update --project`, `uninstall --project` |
| `scripts/project.sh` | Shared helpers: the project of a checkout, its default branch, files from a commit, the vendor CLIs |
| `scripts/worker_prompts/` | Fleet's prompts for review, attack and critique |
| `scripts/doctor.sh`, `install.sh` | Check the computer; install, update and remove Fleet |
| `scripts/vendor_login.sh` | Shows the CLIs and their logins in `fleet init`, and offers to set them up |
| `templates/project/`, `templates/hooks/` | What `fleet init` writes into a project |

## What happens in a run

```mermaid
sequenceDiagram
    participant A as You or your agent
    participant F as Fleet
    participant S as Sandbox
    participant V as Vendor
    A->>F: fleet task codex brief.md
    F->>F: check place, options, model, timeout
    F->>F: save the step for handoff
    F->>V: ask the CLI for its quota
    F->>F: copy the login, check that it lasts
    F->>F: copy the repository, take a fingerprint
    F->>S: start the CLI without prompts
    S->>V: model requests
    S-->>F: answer and changed copy
    F->>F: check the patch and the worktree
    F-->>A: answer, patch applied or saved
```

1. **Check.** Fleet finds the project, reads its settings and models from the default branch, and refuses what cannot work: a wrong place, a review without changes, a model that is not listed. A diff with a critical path makes the review strict.
2. **Save the step**, so that `fleet handoff` can run it again elsewhere.
3. **Login and quota.** The run stops here if too little is left. The order of the two differs between the CLIs.
4. **Copy.** A new repository in a temporary directory gets the commits. Tasks and critiques also get the changed and new files. Before a task that writes, Fleet takes a fingerprint of the worktree.
5. **Run.** The CLI runs in the sandbox with a time limit. Its own hooks and extensions are off as far as the CLI allows, because the sandbox is the limit.
6. **Result.** Each launcher reads its CLI's JSON output. A CLI that ends without a real answer is a failed run, even with exit code 0.
7. **Patch check**, only for tasks that write. Fleet computes the patch with a Git directory that the sandbox never saw, checks it, applies it and looks at the worktree again.
8. **End.** The temporary directory is deleted, also after Ctrl-C, and the step records how it ended.

## What is trusted

```mermaid
flowchart TB
    subgraph trusted [Trusted]
        engine[Fleet in ~/.local/share/fleet]
        base[Default branch:<br>settings, models, review rules]
    end
    subgraph limited [Checked or limited]
        branch[The branch under review]
        record[.fleet/installed.json]
        step[Saved steps]
    end
    subgraph untrusted [Not trusted]
        worker[The worker and its patch]
    end
    engine --> worker
    base --> engine
    branch --> engine
    worker -->|patch check| engine
```

- **The engine lives outside the project**, so an agent that edits project files does not change the sandbox or the checks.
- **Rules come from the default branch or the review's base**, never from the branch under review. A branch cannot weaken its own review.
- **Files are read, not run.** Settings, models, the install record and saved steps are parsed and checked field by field.
- **The worker is not trusted with your files, but it is trusted with the code and its login.** The network is open. [Safety](safety.md) lists what this means.

## Where Fleet keeps things

| Place | Content | Removed by |
| --- | --- | --- |
| `~/.local/share/fleet/<version>/`, with the link `current` | The engine. A run stays on the version it started with. | `fleet uninstall` |
| `~/.local/bin/fleet` | Link to the engine | `fleet uninstall` |
| `.fleet/` and entries in the CLI settings files | The project's settings, rules, skill and edit guard | `fleet uninstall --project` |
| `.trees/<name>` | Worktrees for tasks | `git worktree remove` |
| `fleet-handoff/` in the checkout's Git directory | The last step of each CLI | `fleet uninstall --project`, or with the worktree |
| The temporary directory | The copy and the login during a run; refused patches | The end of the run; refused patches stay |

## Decisions and their reasons

- **The vendors' own CLIs, not their APIs.** Fleet uses the login and the subscription you already have, and needs no keys.
- **A copy, not your checkout.** A worker that goes wrong can only damage its copy.
- **One patch, accepted or refused as a whole.** A half-applied patch is harder to understand than a refused one.
- **No automatic choice of CLI.** You or your agent name the CLI, so it is always clear which vendor gets your code.
- **Bash and `jq`.** The scripts can be read before you run them, and there is nothing to build.

Planned changes are in the [roadmap](plan.md). To work on Fleet, read [Contributing](../CONTRIBUTING.md).
