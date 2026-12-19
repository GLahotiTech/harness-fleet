"""Exercise bin/fleet with fake launchers in a copy of the engine, and with the real launcher's refusal."""

import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Records its arguments (one per line), the working directory and FLEET_USAGE, then exits with $FAKE_STATUS.
FAKE_LAUNCHER = r"""#!/usr/bin/env bash
{ printf '%s\n' "$@"; } >"$FAKE_LOG/$(basename "$0").args"
pwd >"$FAKE_LOG/cwd"
printf '%s' "${FLEET_USAGE-unset}" >"$FAKE_LOG/usage"
if [[ -n "${FAKE_WAIT-}" ]]; then
    trap 'echo term >"$FAKE_LOG/term"; exit 143' TERM
    : >"$FAKE_LOG/ready"
    while :; do sleep 0.1; done
fi
exit "${FAKE_STATUS:-0}"
"""


def git(cwd, *args):
    subprocess.run(
        ["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        check=True,
        capture_output=True,
    )


class FleetEntry(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.engine = self.tmp / "engine dir"
        (self.engine / "bin").mkdir(parents=True)
        (self.engine / "scripts").mkdir()
        shutil.copy2(ROOT / "bin/fleet", self.engine / "bin/fleet")
        for name in ("project.sh", "registry.sh", "config.sh"):
            shutil.copy2(ROOT / "scripts" / name, self.engine / "scripts" / name)
        for name in ("claude", "codex", "agy", "doctor"):
            path = self.engine / f"scripts/{name}.sh"
            path.write_text(FAKE_LAUNCHER)
            path.chmod(0o755)
        self.log = self.tmp / "log"
        self.log.mkdir()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "a.txt").write_text("a\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "init")
        self.tree = self.repo / ".trees/work"
        git(self.repo, "worktree", "add", "-q", "-b", "task/work", str(self.tree))
        (self.repo / ".git/info/exclude").write_text("/.trees/\n")
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.tmp / "home"),
            "FAKE_LOG": str(self.log),
        }

    def fleet(self, *args, cwd=None, fleet=None, env=None):
        return subprocess.run(
            [str(fleet or self.engine / "bin/fleet"), *args],
            cwd=cwd or self.tree,
            env={**self.env, **(env or {})},
            capture_output=True,
            text=True,
        )

    def recorded(self, name):
        return (self.log / f"{name}.sh.args").read_text().split("\n")[:-1]

    # Scenario 1
    def test_each_mode_and_cli_reaches_the_launcher(self):
        sub = self.tree / "sub dir"
        sub.mkdir()
        for command, mode in (("task", "task"), ("review", "review"), ("attack", "adversarial")):
            for cli in ("claude", "codex", "agy"):
                with self.subTest(command=command, cli=cli):
                    result = self.fleet(command, cli, "--base", "", "x y", "--", "-z", cwd=sub, env={"FAKE_STATUS": "7"})
                    self.assertEqual(result.returncode, 7, result.stderr)
                    self.assertEqual(self.recorded(cli), [mode, str(self.tree), "--base", "", "x y", "--", "-z"])
                    self.assertEqual((self.log / "cwd").read_text().strip(), str(sub))

    def test_task_brief_first_or_flags_first_and_relative_brief(self):
        sub = self.tree / "sub"
        sub.mkdir()
        (sub / "brief.md").write_text("b\n")
        self.fleet("task", "codex", "brief.md", "--read-only", cwd=sub)
        self.assertEqual(self.recorded("codex"), ["task", str(self.tree), "brief.md", "--read-only"])
        self.fleet("task", "codex", "--sota", "brief.md", cwd=sub)
        self.assertEqual(self.recorded("codex"), ["task", str(self.tree), "--sota", "brief.md"])

    def test_launcher_gets_usage_text_in_the_environment(self):
        self.fleet("review", "claude")
        self.assertIn("fleet review", (self.log / "usage").read_text())

    def test_help_after_cli_goes_to_the_launcher_alone(self):
        self.fleet("task", "agy", "--help", cwd=self.repo)
        self.assertEqual(self.recorded("agy"), ["--help"])

    def test_term_reaches_the_launcher(self):
        process = subprocess.Popen(
            [str(self.engine / "bin/fleet"), "review", "claude"],
            cwd=self.tree,
            env={**self.env, "FAKE_WAIT": "1"},
        )
        for _ in range(100):
            if (self.log / "ready").exists():
                break
            time.sleep(0.05)
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=10), 143)
        self.assertTrue((self.log / "term").exists())

    # Scenario 2
    def test_symlink_and_path_with_spaces(self):
        link_dir = self.tmp / "link dir"
        link_dir.mkdir()
        link = link_dir / "fleet"
        link.symlink_to(self.engine / "bin/fleet")
        result = self.fleet("review", "codex", fleet=link)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.recorded("codex"), ["review", str(self.tree)])

    def test_primary_checkout_is_refused_by_the_real_launcher(self):
        fake_bin = self.tmp / "bin"
        fake_bin.mkdir()
        for name in ("bwrap", "timeout"):
            (fake_bin / name).write_text("#!/bin/sh\nexit 0\n")
            (fake_bin / name).chmod(0o755)
        env = {"PATH": f"{fake_bin}:{os.environ['PATH']}"}
        brief = self.tmp / "brief.md"
        brief.write_text("Do it.")
        result = self.fleet("task", "codex", brief, cwd=self.repo, fleet=ROOT / "bin/fleet", env=env)
        self.assertEqual(result.returncode, 2)
        self.assertIn("linked worktree", result.stderr)

    # Scenario 3
    def test_errors_exit_2_with_the_fleet_form(self):
        cases = [
            (),
            ("nope",),
            ("task",),
            ("review", "gpt"),
            ("doctor", "--fix", "x"),
            ("doctor", "--nope"),
            ("tree",),
            ("tree", "new"),
            ("tree", "old", "x"),
            ("tree", "new", "a", "b", "c"),
            ("version", "x"),
            ("help", "x"),
        ]
        for args in cases:
            with self.subTest(args=args):
                result = self.fleet(*args)
                self.assertEqual(result.returncode, 2)
                self.assertIn("fleet task", result.stderr)
                self.assertNotIn("scripts/", result.stderr)

    def test_real_launcher_wrong_option_shows_the_fleet_form(self):
        fake_bin = self.tmp / "bin"
        fake_bin.mkdir()
        for name in ("bwrap", "timeout"):
            (fake_bin / name).write_text("#!/bin/sh\nexit 0\n")
            (fake_bin / name).chmod(0o755)
        env = {"PATH": f"{fake_bin}:{os.environ['PATH']}"}
        result = self.fleet("review", "claude", "--bogus", fleet=ROOT / "bin/fleet", env=env)
        self.assertEqual(result.returncode, 2)
        self.assertIn("fleet review", result.stdout)
        self.assertNotIn("scripts/", result.stdout)
        result = self.fleet("task", "claude", "--help", fleet=ROOT / "bin/fleet", env=env)
        self.assertEqual(result.returncode, 0)
        self.assertIn("fleet task", result.stdout)

    def test_help_and_version(self):
        for flag in ("help", "--help", "-h"):
            result = self.fleet(flag)
            self.assertEqual(result.returncode, 0)
            self.assertIn("fleet tree new", result.stdout)
        (self.engine / "VERSION").write_text("v1.2.3\nabc\n")
        self.assertEqual(self.fleet("version").stdout, "v1.2.3\n")
        self.assertEqual(self.fleet("--version").stdout, "v1.2.3\n")

    def test_version_in_a_clone_uses_git_describe(self):
        git(self.repo, "tag", "v0.1.0")
        (self.repo / "bin").mkdir()
        shutil.copy2(ROOT / "bin/fleet", self.repo / "bin/fleet")
        (self.repo / "scripts").mkdir()
        for name in ("project.sh", "registry.sh", "config.sh"):
            shutil.copy2(ROOT / "scripts" / name, self.repo / "scripts" / name)
        result = self.fleet("version", cwd=self.repo, fleet=self.repo / "bin/fleet")
        self.assertEqual(result.stdout, "v0.1.0\n")
        (self.repo / "a.txt").write_text("changed\n")
        self.assertEqual(self.fleet("version", cwd=self.repo, fleet=self.repo / "bin/fleet").stdout, "v0.1.0-dirty\n")

    def test_doctor_runs_the_engines_doctor(self):
        self.assertEqual(self.fleet("doctor", env={"FAKE_STATUS": "3"}).returncode, 3)

    def test_tree_new_creates_a_worktree_from_inside_a_worktree(self):
        shutil.copy2(ROOT / "scripts/worktree.sh", self.engine / "scripts/worktree.sh")
        result = self.fleet("tree", "new", "other")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(self.repo / ".trees/other"))
        self.assertTrue((self.repo / ".trees/other/.git").is_file())


if __name__ == "__main__":
    unittest.main()
