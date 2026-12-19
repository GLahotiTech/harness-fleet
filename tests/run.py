#!/usr/bin/env python3
"""Run the tests of `unittest discover -s tests` in parallel, one test at a time per process. CI runs this.

Usage: python3 -B tests/run.py [jobs]
Prints each failure when it happens, then the skipped tests, the slowest tests and the total.
"""

import multiprocessing
import os
import sys
import time
import unittest
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Started first, so that no long test is left running alone at the end. A wrong entry only costs time.
SLOW = ("test_hung_and_endless", "test_killed", "test_signal", "test_update_killed", "test_init_then_uninstall",
        "test_edit_during_the_apply")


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
    if len(sys.argv) > 2 or (len(sys.argv) == 2 and not (sys.argv[1].isdecimal() and int(sys.argv[1]))):
        sys.exit("Usage: python3 -B tests/run.py [jobs]")
    cpus = len(os.sched_getaffinity(0))
    # Some tests mostly wait for a deadline, so use more processes than CPUs.
    jobs = int(sys.argv[1]) if len(sys.argv) == 2 else cpus + (cpus + 1) // 2
    os.chdir(ROOT)
    tests = list(flatten(unittest.defaultTestLoader.discover("tests")))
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
