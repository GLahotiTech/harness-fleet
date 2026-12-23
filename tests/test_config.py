"""The project's .fleet/config and strict reviews, with fake CLIs and a fake bwrap.

Scenario 8: a diff on a critical path becomes strict, also nested or renamed out, removing the glob on
the branch does not avoid it, a lower tier is refused, and --base past the critical commit warns.
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_setup  # noqa: E402  (imported as a module so that its tests are not collected twice)

FAKE_BWRAP = r"""#!/bin/bash
: >"$FAKE_LOG/started"
printf '%s\n' "$@" >"$FAKE_LOG/args"
cat >"$FAKE_LOG/stdin"
case " $* " in
    *" exec "*) printf '%s\n' '{"type":"turn.started"}' \
        '{"type":"item.completed","item":{"type":"agent_message","text":"done"}}' '{"type":"turn.completed"}' ;;
    *" --mode "*) printf '%s\n' '{"status":"SUCCESS","response":"done"}' ;;
    *) printf '%s\n' '{"type":"result","subtype":"success","is_error":false,"result":"done"}' ;;
esac
"""
# Logs the time limit of every run, then runs the real timeout.
FAKE_TIMEOUT = """#!/bin/sh
printf '%s\\n' "$3" >>"$FAKE_LOG/timeouts"
exec /usr/bin/timeout "$@"
"""
CONFIG = "# Settings\ncritical=src/auth/*\ncritical=*.lock\n"
REFUSED = "needs strict reviews from two"


class Config(unittest.TestCase):
    setUp_repo = test_setup.PortableSetup.setUp
    run_command = test_setup.PortableSetup.run_command
    git = test_setup.PortableSetup.git
    script = test_setup.PortableSetup.script
    create_worktree = test_setup.PortableSetup.create_worktree
    fake_workers = test_setup.PortableSetup.fake_workers
    object_format = "sha1"

    def setUp(self):
        self.setUp_repo()
        scratch = tempfile.TemporaryDirectory(prefix="config-")
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)
        self.env["TMPDIR"] = str(self.scratch)
        self.fake_workers()
        (self.bin / "bwrap").write_text(FAKE_BWRAP)
        (self.bin / "bwrap").chmod(0o755)
        (self.bin / "timeout").write_text(FAKE_TIMEOUT)
        (self.bin / "timeout").chmod(0o755)
        self.counter = 0
        self.called = self.scratch / "called"
        for cli in ("claude", "codex", "agy"):
            (self.bin / cli).write_text(f"#!/bin/sh\ntouch '{self.called}'\nexit 99\n")
        self.write(self.repo, "src/auth/a.py", "old\n")
        self.commit_config(CONFIG)
        self.create_worktree()

    def write(self, root, name, text):
        path = Path(root, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def commit_config(self, text):
        self.write(self.repo, ".fleet/config", text)
        self.git("add", ".")
        self.git("commit", "-qm", "Config")

    def change(self, name, text="new\n", message="Change"):
        self.write(self.tree, name, text)
        self.git("add", "-A", cwd=self.tree)
        self.git("commit", "-qm", message, cwd=self.tree)

    def launch(self, cli="claude", mode="review", *args, **env):
        """Run a launcher on the branch. Returns the result and a dict: args, stdin and timeouts."""
        self.counter += 1
        log = self.scratch / f"log{self.counter}"
        log.mkdir()
        result = subprocess.run(
            [self.setup / "scripts" / f"{cli}.sh", mode, self.tree, *map(str, args)],
            cwd=self.repo, env=self.env | {"FAKE_LOG": str(log)} | env, text=True, capture_output=True,
        )
        return result, {path.name: path.read_text() for path in log.iterdir()}

    def fleet(self, *args, cwd=None):
        return subprocess.run(
            [self.setup / "bin/fleet", *args], cwd=cwd or self.repo, env=self.env,
            text=True, capture_output=True,
        )

    def argv(self, got, flag):
        argv = got["args"].splitlines()
        return argv[argv.index(flag) + 1]

    # Strict reviews
    def test_a_review_without_a_critical_path_is_not_strict(self):
        self.change("other.txt")
        result, got = self.launch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.argv(got, "--model"), self.argv(got, "--effort")), ("sonnet", "medium"))
        self.assertNotIn("strict", result.stderr)

    def test_strict_flag_uses_expert_at_high_effort_and_asks_for_a_second_family(self):
        self.change("other.txt")
        result, got = self.launch("claude", "review", "--strict")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.argv(got, "--model"), self.argv(got, "--effort")), ("opus", "high"))
        self.assertIn("strict review (--strict)", result.stderr)
        self.assertIn("yet: fleet review codex --strict, fleet review agy --model gemini-4-neon --strict", result.stderr)
        result, got = self.launch("codex", "review", "--strict")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("tier expert, effort high", result.stderr)
        self.assertIn("yet: fleet review claude --strict, fleet review agy --model gemini-4-neon --strict", result.stderr)

    def test_a_critical_path_in_a_nested_directory_makes_the_review_strict(self):
        self.change("src/auth/deep/er/b.py")
        result, got = self.launch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.argv(got, "--model"), self.argv(got, "--effort")), ("opus", "high"))
        self.assertIn("critical path: src/auth/deep/er/b.py", result.stderr)

    def test_a_path_with_spaces_newlines_and_glob_characters(self):
        self.change("src/auth/we ird [x]*\nname.py")
        result, got = self.launch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.argv(got, "--effort"), "high")
        self.assertIn("critical path: $'src/auth/we ird [x]*\\nname.py'", result.stderr)

    def test_a_rename_out_of_a_critical_path_counts(self):
        self.git("mv", "src/auth/a.py", "moved.py", cwd=self.tree)
        self.git("commit", "-qm", "Move", cwd=self.tree)
        result, got = self.launch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.argv(got, "--effort"), "high")
        self.assertIn("critical path: src/auth/a.py", result.stderr)

    def test_removing_the_glob_on_the_branch_does_not_avoid_it(self):
        self.write(self.tree, ".fleet/config", "# none\n")
        self.change("src/auth/b.py")
        result, got = self.launch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.argv(got, "--effort"), "high")

    def test_lower_tier_model_or_effort_is_refused_before_any_cli_or_quota_query(self):
        self.change("src/auth/b.py")
        cases = [
            (("--tier", "general"), {}, "--tier general is lower"),
            (("--effort", "medium"), {}, "--effort medium is lower"),
            ((), {"CLAUDE_MODEL": "sonnet"}, "CLAUDE_MODEL=sonnet is general"),
            ((), {"CLAUDE_EFFORT": "low"}, "CLAUDE_EFFORT=low is lower"),
            (("--model", "sonnet"), {"CLAUDE_MODEL": "opus"}, "--model sonnet is general"),
        ]
        for args, env, message in cases:
            with self.subTest(args=args, env=env):
                result, got = self.launch("claude", "review", *args, WORKER_QUOTA_MIN="3", **env)
                self.assertEqual(result.returncode, 2)
                self.assertIn(message, result.stderr)
                self.assertEqual(got, {})
                self.assertFalse(self.called.exists())

    def test_explicit_expert_and_high_effort_are_allowed(self):
        self.change("src/auth/b.py")
        result, got = self.launch("claude", "review", "--tier", "expert", "--effort", "high", CLAUDE_MODEL="opus")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_agy_strict_picks_the_high_effort_model_and_refuses_unknown_effort(self):
        self.change("src/auth/b.py")
        result, got = self.launch("agy", "review")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.argv(got, "--model"), "gemini-4-neon-high")
        for model, message in (("gemini-pro-orchestrator-neon", "Unknown or disallowed"), ("gemini-4-neon-medium", "gemini-4-neon-medium is lower")):
            with self.subTest(model=model):
                result, got = self.launch("agy", "review", AGY_MODEL=model)
                self.assertEqual(result.returncode, 2)
                self.assertIn(message, result.stderr)
                self.assertEqual(got, {})

    def test_base_past_the_critical_commit_warns_that_it_is_not_covered(self):
        self.change("src/auth/b.py", message="Critical")
        self.change("other.txt", message="Plain")
        result, got = self.launch("claude", "review", "--base", "HEAD~1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("does not cover 1 critical paths", result.stderr)
        self.assertEqual(self.argv(got, "--effort"), "medium")
        result, got = self.launch("claude", "review")
        self.assertNotIn("does not cover", result.stderr)

    def test_a_list_of_paths_that_git_cannot_read_stops_the_review(self):
        self.change("src/auth/b.py")
        fake = self.bin / "git"
        # It fails after it printed a part of the list, which must not pass as the whole list.
        fake.write_text('#!/bin/sh\ncase "$*" in *--name-only*--no-renames*) printf "other.txt\\0"; exit 1 ;; esac\n'
                        'exec /usr/bin/git "$@"\n')
        fake.chmod(0o755)
        result, got = self.launch()
        self.assertEqual(result.returncode, 2)
        self.assertIn("Could not check the diff for critical paths", result.stderr)
        self.assertEqual(got, {})

    def test_attack_takes_no_strict_flag(self):
        self.change("other.txt")
        result, got = self.launch("claude", "adversarial", "--strict")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(got, {})

    # The file
    def test_a_bad_line_is_refused_with_its_number(self):
        self.change("other.txt")
        cases = [
            ("critical=a\n\nfoo=1\n", ".fleet/config line 3: unknown key: foo"),
            ("critical=a\nbase = main\n", ".fleet/config line 2: expected key=value"),
            ("timeout=soon\n", ".fleet/config line 1: invalid timeout: soon"),
            ("timeout=9999h\n", ".fleet/config line 1: timeout exceeds 7200s cap"),
            ("# c\nbase=a\nbase=b\n", ".fleet/config line 3: base is set twice"),
            ("critical=\n", ".fleet/config line 1: invalid glob"),
            ("base=--bad\n", ".fleet/config line 1: invalid base"),
        ]
        for text, message in cases:
            with self.subTest(text=text):
                self.commit_config(text)
                result, got = self.launch()
                self.assertEqual(result.returncode, 2)
                self.assertIn(message, result.stderr)
                self.assertEqual(got, {})
                self.assertFalse(self.called.exists())

    def test_a_branch_cannot_hide_a_critical_submodule(self):
        def pin(cwd, commit):
            self.git("update-index", "--add", "--cacheinfo", f"160000,{commit},vendor/lib", cwd=cwd)

        modules = '[submodule "lib"]\n\tpath = vendor/lib\n\turl = ./lib\n'
        self.write(self.tree, ".gitmodules", modules + "\tignore = all\n")
        self.git("add", ".gitmodules", cwd=self.tree)
        pin(self.tree, "1" * 40)
        self.git("commit", "-qm", "Pin", cwd=self.tree)
        pin(self.tree, "2" * 40)
        self.git("commit", "-qm", "Move the pin", cwd=self.tree)
        self.commit_config("critical=vendor/*\n")
        # The submodule is the only change after this base, so it must also not count as an empty diff.
        result, got = self.launch("claude", "review", "--base", "task/sample~1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("critical path: vendor/lib", result.stderr)
        self.assertEqual(self.argv(got, "--effort"), "high")

    def test_settings_in_the_base_count_when_there_is_no_default_branch(self):
        self.git("branch", "-m", "main", "trunk")
        self.git("switch", "-qc", "other")
        for cwd in (self.repo, self.tree):
            self.git("rm", "-q", ".fleet/config", cwd=cwd)
            self.git("commit", "-qm", "Drop the config", cwd=cwd)
        result, got = self.launch("claude", "review", "--base", "trunk")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("no default branch", result.stderr)
        self.assertEqual(got, {})

    def test_config_is_not_run(self):
        marker = self.scratch / "ran"
        self.commit_config(f"critical=$(touch {marker})\ntimeout=$(touch {marker})\n")
        self.change("other.txt")
        result, got = self.launch()
        self.assertEqual(result.returncode, 2)
        self.assertFalse(marker.exists())

    def test_a_project_with_a_config_but_no_default_branch_is_refused(self):
        self.change("other.txt")
        self.git("branch", "-m", "main", "trunk")
        result, got = self.launch()
        self.assertEqual(result.returncode, 2)
        self.assertIn("no default branch", result.stderr)
        self.assertEqual(got, {})

    def test_timeout_from_the_config_and_the_environment_wins(self):
        self.commit_config("timeout=7m\n")
        self.change("other.txt")
        result, got = self.launch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(got["timeouts"].splitlines()[-1], "7m")
        result, got = self.launch(CLAUDE_TIMEOUT="9s")
        self.assertEqual(got["timeouts"].splitlines()[-1], "9s")
        result, got = self.launch(CLAUDE_TIMEOUT="soon")
        self.assertIn("Invalid CLAUDE_TIMEOUT", result.stderr)

    def test_base_from_the_config_and_the_option_wins(self):
        self.git("branch", "release")
        self.write(self.repo, "later.txt", "later\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Later")
        self.commit_config("base=release\n")
        self.git("checkout", "-q", "-b", "side", "release", cwd=self.tree)
        self.change("other.txt")
        release = self.git("rev-parse", "release")
        main = self.git("rev-parse", "main")
        result, got = self.launch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(release, got["stdin"])
        result, got = self.launch("claude", "review", "--base", "main")
        self.assertIn(main, got["stdin"])
        self.commit_config("base=nowhere\n")
        result, got = self.launch()
        self.assertIn("Unknown base in .fleet/config: nowhere", result.stderr)

    def test_tree_new_branches_from_the_config_base(self):
        self.git("branch", "release")
        self.write(self.repo, "later.txt", "later\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Later")
        self.commit_config("base=release\n")
        made = self.fleet("tree", "new", "fromconfig")
        self.assertEqual(made.returncode, 0, made.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=made.stdout.strip()), self.git("rev-parse", "release"))
        made = self.fleet("tree", "new", "explicit", "main")
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=made.stdout.strip()), self.git("rev-parse", "main"))

    # fleet config critical
    def checkout_config(self, text):
        self.write(self.repo, ".fleet/config", text)

    def test_config_critical_needs_an_existing_file(self):
        (self.repo / ".fleet/config").unlink()
        result = self.fleet("config", "critical", "add", "x/*")
        self.assertEqual(result.returncode, 2)
        self.assertIn("fleet init", result.stderr)
        self.assertFalse((self.repo / ".fleet/config").exists())

    def test_config_critical_add_rm_and_ls(self):
        self.checkout_config("# Settings\ntimeout=5m")
        result = self.fleet("config", "critical", "add", "src/*.py")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("counts once it is merged", result.stdout)
        self.assertEqual((self.repo / ".fleet/config").read_text(), "# Settings\ntimeout=5m\ncritical=src/*.py\n")
        self.assertNotIn("warning", result.stderr)
        again = self.fleet("config", "critical", "add", "src/*.py")
        self.assertIn("already listed", again.stdout)
        self.assertEqual(self.fleet("config", "critical", "ls").stdout, "src/*.py\n")
        result = self.fleet("config", "critical", "rm", "src/*.py")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.repo / ".fleet/config").read_text(), "# Settings\ntimeout=5m\n")
        self.assertEqual(self.fleet("config", "critical", "rm", "src/*.py").returncode, 2)
        self.assertEqual(sorted(p.name for p in (self.repo / ".fleet").iterdir()), ["config"])

    def test_config_critical_warns_for_a_glob_that_matches_no_tracked_file(self):
        result = self.fleet("config", "critical", "add", "nothing/*")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("no tracked file matches nothing/*", result.stderr)
        result = self.fleet("config", "critical", "add", "src/*")
        self.assertNotIn("warning", result.stderr)

    def test_config_critical_refuses_a_broken_file_and_a_glob_with_a_newline(self):
        self.checkout_config("critical=a\nwat\n")
        result = self.fleet("config", "critical", "add", "x")
        self.assertEqual(result.returncode, 2)
        self.assertIn(".fleet/config line 2", result.stderr)
        self.checkout_config(CONFIG)
        for glob in ("a\nb", ""):
            with self.subTest(glob=glob):
                self.assertEqual(self.fleet("config", "critical", "add", glob).returncode, 2)
        self.assertEqual((self.repo / ".fleet/config").read_text(), CONFIG)

    def test_config_critical_takes_the_right_arguments(self):
        for args in (("add",), ("rm",), ("ls", "x"), ("add", "a", "b"), ("what", "a")):
            with self.subTest(args=args):
                self.assertEqual(self.fleet("config", "critical", *args).returncode, 2)
        self.assertEqual(self.fleet("config").returncode, 2)

    def test_config_critical_edits_the_current_checkout_only(self):
        self.fleet("config", "critical", "add", "x/*", cwd=self.tree)
        self.assertIn("critical=x/*", (self.tree / ".fleet/config").read_text())
        self.assertNotIn("critical=x/*", (self.repo / ".fleet/config").read_text())


if __name__ == "__main__":
    unittest.main()
