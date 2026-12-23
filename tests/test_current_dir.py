"""Review, attack, critique and read-only tasks run in any checkout of the project and leave it unchanged.

Fake CLIs and a fake bwrap that records what the CLI would have got; one run uses the real bwrap.
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_setup  # noqa: E402  (imported as a module so that its tests are not collected twice)

# Records the arguments, stdin and the files of the copy that the box would get.
FAKE_BWRAP = r"""#!/bin/bash
: >"$FAKE_LOG/started"
printf '%s\n' "$@" >"$FAKE_LOG/args"
cat >"$FAKE_LOG/stdin"
for ((i = 1; i <= $#; i++)); do
    [[ "${!i}" != --chdir ]] || { j=$((i + 1)); target=${!j}; }
done
for ((i = 1; i <= $#; i++)); do
    if [[ "${!i}" == --ro-bind || "${!i}" == --bind ]]; then
        j=$((i + 1)); k=$((i + 2))
        if [[ "${!k}" == "$target" ]]; then
            ls -A "${!j}" >"$FAKE_LOG/files"
            cp -- "${!j}/new.txt" "$FAKE_LOG/new.txt" 2>/dev/null || true
            cp -- "${!j}/tracked.txt" "$FAKE_LOG/tracked.txt"
        fi
    fi
done
case " $* " in
    *" exec "*) printf '%s\n' '{"type":"turn.started"}' \
        '{"type":"item.completed","item":{"type":"agent_message","text":"done"}}' '{"type":"turn.completed"}' ;;
    *" --mode "*) printf '%s\n' '{"status":"SUCCESS","response":"done"}' ;;
    *) printf '%s\n' '{"type":"result","subtype":"success","is_error":false,"result":"done"}' ;;
esac
"""

CLIS = ("claude", "codex", "agy")


def snapshot(root):
    """Everything under root, .git included: path, type, mode, size, mtime and content.

    Fleet's saved step (.git/fleet-handoff) is the one allowed change: it is left out, and so are the
    size and mtime of the .git directory that holds it.
    """
    state = {}
    for base, dirs, files in os.walk(root):
        if "fleet-handoff" in dirs:
            dirs.remove("fleet-handoff")
        for name in dirs + files:
            path = Path(base, name)
            info = path.lstat()
            digest = ""
            if path.is_file() and not path.is_symlink():
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if path == Path(root, ".git"):
                state[".git"] = (info.st_mode,)
                continue
            state[str(path.relative_to(root))] = (info.st_mode, info.st_size, info.st_mtime_ns, digest)
    return state


class CurrentDir(unittest.TestCase):
    setUp_repo = test_setup.PortableSetup.setUp
    run_command = test_setup.PortableSetup.run_command
    git = test_setup.PortableSetup.git
    script = test_setup.PortableSetup.script
    create_worktree = test_setup.PortableSetup.create_worktree
    fake_workers = test_setup.PortableSetup.fake_workers
    object_format = "sha1"

    def setUp(self):
        self.setUp_repo()
        scratch = tempfile.TemporaryDirectory(prefix="current-dir-")
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)
        self.env["TMPDIR"] = str(self.scratch)
        self.fake_workers()
        wrapper = self.bin / "bwrap"
        wrapper.write_text(FAKE_BWRAP)
        wrapper.chmod(0o755)
        self.counter = 0
        (self.repo / ".git/info/exclude").write_text(".venv\n")
        self.plan = self.scratch / "plan.md"
        self.plan.write_text("PLAN-TEXT: change new.txt\n")

    def prepare(self, rules=None):
        """The primary checkout: origin/HEAD is the first commit, main has one more, and it has
        uncommitted edits, a new file and a .venv. rules: {"review": text, "critique": text} on the
        first commit."""
        if rules:
            (self.repo / ".fleet/prompts").mkdir(parents=True)
            for name, text in rules.items():
                (self.repo / f".fleet/prompts/{name}.md").write_text(text)
            self.git("add", ".")
            self.git("commit", "-qm", "Rules")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        (self.repo / "tracked.txt").write_text("committed\n")
        self.git("commit", "-qam", "Feature")
        (self.repo / "tracked.txt").write_text("uncommitted\n")
        (self.repo / "new.txt").write_text("new file\n")
        (self.repo / ".venv/bin").mkdir(parents=True)
        (self.repo / ".venv/bin/python").write_text("fake\n")

    def launch(self, cli, mode, *args, checkout=None, **env):
        """Run one launcher. Returns the result and a dict of what the CLI would have got (empty if
        it did not start)."""
        self.counter += 1
        log = self.scratch / f"log{self.counter}"
        log.mkdir()
        result = subprocess.run(
            [self.setup / "scripts" / f"{cli}.sh", mode, checkout or self.repo, *map(str, args)],
            cwd=self.setup, env=self.env | {"FAKE_LOG": str(log)} | env,
            text=True, capture_output=True, input="",
        )
        got = {}
        if (log / "started").exists():
            got = {path.name: path.read_text() for path in log.iterdir()}
            got["prompt"] = got["args"] + got["stdin"]
        return result, got

    def test_review_and_attack_from_the_primary_checkout(self):
        self.prepare()
        before = snapshot(self.repo)
        for cli in CLIS:
            for mode in ("review", "adversarial"):
                with self.subTest(cli=cli, mode=mode):
                    result, got = self.launch(cli, mode)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("warning: 2 uncommitted paths are not reviewed", result.stderr)
                    self.assertIn("git diff", got["prompt"] if cli != "codex" or mode != "review" else "git diff")
        self.assertEqual(snapshot(self.repo), before)

    def test_read_only_task_from_the_primary_checkout(self):
        self.prepare()
        before = snapshot(self.repo)
        for cli in CLIS:
            with self.subTest(cli=cli):
                result, got = self.launch(cli, "task", self.plan, "--read-only")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(got["new.txt"], "new file\n")
                self.assertEqual(got["tracked.txt"], "uncommitted\n")
        self.assertEqual(snapshot(self.repo), before)

    def test_a_writing_task_needs_a_worktree_under_trees(self):
        self.prepare()
        before = snapshot(self.repo)
        for cli in CLIS:
            with self.subTest(cli=cli):
                result, got = self.launch(cli, "task", self.plan)
                self.assertEqual(result.returncode, 2)
                self.assertIn("linked worktree directly under", result.stderr)
                self.assertEqual(got, {})
        self.assertEqual(snapshot(self.repo), before)

    def test_review_in_a_linked_worktree_outside_trees(self):
        self.prepare()
        elsewhere = self.scratch / "elsewhere"
        self.git("worktree", "add", "-q", "-b", "side", elsewhere, "main")
        result, got = self.launch("claude", "review", checkout=elsewhere)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(got["tracked.txt"], "committed\n")
        result, got = self.launch("claude", "task", self.plan, checkout=elsewhere)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(got, {})

    def test_an_empty_diff_is_refused_before_the_quota_query_and_any_cli(self):
        marker = self.scratch / "called"
        for cli in CLIS:
            (self.bin / cli).write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 99\n")
        # Without a default branch there is no review at all; with the first commit as the base, no diff.
        for mode in ("review", "adversarial"):
            for cli in CLIS:
                with self.subTest(cli=cli, mode=mode):
                    result, got = self.launch(cli, mode, "--base", "HEAD", WORKER_QUOTA_MIN="3")
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("Nothing to review", result.stderr)
                    self.assertEqual(got, {})
                    self.assertFalse(marker.exists())

    def test_critique_sees_uncommitted_files_and_uses_the_default_branch_rules(self):
        self.prepare(rules={"critique": "RULES-ON-MAIN\n"})
        (self.repo / ".fleet/prompts/critique.md").write_text("RULES-IN-CHECKOUT\n")
        before = snapshot(self.repo)
        for cli in CLIS:
            with self.subTest(cli=cli):
                result, got = self.launch(cli, "critique", self.plan)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), "done")
                self.assertIn("tier general", result.stderr)
                self.assertEqual(got["new.txt"], "new file\n")
                self.assertEqual(got["tracked.txt"], "uncommitted\n")
                self.assertIn("Critique the plan below", got["prompt"])
                self.assertIn("RULES-ON-MAIN", got["prompt"])
                self.assertNotIn("RULES-IN-CHECKOUT", got["prompt"])
                self.assertIn("PLAN-TEXT: change new.txt", got["prompt"])
        self.assertEqual(snapshot(self.repo), before)

    def test_critique_without_rules_or_a_default_branch(self):
        result, got = self.launch("claude", "critique", self.plan, "--tier", "expert")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("tier expert", result.stderr)
        self.assertNotIn("project rules", result.stderr)
        self.assertIn("PLAN-TEXT", got["prompt"])
        missing = self.launch("claude", "critique", self.scratch / "nope.md")[0]
        self.assertEqual(missing.returncode, 2)
        self.assertIn("Expected a brief or plan file", missing.stderr)
        # --read-only is a task option.
        self.assertEqual(self.launch("claude", "critique", self.plan, "--read-only")[0].returncode, 2)

    def test_codex_review_without_a_goal_uses_the_project_rules(self):
        self.prepare(rules={"review": "RULES-ON-MAIN\n"})
        result, got = self.launch("codex", "review")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("--base", got["args"])
        self.assertIn("RULES-ON-MAIN", got["stdin"])
        self.assertIn("git diff", got["stdin"])

    def test_every_worker_is_told_that_it_is_one(self):
        self.prepare(rules={"review": "<!-- only a comment -->\n"})
        for cli in ("claude", "codex", "agy"):
            for mode, args in (("review", ()), ("adversarial", ()), ("critique", (self.plan,)), ("task", (self.plan, "--read-only"))):
                with self.subTest(cli=cli, mode=mode):
                    result, got = self.launch(cli, mode, *args)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("You are a worker that Fleet started", got["stdin"] + got["args"])

    def test_a_checkout_that_contains_the_home_directory_is_refused(self):
        self.prepare()
        (self.repo / "inner-home").mkdir()
        for mode, args in (("review", ()), ("task", (self.plan, "--read-only")), ("critique", (self.plan,))):
            with self.subTest(mode=mode):
                result, got = self.launch("claude", mode, *args, HOME=str(self.repo))
                self.assertEqual(result.returncode, 2)
                self.assertIn("contains the home directory", result.stderr)
                self.assertEqual(got, {})

    def test_a_checkout_that_overlaps_a_mounted_path_is_refused(self):
        for mounted in (".claude", ".codex", ".gemini", ".local/bin", ".local/share/uv"):
            for inside in (True, False):
                with self.subTest(mounted=mounted, inside=inside):
                    path = self.home / mounted
                    if inside:
                        path /= "project"
                    path.mkdir(parents=True, exist_ok=True)
                    self.git("init", "-qb", "main", cwd=path)
                    result, got = self.launch("claude", "critique", self.plan, checkout=path)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn("overlaps a path the sandbox mounts", result.stderr)
                    self.assertEqual(got, {})

    def test_a_codex_release_inside_the_checkout_is_refused(self):
        release = self.repo / "release"
        release.mkdir()
        for name in ("codex", "codex-exec-server"):
            (release / "bin").mkdir(exist_ok=True)
            (release / "bin" / name).write_text("#!/bin/sh\nexit 99\n")
            (release / "bin" / name).chmod(0o755)
        result, got = self.launch("codex", "critique", self.plan, CODEX_BIN=str(release / "bin/codex"))
        self.assertEqual(result.returncode, 2)
        self.assertIn("Expected a Codex release", result.stderr)
        self.assertEqual(got, {})

    def test_runs_in_real_bubblewrap_from_the_primary_checkout(self):
        doctor = self.script("doctor.sh", check=False)
        if "bubblewrap namespaces: ready" not in doctor.stdout:
            if os.environ.get("FLEET_REQUIRE_BWRAP"):
                self.fail("FLEET_REQUIRE_BWRAP is set, but bubblewrap namespaces are not ready:\n" + doctor.stdout + doctor.stderr)
            self.skipTest("requires Linux user namespaces and bubblewrap")
        self.prepare()
        (self.bin / "bwrap").unlink()
        replies = {
            "agy": [{"status": "SUCCESS", "response": "done"}],
            "claude": [{"type": "result", "subtype": "success", "is_error": False, "result": "done"}],
            "codex": [
                {"type": "turn.started"},
                {"type": "item.completed", "item": {"type": "agent_message", "text": "done"}},
                {"type": "turn.completed"},
            ],
        }
        before = snapshot(self.repo)
        for cli, lines in replies.items():
            reply = "\n".join(json.dumps(line) for line in lines)
            (self.bin / cli).resolve().write_text(
                "#!/bin/sh\nset -eu\n"
                'if test -f new.txt; then test "$(cat tracked.txt)" = uncommitted; '
                'else test "$(cat tracked.txt)" = committed; fi\n'
                "test -f .venv/bin/python\n"
                "if touch probe .venv/probe 2>/dev/null; then echo writable >&2; exit 1; fi\n"
                f"printf '%s\\n' '{reply}'\n"
            )
            for args in (("critique", self.plan), ("review",), ("task", self.plan, "--read-only")):
                with self.subTest(cli=cli, mode=args[0]):
                    result = subprocess.run(
                        [self.setup / "scripts" / f"{cli}.sh", args[0], self.repo, *map(str, args[1:])],
                        cwd=self.setup, env=self.env, text=True, capture_output=True, input="",
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.strip(), "done")
                    self.assertEqual(snapshot(self.repo), before)


if __name__ == "__main__":
    unittest.main()
