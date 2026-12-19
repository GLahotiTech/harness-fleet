"""Exercise tests/run.py --changed in a small repository with its own test modules."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import run  # noqa: E402

PASS = "import unittest\n{extra}\nclass T(unittest.TestCase):\n    def test_x(self): pass\n"


class Table(unittest.TestCase):
    def test_it_names_only_existing_files_and_modules(self):
        for name in (*run.AFFECTS, *run.DOCS):
            self.assertTrue((ROOT / name).is_file(), name)
        for module in {*run.ALWAYS, *(m for modules in run.AFFECTS.values() for m in modules)}:
            self.assertTrue((ROOT / "tests" / f"{module}.py").is_file(), module)


class Changed(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="run-")
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "repo"
        (self.repo / "tests").mkdir(parents=True)
        shutil.copy2(ROOT / "tests/run.py", self.repo / "tests/run.py")
        self.env = {
            "PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
        }
        # Every module of the real table, so that each entry can be chosen.
        self.modules = sorted(path.stem for path in (ROOT / "tests").glob("test_*.py"))
        for module in self.modules:
            extra = "import test_setup" if module == "test_quota" else "import test_quota" if module == "test_fleet" else ""
            self.write(f"tests/{module}.py", PASS.format(extra=extra))
        for name in (*run.AFFECTS, *run.DOCS, "scripts/worker_box.sh"):
            self.write(name, "old\n")
        self.git("init", "-qb", "main")
        self.commit()
        self.git("checkout", "-qb", "task/x")

    def write(self, name, text):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.repo, env=self.env, check=True, capture_output=True)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "x")

    def run_changed(self, *args):
        r = subprocess.run([sys.executable, "-B", "tests/run.py", "2", "--changed", *args], cwd=self.repo, env=self.env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def assert_ran(self, out, modules):
        self.assertIn(f"Running {' '.join(sorted({*run.ALWAYS, *modules}))}: ", out)
        self.assertIn(f"Ran {len({*run.ALWAYS, *modules})} tests", out)

    def assert_ran_everything(self, out):
        self.assertIn("Running all modules: ", out)
        self.assertIn(f"Ran {len(self.modules)} tests", out)

    def test_committed_uncommitted_and_new_files_count(self):
        self.assertIn("nothing to run", self.run_changed())
        self.write("tests/test_doctor.py", PASS.format(extra="# committed"))
        self.commit()
        self.assert_ran(self.run_changed(), {"test_doctor"})
        self.write("tests/test_versions.py", PASS.format(extra="# not committed"))
        self.assert_ran(self.run_changed(), {"test_doctor", "test_versions"})
        self.assert_ran(self.run_changed("HEAD"), {"test_versions"})

    def test_modules_that_import_a_changed_one_run_too(self):
        self.write("tests/test_setup.py", PASS.format(extra="# new"))
        self.assert_ran(self.run_changed(), {"test_setup", "test_quota", "test_fleet"})

    def test_the_table_and_documentation(self):
        unlisted = run.unlisted()
        self.assertIn("test_run", unlisted)
        cases = {name: {*modules, *unlisted} for name, modules in run.AFFECTS.items()}
        for name, modules in {**cases, run.DOCS[0]: (), "docs/new.md": ()}.items():
            with self.subTest(name):
                self.git("checkout", "-q", "--", ".")
                self.write(name, "new\n")
                self.assert_ran(self.run_changed(), modules)

    def test_a_module_that_the_table_does_not_know_runs_with_any_listed_file(self):
        self.write("tests/test_brand_new.py", PASS.format(extra=""))
        self.commit()
        self.write("install.sh", "new\n")
        self.assert_ran(self.run_changed("HEAD"), {*run.AFFECTS["install.sh"], *run.unlisted(), "test_brand_new"})

    def test_everything_runs_when_the_effect_is_unknown(self):
        for name in ("scripts/worker_box.sh", "scripts/worker_prompts/new.md", "new.txt", "tests/run.py"):
            with self.subTest(name):
                self.git("checkout", "-q", "--", ".")
                self.git("clean", "-qfd")
                self.write(name, (self.repo / name).read_text() + "\n" if name == "tests/run.py" else "new\n")
                self.assert_ran_everything(self.run_changed())

    def test_a_deleted_file_runs_everything(self):
        (self.repo / sorted(run.AFFECTS)[0]).unlink()
        self.assert_ran_everything(self.run_changed())

    def test_an_unknown_base_runs_everything_and_is_never_an_option(self):
        target = self.repo / "written"
        for base in ("no-such-branch", f"--output={target}"):
            with self.subTest(base):
                r = subprocess.run([sys.executable, "-B", "tests/run.py", "2", f"--changed={base}"], cwd=self.repo,
                                   env=self.env, capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assert_ran_everything(r.stdout)
                self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
