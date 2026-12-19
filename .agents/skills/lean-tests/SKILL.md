---
name: lean-tests
description: Make the test suite faster and smaller without losing protection - measure, explain skips, remove dead or redundant tests, plan speed-ups, get the plan critiqued, implement. Use when the suite is slow, a run reports unexpected skips, or the maintainer asks to speed up or reduce tests.
---

# Lean tests

Make the suite faster and smaller with no loss of protection. Remove a test only when another one still fails for the same bug. Follow [WORKFLOW.md](../../../WORKFLOW.md): issue, task worktree, critique, approval, review.

## Measure

Work from the task worktree. Some fixtures copy the whole checkout, so a run in the primary checkout also copies `.trees/` and is slower.

Check `pgrep -af unittest`, `uptime` and `nproc` first. If another suite is running or the load is high, do the static work below and measure later. Run one measurement at a time, and record the commit, command, cores and load. Discard a run if other load appeared during it.

```bash
python3 -B -m unittest discover -s tests --durations 50
```

- `--durations` needs Python 3.12 or newer. The durations include `setUp` and cleanups, but not `setUpClass` or imports. `--durations 0 -v` lists every test. Add them up per class and per module.
- Compare with the time of the CI step. CI runs the tests in parallel.
- Serial runs can be several times slower on a computer whose idle cores run at a low clock. Pin them to one core with `taskset -c 0`, before and after.
- Look for repeated `git init` and tree copies in `setUp`, `subTest` loops that start a launcher or `fleet` each time, loops that kill or fail a command at every step, real `sleep` and timeouts, and many short `jq` or `git` processes.
- A slow test can point at a slow script. Fix the script if users wait for it too.

## Explain skips

List them with `python3 -B -m unittest discover -s tests -v 2>&1 | grep skipped` and `grep -rnE 'skipTest|skipUnless|skipIf|expectedFailure' tests`. Find the cause of each one:

- **Run it** with a synthetic fixture or a fake CLI where that still proves the behavior. Ask the maintainer before adding a dependency to the host or CI.
- **Delete it** when the code it tests is gone.
- **Keep it** when it needs something real, such as user namespaces, the Codex CLI, a locale, a non-root user, or an opt-in benchmark. The reason must say what is missing.

The real bubblewrap smoke test must run in CI. `FLEET_REQUIRE_BWRAP=1` makes it fail there instead of skipping.

## Reduce

Every removal needs evidence:

| Kind | Evidence |
| --- | --- |
| Dead | The script, function, option or message is gone, or the test only exercises its own fake |
| Duplicate | Same scenario and same assertion under another name |
| Overlap | A broader test fails for the same bug. Keep the one whose failure points at the cause |
| Mergeable | Several tests pay for the same setup to check one thing each. Use one test with `subTest`, and drop cases that reach the same branch |
| Oversized | The fixture is larger than the rule needs |
| Tautology | The expected value comes from the code under test |

- For every non-trivial removal, break the code that the test guards and confirm that another test fails. Do this in the task worktree without any other uncommitted change to that file, then restore the file and check `git diff`.
- Classes that inherit another test class run its tests again. The SHA-256 classes do this on purpose. Reduce them only to cases where the object format cannot matter, with the same evidence.
- Do not remove tests that guard a safety boundary: the sandbox and login copy, the patch gate and worktree fingerprint, the edit guard, the quota gate, permission entries, and what install, uninstall and project setup may write or delete. Do not remove regression tests for fixed bugs either (`git log -S'<test name>'`). Make them faster.
- Log each removal: test id, why it is redundant, and what still covers it.

## Speed up

Let the measurements decide the order. Prefer the largest saving for the least effort.

1. Build an expensive fixture once, in `setUpClass` or a module-level template, and give each test its own copy. Share it directly only if no test writes to it.
2. Copy only the files a fixture needs, and use smaller data.
3. Wait for a condition instead of sleeping. Use an existing timeout setting or a fake command to shorten a deadline. Do not add a production option only for tests.
4. Test pure logic by calling the script or function directly. Keep at least one test of each path through the real entry point.
5. Split a test that dominates a parallel run.

`tests/run.py` runs the tests in parallel, as CI does, and lists the slowest. The minimum time is the total CPU time divided by the CPUs, or the longest single test. `--changed` runs only the modules that a change can affect; never use it to measure or for the final check. Use about half the cores on a computer you share:

```bash
python3 -B tests/run.py "$(( ($(nproc) + 1) / 2 ))"
```

Changing the CI command, adding a test runner, or moving a test out of the default run needs the maintainer's approval. An opt-in test hides cost and protects less. Keep tests free of real logins, real vendor calls, network access and the user's real `HOME`, and do not make them depend on timing.

## Plan and implement

1. Write the plan in a brief under `.trees/briefs/`: measured cost, change, expected saving, risk, and what still guards the behavior. Include the skip decisions and the removal list.
2. Get the critique that WORKFLOW.md requires. Ask for lost coverage, overestimated savings, shared state between tests, and cheaper alternatives. Do not tell the critic your conclusion.
3. Answer each point with file and line. Show the maintainer the plan, what the critique changed, and open questions with recommendations. Wait for approval.
4. Commit one theme at a time: skips, removals, shared setup, data size, waiting. Run the affected modules after each.
5. At the end, run the full checks from `CLAUDE.md`, then the serial `unittest discover`, to catch order dependence. If you added shared setup, also run the affected tests one by one.

## Report

- Before and after under the same conditions: wall time, test count, skips, and the ten slowest tests.
- Every removed test with what still covers it, and the result of its mutation check.
- What you did not run. Claim only savings you measured.

Put these numbers in the pull request, not in the docs, because they go stale. Use [doc-update](../doc-update/SKILL.md) if commands or docs changed. The maintainer merges.
