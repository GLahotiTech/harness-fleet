"""Kill `fleet init` and `fleet uninstall --project` at every write, and run two at the same time."""

import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_project_setup as tps  # noqa: E402  (imported as a module so that its tests are not collected twice)


class Interrupted(tps.Base):
    # Scenario 5, one test for each layout
    def test_killed_run_can_be_repeated_and_removed_empty(self):
        self.check_killed_init("empty", {})

    def test_killed_run_can_be_repeated_and_removed_no_final_newline(self):
        self.check_killed_init("no-final-newline", {"CLAUDE.md": b"Rules."})

    def test_killed_run_can_be_repeated_and_removed_separate(self):
        self.check_killed_init("separate", {"CLAUDE.md": b"C\r\n", "AGENTS.md": b"A\n"})

    def test_killed_run_can_be_repeated_and_removed_settings(self):
        self.check_killed_init("settings", {
            ".claude/settings.json": b'{\n  "permissions": {\n    "allow": [\n      "Read"\n    ]\n  }\n}\n',
            ".codex/hooks.json": b"{}",
        })

    def check_killed_init(self, name, files):
        self.fake_commands()
        pristine = self.make_repo("pristine", files)
        before = tps.snapshot(pristine)
        whole, states = self.kill_points(pristine, lambda cwd, **env: self.fleet("init", cwd=cwd, **env), 15)
        done = tps.snapshot(whole)
        for n, run in enumerate(states, 1):
            with self.subTest(layout=name, kill_at=n):
                removal = self.root / f"removal-{n}"
                shutil.copytree(run, removal, symlinks=True)
                self.init(run)
                self.assertEqual(tps.snapshot(run), done)
                self.uninstall(removal)
                self.assertEqual(tps.snapshot(removal), before)

    def test_killed_uninstall_can_be_repeated(self):
        self.fake_commands()
        installed = self.make_repo("installed", {
            ".claude/settings.json": b'{\n  "permissions": {\n    "allow": [\n      "Read"\n    ]\n  }\n}\n',
            ".codex/hooks.json": b"{}",
            "AGENTS.md": b"A",
        })
        before = tps.snapshot(installed)
        self.init(installed)
        whole, states = self.kill_points(
            installed, lambda cwd, **env: self.fleet("uninstall", "--project", cwd=cwd, **env), 15
        )
        self.assertEqual(tps.snapshot(whole), before)
        for n, run in enumerate(states, 1):
            with self.subTest(kill_at=n):
                again = self.root / f"again-{n}"
                shutil.copytree(run, again, symlinks=True)
                self.uninstall(run)
                self.assertEqual(tps.snapshot(run), before)
                self.init(again)
                self.uninstall(again)
                self.assertEqual(tps.snapshot(again), before)

    def test_second_run_at_the_same_time_is_refused(self):
        self.fake_commands()
        repo = self.make_repo("repo", {"CLAUDE.md": b"Rules.\n"})
        hold = self.root / "hold"
        env = {**self.env, "FAKE_MV_COUNT": str(self.root / "count"), "FAKE_MV_KILL_AT": "0", "FAKE_MV_HOLD": str(hold)}
        first = subprocess.Popen([str(tps.FLEET), "init"], cwd=repo, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        deadline = time.monotonic() + 30
        while not hold.exists():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        for args in (("init",), ("uninstall", "--project")):
            second = self.fleet(*args, cwd=repo)
            self.assertEqual(second.returncode, 2)
            self.assertIn("Another fleet", second.stderr)
        Path(f"{hold}.release").touch()
        out, err = first.communicate(timeout=60)
        self.assertEqual(first.returncode, 0, err)


if __name__ == "__main__":
    unittest.main()
