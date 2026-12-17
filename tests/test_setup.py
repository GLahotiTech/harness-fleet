"""Exercise the copied toolkit against a separate Git repository with fake worker CLIs."""

import base64
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SETUP = Path(__file__).resolve().parents[1]


class PortableSetup(unittest.TestCase):
    object_format = "sha1"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="portable-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.setup = root / "tool kit"
        shutil.copytree(SETUP, self.setup, ignore=shutil.ignore_patterns("__pycache__"))
        self.repo = root / "other project"
        self.repo.mkdir()
        self.tree = self.repo / ".trees" / "sample"
        self.home = root / "fixture home"
        self.bin = self.home / ".local/bin"
        self.bin.mkdir(parents=True)
        self.env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.home),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
            "GIT_AUTHOR_NAME": "Fixture",
            "GIT_AUTHOR_EMAIL": "fixture@example.com",
            "GIT_COMMITTER_NAME": "Fixture",
            "GIT_COMMITTER_EMAIL": "fixture@example.com",
            "WORKER_QUOTA_MIN": "0",
        }
        self.git("init", "-qb", "trunk", f"--object-format={self.object_format}")
        (self.repo / "tracked.txt").write_text("base\n")
        (self.repo / ".gitignore").write_text("ignored.txt\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Initial fixture")
        self.brief = root / "brief.md"
        self.brief.write_text("Add the requested greeting.")

    def run_command(self, *args, cwd=None, data=None, check=True):
        result = subprocess.run(
            args, cwd=cwd or self.repo, env=self.env, input=data, text=True, capture_output=True
        )
        if check:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def git(self, *args, cwd=None):
        return self.run_command("git", *args, cwd=cwd).stdout.strip()

    def script(self, script, *args, **kwargs):
        return self.run_command(self.setup / "scripts" / script, *args, **kwargs)

    def create_worktree(self):
        result = self.script("worktree.sh", self.repo, "sample")
        self.assertEqual(result.stdout.strip(), str(self.tree))
        self.assertEqual(self.git("branch", "--show-current", cwd=self.tree), "task/sample")
        self.assertEqual(self.git("status", "--porcelain"), "")

    def fake_workers(self):
        logins = {
            ".claude/.credentials.json": "{}",
            ".gemini/antigravity-cli/antigravity-oauth-token": "fixture",
        }
        payload = base64.urlsafe_b64encode(json.dumps({"exp": time.time() + 10800}).encode())
        token = "e30." + payload.decode().rstrip("=") + ".signature"
        logins[".codex/auth.json"] = json.dumps(
            {"tokens": {"access_token": token, "refresh_token": "fixture"}}
        )
        for relative, body in logins.items():
            login = self.home / relative
            login.parent.mkdir(parents=True, exist_ok=True)
            login.write_text(body)
        exe = self.home / "codex release/bin"
        exe.mkdir(parents=True)
        for name in (
            self.bin / "claude",
            self.bin / "agy",
            exe / "codex",
            exe / "codex-exec-server",
        ):
            name.write_text("#!/bin/sh\nexit 99\n")
            name.chmod(0o755)
        (self.bin / "codex").symlink_to(exe / "codex")
        wrapper = self.bin / "bwrap"
        wrapper.write_text(
            f"""#!{sys.executable}
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
index = args.index("--chdir")
target = args[index + 1]
for index, flag in enumerate(args[:-2]):
    if flag in ("--bind", "--ro-bind") and args[index + 2] == target:
        work = Path(args[index + 1])
        readonly = flag == "--ro-bind"
        break
assert "--clearenv" in args
assert not (work / ".env").exists()
assert not (work / "ignored.txt").exists()
if readonly:
    assert (work / "tracked.txt").read_text() == "committed\\n"
else:
    assert (work / "tracked.txt").read_text() == "uncommitted\\n"
    assert (work / "new.txt").read_text() == "new file\\n"
    (work / os.environ.get("FAKE_EDIT", "greeting.txt")).write_text("hello\\n")
    if host := os.environ.get("FAKE_HOST_CHANGE"):
        Path(host).write_text("changed during run\\n")
if readonly and (expected_base := os.environ.get("FAKE_BASE")):
    assert any(expected_base in arg for arg in args) or expected_base in sys.stdin.read()
if "exec" in args:
    replies = [{{"type": "turn.started"}}, {{"type": "item.completed", "item": {{
        "type": "agent_message", "text": "done"}}}}, {{"type": "turn.completed"}}]
elif "--model" in args and "--mode" in args:
    replies = [{{"status": "SUCCESS", "response": "done"}}]
else:
    replies = [{{"type": "result", "subtype": "success", "is_error": False, "result": "done"}}]
for reply in replies:
    print(json.dumps(reply))
"""
        )
        wrapper.chmod(0o755)

    def prepare_worker(self):
        self.create_worktree()
        self.fake_workers()
        (self.tree / "tracked.txt").write_text("committed\n")
        self.git("commit", "-qam", "Feature", cwd=self.tree)
        (self.tree / "tracked.txt").write_text("uncommitted\n")
        (self.tree / "new.txt").write_text("new file\n")
        (self.tree / ".env").write_text("fixture-only\n")
        (self.tree / "ignored.txt").write_text("fixture-only\n")

    def test_workers_use_target_repository(self):
        self.prepare_worker()
        for tool in ("agy", "claude", "codex"):
            with self.subTest(tool=tool):
                reviewed = self.script(f"{tool}.sh", "review", self.tree, cwd=self.setup)
                self.assertEqual(reviewed.stdout.strip(), "done")
                self.script(f"{tool}.sh", "task", self.tree, self.brief, cwd=self.setup)
                greeting = self.tree / "greeting.txt"
                self.assertEqual(greeting.read_text(), "hello\n")
                greeting.unlink()
        self.assertEqual((self.repo / "tracked.txt").read_text(), "base\n")

    def test_workers_in_real_bubblewrap(self):
        doctor = self.script("doctor.sh", check=False)
        if "bubblewrap namespaces: ready" not in doctor.stdout:
            self.skipTest("requires Linux user namespaces and bubblewrap")
        self.create_worktree()
        self.fake_workers()
        (self.bin / "bwrap").unlink()
        responses = {
            "agy": [{"status": "SUCCESS", "response": "done"}],
            "claude": [
                {"type": "result", "subtype": "success", "is_error": False, "result": "done"}
            ],
            "codex": [
                {"type": "turn.started"},
                {"type": "item.completed", "item": {"type": "agent_message", "text": "done"}},
                {"type": "turn.completed"},
            ],
        }
        (self.home / "host-only.txt").write_text("outside the box")
        (self.tree / ".env").write_text("outside the box")
        for tool, lines in responses.items():
            with self.subTest(tool=tool):
                binary = (self.bin / tool).resolve()
                reply = "\n".join(json.dumps(line) for line in lines)
                binary.write_text(
                    "#!/bin/sh\nset -eu\n"
                    'test ! -e "$HOME/host-only.txt"\ntest ! -e .env\n'
                    'test "$(cat tracked.txt)" = base\n'
                    "printf 'hello\\n' > greeting.txt\n"
                    f"printf '%s\\n' '{reply}'\n",
                )
                self.script(f"{tool}.sh", "task", self.tree, self.brief)
                greeting = self.tree / "greeting.txt"
                self.assertEqual(greeting.read_text(), "hello\n")
                greeting.unlink()

    def test_remote_default_and_explicit_review_base(self):
        self.prepare_worker()
        remote = self.git("rev-parse", "HEAD", cwd=self.tree)
        self.git("update-ref", "refs/remotes/origin/trunk", remote)
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
        self.env["FAKE_BASE"] = remote
        self.script("agy.sh", "review", self.tree)
        self.env["FAKE_BASE"] = self.git("rev-parse", "HEAD")
        self.script("agy.sh", "review", self.tree, "--base", "trunk")

    def test_concurrent_change_keeps_patch_without_applying(self):
        self.prepare_worker()
        changed = self.tree / "tracked.txt"
        self.env["FAKE_HOST_CHANGE"] = str(changed)
        self.env["TMPDIR"] = str(self.setup)
        result = self.script("agy.sh", "task", self.tree, self.brief, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("worktree changed", result.stderr)
        self.assertEqual(changed.read_text(), "changed during run\n")
        self.assertFalse((self.tree / "greeting.txt").exists())
        self.assertEqual(len(list(self.setup.glob("*.patch"))), 1)

    def test_worktree_factory_rejects_unsafe_or_duplicate_names(self):
        invalid = self.script("worktree.sh", self.repo, "nested/task", check=False)
        self.assertEqual(invalid.returncode, 2)
        self.assertFalse((self.repo / ".trees").exists())
        self.create_worktree()
        self.assertEqual(self.script("worktree.sh", self.repo, "sample", check=False).returncode, 2)

    def test_review_requires_a_linked_worktree(self):
        result = self.script("agy.sh", "review", self.repo, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("linked worktree", result.stderr)

    def test_secret_like_worker_output_is_refused(self):
        self.prepare_worker()
        self.env["FAKE_EDIT"] = "credentials.txt"
        self.env["TMPDIR"] = str(self.setup)
        result = self.script("agy.sh", "task", self.tree, self.brief, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("patch not applied", result.stderr)
        self.assertFalse((self.tree / "credentials.txt").exists())
        self.assertEqual(len(list(self.setup.glob("*.patch"))), 1)

    def test_low_quota_stops_before_starting_worker(self):
        self.prepare_worker()
        self.env["WORKER_QUOTA_MIN"] = "3"
        agy = self.bin / "agy"
        quota = {
            "command": {
                "data": {
                    "groups": [
                        {
                            "name": "Gemini Models",
                            "buckets": [
                                {
                                    "window": "weekly",
                                    "remaining_fraction": 0.01,
                                    "reset_time": "later",
                                }
                            ],
                        }
                    ]
                }
            }
        }
        agy.write_text(f"#!/bin/sh\nprintf '%s\\n' '{json.dumps(quota)}'\n")
        result = self.script("agy.sh", "task", self.tree, self.brief, check=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("resets later", result.stderr)
        self.assertFalse((self.tree / "greeting.txt").exists())

    def test_codex_requires_an_executable_server(self):
        self.prepare_worker()
        release_bin = (self.bin / "codex").resolve().parent
        (release_bin / "codex-exec-server").chmod(0o644)
        result = self.script("codex.sh", "review", self.tree, check=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("Expected a Codex release", result.stderr)

    def test_hook_conflicts_fail_before_installing_any_file(self):
        self.create_worktree()
        rejected = self.script("install-hooks.py", self.tree, check=False)
        self.assertEqual(rejected.returncode, 2)
        self.assertFalse((self.tree / ".claude").exists())
        config = self.repo / ".codex/hooks.json"
        config.parent.mkdir()
        config.write_text('{"hooks":null}')
        rejected = self.script("install-hooks.py", self.repo, check=False)
        self.assertEqual(rejected.returncode, 2)
        self.assertEqual(config.read_text(), '{"hooks":null}')
        self.assertFalse((self.repo / ".claude").exists())

    def test_hook_locates_primary_checkout_from_the_worktree_copy(self):
        self.script("install-hooks.py", self.repo)
        self.git("add", ".")
        self.git("commit", "-qm", "Enable edit guards")
        self.create_worktree()
        alias = self.repo.parent / "checkout alias"
        alias.symlink_to(self.repo, target_is_directory=True)
        gitfile = self.tree / ".git"
        gitfile.write_text(gitfile.read_text().replace(str(self.repo), str(alias)))
        guard = self.tree / ".claude/hooks/portable-edit-guard.sh"
        payload = {
            "cwd": str(alias / ".trees/sample"),
            "tool_name": "Write",
            "tool_input": {"file_path": "tracked.txt"},
        }
        self.run_command(guard, data=json.dumps(payload))
        payload["tool_input"]["file_path"] = str(alias / "tracked.txt")
        result = self.run_command(guard, data=json.dumps(payload), check=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("primary checkout", result.stderr)

    def test_hook_installer_and_edit_guard(self):
        self.create_worktree()
        claude = self.repo / ".claude/settings.json"
        claude.parent.mkdir()
        claude.write_text('{"permissions":{"allow":["Read"]}}')
        self.script("install-hooks.py", self.repo)
        original = claude.read_bytes()
        self.script("install-hooks.py", self.repo)
        self.assertEqual(claude.read_bytes(), original)
        self.assertEqual(json.loads(original)["permissions"], {"allow": ["Read"]})
        self.assertTrue((self.repo / ".codex/hooks.json").is_file())
        self.assertTrue((self.repo / ".agents/hooks.json").is_file())
        guard = self.repo / ".claude/hooks/portable-edit-guard.sh"
        (self.tree / "link").symlink_to(self.repo / "tracked.txt")

        def edit(cwd, path):
            payload = {"cwd": str(cwd), "tool_name": "Edit", "tool_input": {"file_path": path}}
            return self.run_command(guard, data=json.dumps(payload), check=False)

        self.assertEqual(edit(self.repo, "tracked.txt").returncode, 2)
        self.assertEqual(edit(self.tree, "tracked.txt").returncode, 0)
        self.assertEqual(edit(self.tree, "link").returncode, 2)
        self.assertEqual(edit(self.tree, ".env").returncode, 2)
        patch = {
            "cwd": str(self.tree),
            "tool_name": "apply_patch",
            "tool_input": {
                "command": "*** Begin Patch\n*** Update File: tracked.txt\n"
                "*** Move to: ../bad\n@@\n-old\n+new\n*** End Patch"
            },
        }
        self.assertEqual(self.run_command(guard, data=json.dumps(patch), check=False).returncode, 2)
        agy = {"cwd": str(self.repo), "toolCall": {"name": "write_file", "args": {"Path": "test"}}}
        result = self.run_command(guard, "--agy", data=json.dumps(agy))
        self.assertEqual(json.loads(result.stdout)["decision"], "deny")


class PortableSetupSha256(PortableSetup):
    """The same scenarios in a repository that uses SHA-256 object IDs."""

    object_format = "sha256"


class OwnInstall(unittest.TestCase):
    def test_installed_guard_matches_the_release_template(self):
        # This repo's own guard is what scripts/install-hooks.py writes from the template.
        template = SETUP / "templates/hooks/portable-edit-guard.sh"
        installed = SETUP / ".claude/hooks/portable-edit-guard.sh"
        self.assertEqual(installed.read_bytes(), template.read_bytes())


class OwnGithubTemplates(unittest.TestCase):
    def test_github_templates_match_the_release_templates(self):
        # This repo's .github templates are copies of the ones in templates/github/.
        source = SETUP / "templates/github"
        for template in source.rglob("*.md"):
            installed = SETUP / ".github" / template.relative_to(source)
            self.assertEqual(installed.read_bytes(), template.read_bytes(), installed)


if __name__ == "__main__":
    unittest.main()
