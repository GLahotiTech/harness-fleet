"""Exercise `fleet update` (install.sh --latest) with a temporary HOME and a local Git repository for GitHub."""

import os
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_install import ROOT, InstallBase, git, snapshot  # noqa: E402
import test_setup  # noqa: E402


def listing(root):
    """Names, link targets and mtimes, to prove that nothing was written."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            p = Path(dirpath) / name
            st = p.lstat()
            out[str(p.relative_to(root))] = (os.readlink(p) if p.is_symlink() else None, st.st_mtime_ns)
    return out


def wait_for(path, seconds=60):
    deadline = time.monotonic() + seconds
    while not path.exists():
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out waiting for {path}")
        time.sleep(0.05)


class Update(InstallBase):
    def update(self, **extra):
        return subprocess.run(
            [str(self.link), "update"], cwd=self.tmp, env=self.env(**extra), capture_output=True, text=True, timeout=120
        )

    def tag(self, name, *args):
        git(self.origin, "tag", *args, name)

    # Scenario 11
    def test_update_moves_from_main_to_the_first_tag_and_on(self):
        self.assertEqual(self.pipe().returncode, 0)
        first = self.installed()
        self.assertTrue(first.startswith("git-"))
        self.commit("release one")
        self.tag("v0.1.0")
        r = self.update()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.installed(), "v0.1.0")
        self.assertEqual(self.fleet_version(), "v0.1.0")
        self.assertTrue((self.base / first).is_dir())
        self.commit("release two")
        self.tag("v0.2.0")
        r = self.update()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.installed(), "v0.2.0")
        self.assertTrue((self.base / "v0.1.0").is_dir())
        self.assertFalse((self.base / first).exists())
        self.assertNotIn(first, (self.base / ".installed").read_text())
        self.assertEqual(self.fleet_version(), "v0.2.0")

    def test_update_from_a_clone_installs_the_release(self):
        self.assertEqual(self.pipe().returncode, 0)
        self.commit("release one")
        self.tag("v0.1.0")
        self.commit("after the release")
        r = self.run_script(self.origin / "install.sh", args=["--latest"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.installed(), "v0.1.0")

    # Scenario 12
    def test_already_current_writes_nothing(self):
        for tags in ([], ["v0.1.0"]):
            with self.subTest(tags=tags):
                shutil.rmtree(self.home)
                self.home.mkdir()
                for t in tags:
                    self.tag(t)
                self.assertEqual(self.pipe().returncode, 0)
                before = listing(self.home)
                time.sleep(0.05)
                r = self.update()
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("already current", r.stdout)
                self.assertEqual(listing(self.home), before)

    def test_annotated_tag_is_compared_by_its_commit(self):
        self.tag("v0.1.0", "-a", "-m", "release")
        self.assertEqual(self.pipe().returncode, 0)
        before = listing(self.home)
        r = self.update()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("already current", r.stdout)
        self.assertEqual(listing(self.home), before)

    def test_without_an_install_it_names_the_install_command(self):
        r = self.run_script(ROOT / "install.sh", args=["--latest"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("install.sh | bash", r.stderr)
        self.assertEqual(snapshot(self.home), {})

    def test_failed_listing_keeps_the_old_version(self):
        self.assertEqual(self.pipe().returncode, 0)
        old = self.installed()
        before = snapshot(self.home)
        r = self.update(FLEET_REPO_URL=str(self.tmp / "missing"))
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(self.installed(), old)

    def test_failed_download_keeps_the_old_version(self):
        self.assertEqual(self.pipe().returncode, 0)
        old = self.installed()
        before = snapshot(self.home)
        self.commit("next")
        self.tag("v0.1.0")
        d, real = self.fake_dir("fake-git", "git")
        # The calls are rev-parse, ls-remote and then the clone.
        env = {
            "PATH": f"{d}:{os.environ['PATH']}",
            "FAKE_FAIL_AT": "3",
            "FAKE_REAL_DIR": real,
            "FAKE_COUNT": str(self.tmp / "count"),
        }
        r = self.update(**env)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(self.installed(), old)

    def test_broken_new_version_keeps_the_old_one(self):
        self.assertEqual(self.pipe().returncode, 0)
        old = self.installed()
        before = snapshot(self.home)
        (self.origin / "bin/fleet").write_text("#!/usr/bin/env bash\nexit 1\n")
        self.commit("broken")
        self.tag("v0.1.0")
        r = self.update()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(self.installed(), old)
        self.assertEqual(self.fleet_version(), old)

    # Scenario F4.4
    def test_unknown_options_are_refused(self):
        self.assertEqual(self.pipe().returncode, 0)
        r = subprocess.run([str(self.link), "update", "--all"], capture_output=True, text=True, env=self.env())
        self.assertEqual(r.returncode, 2)
        self.assertIn("fleet update", r.stderr)
        r = self.run_script(ROOT / "install.sh", args=["--latest", "--project"])
        self.assertEqual(r.returncode, 2)


class RunningJob(test_setup.PortableSetup):
    """A worker that is running while the engine is updated or removed still finishes and returns its patch."""

    def setUp(self):
        super().setUp()
        self.origin = self.home.parent / "origin"
        self.origin.mkdir()
        for name in ("bin", "scripts", "templates", "install.sh"):
            src = ROOT / name
            if src.is_dir():
                shutil.copytree(src, self.origin / name, ignore=shutil.ignore_patterns("__pycache__"))
            else:
                shutil.copy2(src, self.origin / name)
        ident = {
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
        }
        self.env |= ident | {"FLEET_REPO_URL": str(self.origin), "GIT_CONFIG_NOSYSTEM": "1"}
        git(self.origin, "init", "-q", "-b", "main")
        self.commit("first")
        self.prepare_worker()
        self.fleet = self.home / ".local/bin/fleet"
        self.install = self.home.parent / "install-copy.sh"
        shutil.copy2(ROOT / "install.sh", self.install)
        self.run_command("bash", self.install, cwd=self.home.parent)

    def commit(self, text):
        (self.origin / "note.txt").write_text(text)
        git(self.origin, "add", "-A")
        git(self.origin, "commit", "-q", "-m", text)

    def start_job(self):
        started, release = self.home.parent / "started", self.home.parent / "release"
        worker = f'touch "{started}"; for i in $(seq 600); do [ -e "{release}" ] && exit 0; sleep 0.1; done; exit 1'
        job = subprocess.Popen(
            [str(self.fleet), "task", "claude", str(self.brief)], cwd=self.tree, env=self.env | {"FAKE_WORKER": worker},
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.addCleanup(job.kill)
        wait_for(started)
        return job, release

    def finish(self, job, release):
        release.touch()
        out, err = job.communicate(timeout=60)
        self.assertEqual(job.returncode, 0, err)
        self.assertEqual((self.tree / "greeting.txt").read_text(), "hello\n")

    def test_job_survives_two_updates(self):
        job, release = self.start_job()
        for i, tag in enumerate(("v0.1.0", "v0.2.0")):
            self.commit(tag)
            git(self.origin, "tag", tag)
            self.run_command(self.fleet, "update", cwd=self.home.parent)
            self.assertEqual(os.readlink(self.home / ".local/share/fleet/current"), tag)
        self.finish(job, release)

    def test_job_survives_uninstall(self):
        job, release = self.start_job()
        self.run_command(self.fleet, "uninstall", cwd=self.home.parent)
        self.assertFalse((self.home / ".local/share/fleet").exists())
        self.finish(job, release)


# Reuse the fixture without rerunning its tests.
for _name in dir(test_setup.PortableSetup):
    if _name.startswith("test"):
        setattr(RunningJob, _name, None)


if __name__ == "__main__":
    unittest.main()
