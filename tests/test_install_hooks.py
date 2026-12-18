"""Test scripts/install-hooks.sh on scratch Git repositories."""

import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts/install-hooks.sh"
TEMPLATE = ROOT / "templates/hooks/portable-edit-guard.sh"
GUARD = ".claude/hooks/portable-edit-guard.sh"
SETTINGS = (".claude/settings.json", ".codex/hooks.json", ".agents/hooks.json")
OTHER = (
    '{"z": 1, "permissions": {"allow": ["Read"]}, "big": 12345678901234567890, "exact": 1.10,'
    ' "text": "caf\\u00e9 \\u2603 \u00e9", "hooks": {"PostToolUse": [{"a": 1}]}}'
)


class InstallHooksCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="install-hooks-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "project one"
        self.repo.mkdir()
        self.env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(self.root),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
        }
        self.git("init", "-qb", "trunk")

    def git(self, *args, cwd=None):
        return subprocess.run(
            ["git", *args], cwd=cwd or self.repo, env=self.env, check=True, capture_output=True, text=True
        ).stdout

    def run_installer(self, *args, check=True):
        result = subprocess.run(
            [str(INSTALLER), *map(str, args)], env=self.env, capture_output=True, text=True
        )
        if check:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def install(self, check=True):
        return self.run_installer(self.repo, check=check)

    def remove(self, check=True):
        return self.run_installer("--remove", self.repo, check=check)

    def snapshot(self):
        """Every path except .git, with its type, mode and content."""
        state = {}
        for path in sorted(self.repo.rglob("*")):
            relative = path.relative_to(self.repo)
            if relative.parts[0] == ".git":
                continue
            info = path.lstat()
            if path.is_symlink():
                state[str(relative)] = ("link", os.readlink(path))
            elif path.is_dir():
                state[str(relative)] = ("dir", stat.S_IMODE(info.st_mode))
            else:
                state[str(relative)] = ("file", stat.S_IMODE(info.st_mode), path.read_bytes())
        return state

    def write(self, relative, text, mode=None):
        path = self.repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        if mode is not None:
            path.chmod(mode)
        return path

    def entries(self, relative):
        data = json.loads((self.repo / relative).read_text(encoding="utf-8"))
        key = "portable-edit-guard" if relative.startswith(".agents") else "hooks"
        return data[key]["PreToolUse"]

    def assert_refused(self, *needle):
        before = self.snapshot()
        result = self.install(check=False)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertTrue(result.stderr.startswith("install-hooks.sh: "), result.stderr)
        for text in needle:
            self.assertIn(text, result.stderr)
        self.assertEqual(self.snapshot(), before)


