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
    def fake_mv(self):
        bin_dir = self.root / "fakebin"
        bin_dir.mkdir()
        # Both commands share one counter, so a run can be killed at any `mv` or `rm`.
        for name in ("mv", "rm"):
            (bin_dir / name).write_text(tps.FAKE_COMMAND.replace("@NAME@", name))
            (bin_dir / name).chmod(0o755)
        self.env["PATH"] = f"{bin_dir}:{self.env['PATH']}"
        return bin_dir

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
        self.fake_mv()
        pristine = self.make_repo(f"{name}-pristine", files)
        before = tps.snapshot(pristine)
        whole = self.root / f"{name}-whole"
        shutil.copytree(pristine, whole, symlinks=True)
        self.init(whole)
        done = tps.snapshot(whole)
        for n in range(1, 80):
            with self.subTest(layout=name, kill_at=n):
                count = self.root / "count"
                count.write_text("0")
                run = self.root / f"{name}-run"
                shutil.rmtree(run, ignore_errors=True)
                shutil.copytree(pristine, run, symlinks=True)
                r = self.fleet("init", cwd=run, FAKE_MV_COUNT=str(count), FAKE_MV_KILL_AT=str(n))
                if r.returncode == 0:
                    self.assertEqual(tps.snapshot(run), done)
                    self.assertGreater(n, 15, "the fake commands did not kill init often enough")
                    break
                self.assertEqual(r.returncode, -9, r.stderr)
                removal = self.root / f"{name}-removal"
                shutil.rmtree(removal, ignore_errors=True)
                shutil.copytree(run, removal, symlinks=True)
                self.ok("init", cwd=run)
                self.assertEqual(tps.snapshot(run), done)
                self.uninstall(removal)
                self.assertEqual(tps.snapshot(removal), before)
        else:
            self.fail("init never finished")

    def test_killed_uninstall_can_be_repeated(self):
        self.fake_mv()
        cases = {
            "settings": {
                ".claude/settings.json": b'{\n  "permissions": {\n    "allow": [\n      "Read"\n    ]\n  }\n}\n',
                ".codex/hooks.json": b"{}",
                "AGENTS.md": b"A",
            },
        }
        for name, files in cases.items():
            pristine = self.make_repo(f"{name}-u-pristine", files)
            before = tps.snapshot(pristine)
            installed = self.root / f"{name}-u-installed"
            shutil.copytree(pristine, installed, symlinks=True)
            self.init(installed)
            for n in range(1, 150):
                with self.subTest(layout=name, kill_at=n):
                    count = self.root / "count"
                    count.write_text("0")
                    run = self.root / f"{name}-u-run"
                    shutil.rmtree(run, ignore_errors=True)
                    shutil.copytree(installed, run, symlinks=True)
                    r = self.fleet("uninstall", "--project", cwd=run, FAKE_MV_COUNT=str(count), FAKE_MV_KILL_AT=str(n))
                    if r.returncode == 0:
                        self.assertEqual(tps.snapshot(run), before)
                        self.assertGreater(n, 15, "the fake commands did not kill uninstall often enough")
                        break
                    self.assertEqual(r.returncode, -9, r.stderr)
                    again = self.root / f"{name}-u-again"
                    shutil.rmtree(again, ignore_errors=True)
                    shutil.copytree(run, again, symlinks=True)
                    self.uninstall(run)
                    self.assertEqual(tps.snapshot(run), before)
                    self.init(again)
                    self.uninstall(again)
                    self.assertEqual(tps.snapshot(again), before)
            else:
                self.fail("uninstall never finished")

    def test_second_run_at_the_same_time_is_refused(self):
        self.fake_mv()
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
