#!/usr/bin/env python3
"""Run the tests of `unittest discover -s tests` in parallel, one test at a time per process. CI runs this.

Usage: python3 -B tests/run.py [jobs] [--changed [base]]
--changed runs only the modules that the changes since the merge base with base (default: main) can affect,
uncommitted and new files included. It runs everything when it cannot tell. Use it while you work; CI and the
last run before a pull request run everything.
Prints each failure when it happens, then the skipped tests, the slowest tests and the total.
"""

import argparse
import multiprocessing
import os
import re
import subprocess
import sys
import time
import unittest
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Started first, so that no long test is left running alone at the end. A wrong entry only costs time.
SLOW = ("test_hung_and_endless", "test_killed", "test_signal", "test_update_killed", "test_init_then_uninstall",
        "test_edit_during_the_apply")

# For --changed: the test modules whose programs or assertions use a file. Files that nearly every module uses
# (worker_box.sh, project.sh, config.sh, registry.sh, worktree.sh, bin/fleet, templates/tiers) are left out on purpose: an unlisted file runs everything.
PROJECT = ("test_project_interrupt", "test_project_permissions", "test_project_setup", "test_project_update")
INIT = (*PROJECT, "test_setup", "test_vendor_login")
REVIEWS = ("test_claude_launcher", "test_config", "test_current_dir", "test_handoff", "test_project_setup", "test_quota",
           "test_result_parsing", "test_setup", "test_tiers")
AFFECTS = {
    "install.sh": ("test_install", "test_update"),
    "scripts/agy.sh": (*REVIEWS, "test_fingerprint", "test_fleet"),
    "scripts/claude.sh": (*REVIEWS, "test_fleet", "test_update"),
    "scripts/codex.sh": (*REVIEWS, "test_fleet", "test_install"),
    "scripts/doctor.sh": (*INIT, "test_current_dir", "test_doctor", "test_fleet", "test_quota", "test_versions"),
    "scripts/handoff.sh": ("test_handoff",),
    "scripts/models_check.sh": ("test_handoff", "test_tiers"),
    "scripts/project_setup.sh": (*INIT, "test_handoff"),
    "scripts/quota.sh": ("test_handoff", "test_quota"),
    "scripts/vendor_login.sh": (*PROJECT, "test_vendor_login"),
    "scripts/worker_prompts/adversarial.md": REVIEWS,
    "scripts/worker_prompts/critique.md": REVIEWS,
    "scripts/worker_prompts/review.md": REVIEWS,
    "scripts/worker_quota.sh": ("test_handoff", "test_quota", "test_setup", "test_tiers"),
    "templates/hooks/portable-edit-guard.sh": (*INIT, "test_edit_guard"),
    "templates/project/SKILL.md": INIT,
    "templates/project/adversarial.md": INIT,
    "templates/project/block.md": INIT,
    "templates/project/config": INIT,
    "templates/project/critique.md": INIT,
    "templates/project/fleet-command.rules": INIT,
    "templates/project/review.md": INIT,
    "templates/project/tiers": INIT,
    "templates/permissions/agy-settings.json": ("test_setup",),
    "templates/permissions/claude-settings.json": ("test_setup",),
    "templates/permissions/codex.rules": ("test_setup",),
    ".claude/hooks/portable-edit-guard.sh": ("test_edit_guard", "test_setup"),
    ".claude/settings.json": ("test_setup",),
    ".codex/rules/fleet.rules": ("test_setup",),
    ".codex/rules/harness-fleet.rules": ("test_setup",),
}
# Only the documentation tests read these, and they always run.
DOCS = ("CLAUDE.md", "CODE_OF_CONDUCT.md", "CONTRIBUTING.md", "README.md", "SECURITY.md", "WORKFLOW.md", ".agents/skills/doc-update/SKILL.md",
        ".agents/skills/git-cleanup/SKILL.md", ".agents/skills/lean-tests/SKILL.md")
ALWAYS = ("test_doc_refs",)


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True).stdout.decode()


def changed_files(base):
    """Paths that differ from the merge base with base, or None when Git cannot tell."""
    try:
        # Resolved first, so that a base that looks like an option never reaches another command.
        commit = git("rev-parse", "--verify", "--quiet", "--end-of-options", base + "^{commit}").strip()
        start = git("merge-base", commit, "HEAD").strip()
        names = git("diff", "--name-only", "--no-renames", "-z", start, "--")
        names += git("ls-files", "--others", "--exclude-standard", "-z")
    except (subprocess.CalledProcessError, UnicodeDecodeError):
        return None
    return sorted(set(filter(None, names.split("\0"))))