class Install(InstallHooksCase):
    def test_install_into_a_project_without_settings(self):
        self.install()
        self.assertEqual((self.repo / GUARD).read_bytes(), TEMPLATE.read_bytes())
        self.assertEqual(stat.S_IMODE((self.repo / GUARD).stat().st_mode), 0o755)
        for relative in SETTINGS:
            self.assertEqual(stat.S_IMODE((self.repo / relative).stat().st_mode), 0o644)
            self.assertEqual(len(self.entries(relative)), 1)
        text = (self.repo / ".claude/settings.json").read_text(encoding="utf-8")
        self.assertTrue(text.endswith("}\n"))
        self.assertIn('\n  "hooks": {\n    "PreToolUse": [', text)
        entry = self.entries(".claude/settings.json")[0]
        self.assertEqual(entry["matcher"], "^(Edit|Write|NotebookEdit)$")
        self.assertEqual(entry["hooks"][0]["type"], "command")
        self.assertIn('"$CLAUDE_PROJECT_DIR/.claude/hooks/portable-edit-guard.sh"', entry["hooks"][0]["command"])
        agy = self.entries(".agents/hooks.json")[0]
        self.assertEqual(agy["matcher"], "^(write_file|edit_file)$")
        self.assertIn("--agy", agy["hooks"][0]["command"])

    def test_install_keeps_other_settings_exactly(self):
        claude = self.write(".claude/settings.json", OTHER, 0o600)
        codex = self.write(".codex/hooks.json", '{"hooks": {"PreToolUse": [{"matcher": "x", "hooks": []}]}}', 0o640)
        self.install()
        text = claude.read_text(encoding="utf-8")
        self.assertIn("12345678901234567890", text)
        self.assertIn("1.10", text)
        self.assertIn("caf\u00e9 \u2603 \u00e9", text)
        data = json.loads(text)
        self.assertEqual(list(data), ["z", "permissions", "big", "exact", "text", "hooks"])
        self.assertEqual(data["hooks"]["PostToolUse"], [{"a": 1}])
        self.assertEqual(list(data["hooks"]), ["PostToolUse", "PreToolUse"])
        self.assertEqual(stat.S_IMODE(claude.stat().st_mode), 0o600)
        entries = json.loads(codex.read_text())["hooks"]["PreToolUse"]
        self.assertEqual(entries[0], {"matcher": "x", "hooks": []})
        self.assertEqual(entries[1]["matcher"], "^apply_patch$")
        self.assertEqual(stat.S_IMODE(codex.stat().st_mode), 0o640)

    def test_installing_again_writes_nothing(self):
        self.write(".claude/settings.json", OTHER)
        self.install()
        before = self.snapshot()
        inodes = {p: (self.repo / p).stat().st_ino for p in (GUARD, *SETTINGS)}
        self.install()
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(inodes, {p: (self.repo / p).stat().st_ino for p in inodes})

    def test_guard_without_execute_bit_is_repaired(self):
        self.install()
        guard = self.repo / GUARD
        guard.chmod(0o644)
        settings = (self.repo / ".claude/settings.json").read_bytes()
        self.install()
        self.assertEqual(stat.S_IMODE(guard.stat().st_mode), 0o755)
        self.assertEqual((self.repo / ".claude/settings.json").read_bytes(), settings)

    def test_relative_path_to_the_checkout_works(self):
        result = subprocess.run(
            [str(INSTALLER), "project one"], cwd=self.root, env=self.env, capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.repo / GUARD).is_file())

    def test_help_lists_the_limits(self):
        result = self.run_installer("--help")
        self.assertIn("Known limits", result.stdout)
        self.assertIn("--remove", result.stdout)


class Refusals(InstallHooksCase):
    def test_not_the_primary_checkout(self):
        self.git("-c", "user.name=a", "-c", "user.email=a@example.com", "commit", "-q", "--allow-empty", "-m", "x")
        self.git("worktree", "add", "-q", ".trees/sample", "-b", "task/sample")
        sub = self.repo / "sub"
        sub.mkdir()
        before = self.snapshot()
        for target in (self.repo / ".trees/sample", sub, self.root, self.root / "missing"):
            result = self.run_installer(target, check=False)
            self.assertEqual(result.returncode, 2, target)
            self.assertTrue(result.stderr.startswith("install-hooks.sh: "), result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_git_variables_do_not_redirect_the_check(self):
        other = self.root / "other"
        other.mkdir()
        subprocess.run(["git", "init", "-q", str(other)], env=self.env, check=True)
        self.env["GIT_DIR"] = str(other / ".git")
        self.install()
        self.assertTrue((self.repo / GUARD).is_file())
        self.assertFalse((other / ".claude").exists())

    def test_git_file_instead_of_directory(self):
        (self.repo / ".git").rename(self.root / "real-git")
        (self.repo / ".git").write_text(f"gitdir: {self.root / 'real-git'}\n")
        result = self.install(check=False)
        self.assertEqual(result.returncode, 2)
        self.assertFalse((self.repo / ".claude").exists())

    def test_symlinks_on_the_path(self):
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (self.repo / ".codex").symlink_to(elsewhere, target_is_directory=True)
        self.assert_refused("refusing symlink")
        (self.repo / ".codex").unlink()
        real = self.write("real.json", "{}")
        (self.repo / ".agents").mkdir()
        (self.repo / ".agents/hooks.json").symlink_to(real)
        self.assert_refused("refusing symlink")
        (self.repo / ".agents/hooks.json").unlink()
        (self.repo / ".claude").mkdir()
        (self.repo / GUARD).parent.mkdir()
        (self.repo / GUARD).symlink_to(TEMPLATE)
        self.assert_refused("refusing symlink")

    def test_unexpected_file_types(self):
        (self.repo / ".codex/hooks.json").mkdir(parents=True)
        self.assert_refused("unexpected file type")
        (self.repo / ".codex/hooks.json").rmdir()
        (self.repo / ".codex").rmdir()
        self.write(".claude", "not a directory")
        self.assert_refused("unexpected file type")

    def test_guard_that_differs(self):
        self.write(GUARD, "#!/bin/sh\nexit 0\n", 0o755)
        self.assert_refused("existing guard differs")

    def test_invalid_json_and_several_documents(self):
        for text in ("", "   \n", "{", "{} x", "[1]", '"s"', "null", "{}{}", "{}\n{}", "{}\n[]"):
            with self.subTest(text=text):
                self.write(".codex/hooks.json", text)
                self.assert_refused(".codex/hooks.json")
                self.assertEqual(self.snapshot().get(".codex/hooks.json")[2], text.encode())

    def test_values_that_jq_would_change(self):
        self.write(".codex/hooks.json", "{}")
        path = self.repo / ".codex/hooks.json"
        for body in (b'{"a": NaN}', b'{"a": [Infinity]}', b'{"a": -Infinity}', b'{"a": "x\xffy"}'):
            with self.subTest(body=body):
                path.write_bytes(body)
                self.assert_refused(".codex/hooks.json")
                self.assertEqual(path.read_bytes(), body)

    def test_jq_that_rounds_large_numbers_or_is_missing(self):
        self.write(".codex/hooks.json", "{}")
        fake = self.repo.parent / "old jq"
        fake.mkdir()
        for body in ("#!/bin/sh\necho '[12345678901234567000]'\n", "#!/bin/sh\nexit 127\n"):
            with self.subTest(body=body):
                (fake / "jq").write_text(body)
                (fake / "jq").chmod(0o755)
                path = self.env["PATH"]
                self.env["PATH"] = f"{fake}:{path}"
                try:
                    self.assert_refused("jq 1.8.1 or newer is required")
                finally:
                    self.env["PATH"] = path

    def test_duplicate_keys_at_any_depth(self):
        cases = [
            '{"a": 1, "a": 2}',
            '{"a": {"b": 1, "b": 2}}',
            '{"a": [{"b": {"c": 1, "c": {}}}]}',
            '{"a": {}, "a": {}}',
            '{"hooks": {"PreToolUse": []}, "hooks": {}}',
            '{"hooks": {"PreToolUse": [{"matcher": "m", "matcher": "m", "hooks": []}]}}',
            '{"a": 1, "x": {"y": [1, {"k": null, "k": null}]}}',
        ]
        for text in cases:
            with self.subTest(text=text):
                self.write(".agents/hooks.json", text)
                self.assert_refused("duplicate JSON key")

    def test_nothing_is_written_when_only_a_later_file_is_refused(self):
        self.write(".claude/settings.json", '{"ok": true}')
        self.write(".agents/hooks.json", '{"a": 1, "a": 1}')
        self.assert_refused("duplicate")
        self.assertFalse((self.repo / ".codex").exists())
        self.assertFalse((self.repo / ".claude/hooks").exists())

    def test_null_or_wrong_types(self):
        cases = [
            ('.codex/hooks.json', '{"hooks": null}', "object"),
            ('.codex/hooks.json', '{"hooks": []}', "object"),
            ('.codex/hooks.json', '{"hooks": "x"}', "object"),
            ('.codex/hooks.json', '{"hooks": {"PreToolUse": null}}', "list"),
            ('.codex/hooks.json', '{"hooks": {"PreToolUse": {}}}', "list"),
            ('.agents/hooks.json', '{"portable-edit-guard": null}', "object"),
            ('.agents/hooks.json', '{"portable-edit-guard": {"PreToolUse": 1}}', "list"),
            ('.claude/settings.json', '[]', "object"),
        ]
        for relative, text, needle in cases:
            with self.subTest(text=text):
                self.write(relative, text)
                self.assert_refused(needle)
                (self.repo / relative).unlink()
                for parent in (self.repo / relative).parents:
                    if parent == self.repo:
                        break
                    parent.rmdir()

    def test_remove_refuses_the_same_files(self):
        self.write(".codex/hooks.json", '{"hooks": null}')
        before = self.snapshot()
        result = self.remove(check=False)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.snapshot(), before)

    def test_usage_errors(self):
        for args in ((), ("--remove",), ("--bogus", "x"), (str(self.repo), str(self.repo))):
            result = self.run_installer(*args, check=False)
            self.assertEqual(result.returncode, 2, args)
            self.assertTrue(result.stderr.startswith("install-hooks.sh: "), result.stderr)