def importers(module):
    """The module and every test module that imports it, directly or not."""
    found, new = set(), {module}
    while new:
        found |= new
        pattern = re.compile(rf"^\s*(?:import|from) (?:{'|'.join(new)})\b", re.M)
        new = {path.stem for path in (ROOT / "tests").glob("test_*.py") if pattern.search(path.read_text())} - found
    return found


def unlisted():
    """Modules that the table does not mention, such as new ones. They run whenever a listed file changes."""
    return {path.stem for path in (ROOT / "tests").glob("test_*.py")} - {m for names in AFFECTS.values() for m in names}


def affected(files):
    """The modules to run for the changed files and the reason, or None for all modules."""
    chosen = set(ALWAYS)
    for name in files:
        path = Path(name)
        if path.parent == Path("tests") and path.match("test_*.py") and (ROOT / path).is_file():
            chosen |= importers(path.stem)
        elif name in AFFECTS and (ROOT / path).is_file():
            chosen |= {*AFFECTS[name], *unlisted()}
        elif not (name in DOCS or path.parts[0] == "docs") or not (ROOT / path).is_file():
            return None, f"{name} can affect any test"
    return chosen, f"{len(files)} changed files"


def flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flatten(item)
        else:
            yield item


def run(index):
    """Run one test in a worker, which has the loaded tests from the fork."""
    result = unittest.TestResult()
    result.buffer = True
    started = time.monotonic()
    unittest.TestSuite([tests[index]]).run(result)
    problems = [f"{test.id()} {test if hasattr(test, 'params') else ''}\n{text}" for test, text in result.failures + result.errors]
    problems += [f"{test.id()}\nunexpected success" for test in result.unexpectedSuccesses]
    return index, time.monotonic() - started, problems, [reason for _, reason in result.skipped]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(usage="python3 -B tests/run.py [jobs] [--changed [base]]")
    parser.add_argument("jobs", nargs="?", type=int)
    parser.add_argument("--changed", nargs="?", const="main", metavar="base")
    options = parser.parse_args()
    if options.jobs is not None and options.jobs < 1:
        parser.error("jobs must be at least 1")
    cpus = len(os.sched_getaffinity(0))
    # Some tests mostly wait for a deadline, so use more processes than CPUs.
    jobs = options.jobs or cpus + (cpus + 1) // 2
    modules = None
    if options.changed is not None:
        files = changed_files(options.changed)
        if files == []:
            sys.exit(print(f"No changes since {options.changed}; nothing to run"))
        modules, reason = affected(files) if files else (None, f"no merge base with {options.changed}")
        print(f"Running {'all modules' if modules is None else ' '.join(sorted(modules))}: {reason}", flush=True)
    os.chdir(ROOT)
    tests = list(flatten(unittest.defaultTestLoader.discover("tests")))
    if modules is not None:
        # A module that cannot be imported has another test ID; keep it, so that it fails here too.
        others = {path.stem for path in (ROOT / "tests").glob("test_*.py")} - modules
        tests = [test for test in tests if test.id().split(".")[0] not in others]
    order = sorted(range(len(tests)), key=lambda i: not tests[i].id().split(".")[-1].startswith(SLOW))
    started, failed, skipped, times = time.monotonic(), 0, [], []
    with ProcessPoolExecutor(jobs, mp_context=multiprocessing.get_context("fork")) as pool:
        for done in as_completed([pool.submit(run, i) for i in order]):
            index, seconds, problems, reasons = done.result()
            name = tests[index].id()
            times.append((seconds, name))
            skipped += [f"skipped {name}: {reason}" for reason in reasons]
            failed += bool(problems)
            for problem in problems:
                print(f"FAILED {problem}", flush=True)
    print(*sorted(skipped), sep="\n")
    print("Slowest:", *(f"{seconds:6.1f} s {name}" for seconds, name in sorted(times, reverse=True)[:10]), sep="\n")
    print(f"Ran {len(times)} tests in {time.monotonic() - started:.1f} s with {jobs} jobs, {failed} failed, {len(skipped)} skipped")
    sys.exit(1 if failed or not times else 0)