@unittest.skipIf(os.geteuid() == 0, "a read-only directory does not stop root")
class StagingFailure(InstallHooksCase):
    def test_failure_staging_the_last_file_changes_nothing(self):
        self.write(".claude/settings.json", OTHER, 0o600)
        (self.repo / ".agents").mkdir()
        (self.repo / ".agents").chmod(0o555)
        self.addCleanup((self.repo / ".agents").chmod, 0o755)
        before = self.snapshot()
        result = self.install(check=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot stage", result.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.repo / ".codex").exists())
        self.assertFalse((self.repo / ".claude/hooks").exists())
        self.assertEqual(os.listdir(self.repo / ".claude"), ["settings.json"])

    def test_failure_leaves_no_new_directories(self):
        (self.repo / ".claude").mkdir()
        (self.repo / ".claude").chmod(0o555)
        self.addCleanup((self.repo / ".claude").chmod, 0o755)
        before = self.snapshot()
        self.assertEqual(self.install(check=False).returncode, 2)
        self.assertEqual(self.snapshot(), before)


class Remove(InstallHooksCase):
    def test_install_then_remove_leaves_the_project_as_it_was(self):
        (self.repo / "tracked.txt").write_text("x")
        before = self.snapshot()
        self.install()
        self.assertNotEqual(self.snapshot(), before)
        self.remove()
        self.assertEqual(self.snapshot(), before)

    def test_install_then_remove_keeps_other_settings(self):
        files = {
            ".claude/settings.json": (OTHER, 0o600),
            ".codex/hooks.json": ('{"hooks": {"PreToolUse": [{"matcher": "x", "hooks": []}]}}', 0o640),
            ".agents/hooks.json": ('{"keep": [1, 2], "portable-edit-guard": {"Other": []}}', 0o644),
        }
        for relative, (text, mode) in files.items():
            self.write(relative, text, mode)
        self.install()
        self.remove()
        for relative, (text, mode) in files.items():
            path = self.repo / relative
            self.assertEqual(json.loads(path.read_text()), json.loads(text), relative)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), mode)
        claude = json.loads((self.repo / ".claude/settings.json").read_text())
        self.assertEqual(list(claude), ["z", "permissions", "big", "exact", "text", "hooks"])
        self.assertFalse((self.repo / GUARD).exists())
        self.assertFalse((self.repo / ".claude/hooks").exists())

    def test_remove_keeps_the_users_hooks_and_files(self):
        mine = {"matcher": "^Bash$", "hooks": [{"type": "command", "command": "echo mine"}]}
        self.install()
        path = self.repo / ".claude/settings.json"
        data = json.loads(path.read_text())
        data["hooks"]["PreToolUse"].insert(0, mine)
        path.write_text(json.dumps(data))
        self.write(".claude/hooks/mine.sh", "#!/bin/sh\n", 0o755)
        self.write(".codex/notes.txt", "keep")
        self.remove()
        self.assertEqual(json.loads(path.read_text()), {"hooks": {"PreToolUse": [mine]}})
        self.assertTrue((self.repo / ".claude/hooks/mine.sh").is_file())
        self.assertFalse((self.repo / GUARD).exists())
        self.assertFalse((self.repo / ".codex/hooks.json").exists())
        self.assertTrue((self.repo / ".codex/notes.txt").is_file())
        self.assertFalse((self.repo / ".agents").exists())

    def test_remove_refuses_an_edited_guard_before_any_change(self):
        self.install()
        (self.repo / GUARD).write_text("#!/bin/sh\nexit 0\n")
        before = self.snapshot()
        result = self.remove(check=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("existing guard differs", result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_remove_refuses_a_changed_entry_that_uses_the_guard(self):
        for relative in (".claude/settings.json", ".codex/hooks.json", ".agents/hooks.json"):
            with self.subTest(relative=relative):
                self.install()
                path = self.repo / relative
                original = path.read_text(encoding="utf-8")
                data = json.loads(original)
                key = "portable-edit-guard" if relative.startswith(".agents") else "hooks"
                data[key]["PreToolUse"][0]["hooks"][0]["timeout"] = 30
                for entries in (1, 2):  # alone, and beside the entry that install adds
                    if entries == 2:
                        data[key]["PreToolUse"] += json.loads(original)[key]["PreToolUse"]
                    path.write_text(json.dumps(data), encoding="utf-8")
                    before = self.snapshot()
                    result = self.remove(check=False)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("changed entry that uses the guard", result.stderr)
                    self.assertEqual(self.snapshot(), before)
                path.write_text(original, encoding="utf-8")
                self.remove()
                self.assertFalse((self.repo / GUARD).exists())

    def test_remove_refuses_a_renamed_hook_group_that_uses_the_guard(self):
        self.install()
        path = self.repo / ".agents/hooks.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({"mine": data["portable-edit-guard"]}), encoding="utf-8")
        before = self.snapshot()
        result = self.remove(check=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("changed entry that uses the guard", result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_remove_ignores_the_guard_name_outside_hook_commands(self):
        rule = {"permissions": {"deny": ["Edit(.claude/hooks/portable-edit-guard.sh)"]}}
        other = {"hooks": [{"type": "command", "command": "/opt/tools/portable-edit-guard.sh"}]}
        data = {**rule, "big": "x" * 200_000, "hooks": {"PostToolUse": [other]}}
        self.write(".claude/settings.json", json.dumps(data))
        self.install()
        self.remove()
        self.assertEqual(json.loads((self.repo / ".claude/settings.json").read_text()), data)
        self.assertFalse((self.repo / GUARD).exists())

    def test_remove_with_nothing_installed_succeeds_and_changes_nothing(self):
        self.write(".claude/settings.json", OTHER)
        (self.repo / ".agents").mkdir()
        before = self.snapshot()
        self.remove()
        self.assertEqual(self.snapshot(), before)
        self.install()
        self.remove()
        self.remove()
        self.assertEqual(json.loads((self.repo / ".claude/settings.json").read_text()), json.loads(OTHER))

    def test_remove_on_an_empty_project(self):
        before = self.snapshot()
        self.remove()
        self.assertEqual(self.snapshot(), before)

    def test_remove_finishes_after_a_partial_removal(self):
        self.install()
        (self.repo / GUARD).unlink()
        self.remove()
        self.assertEqual([p for p in self.snapshot() if not p.startswith(".git")], [])


if __name__ == "__main__":
    unittest.main()
