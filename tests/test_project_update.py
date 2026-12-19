"""Exercise `fleet update --project` with temporary repositories and a copy of the engine with new templates."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_project_setup as tps  # noqa: E402

ROOT = tps.ROOT
REVIEW = ".fleet/prompts/review.md"
ADVERSARIAL = ".fleet/prompts/adversarial.md"
GUARD = ".fleet/hooks/portable-edit-guard.sh"
SKILL = ".fleet/skills/fleet/SKILL.md"
TIERS = ".fleet/tiers"
CONFIG = ".fleet/config"


class UpdateTests(tps.Base):
    def setUp(self):
        super().setUp()
        self.engine = self.root / "engine2"
        for d in ("bin", "scripts", "templates"):
            shutil.copytree(ROOT / d, self.engine / d)
        (self.engine / "VERSION").write_text("v-new\n")
        self.repo = self.make_repo("proj", {"CLAUDE.md": b"Rules.\n"})
        self.ok("init", cwd=self.repo)

    def run_new(self, *args, cwd=None, **env):
        return subprocess.run(
            [str(self.engine / "bin" / "fleet"), *args], cwd=cwd or self.repo, env={**self.env, **env},
            capture_output=True, text=True, timeout=120,
        )

    def update(self):
        r = self.run_new("update", "--project")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        return r.stdout

    def tpl_edit(self, rel, text):
        (self.engine / "templates" / rel).write_text(text)

    def new_block(self):
        return (ROOT / "templates/project/block.md").read_text().replace("<!-- fleet:end -->", "New line.\n<!-- fleet:end -->")

    def record(self):
        return json.loads((self.repo / ".fleet/installed.json").read_text())

    def test_not_installed(self):
        bare = self.make_repo("bare")
        before = tps.snapshot(bare)
        r = self.run_new("update", "--project", cwd=bare)
        self.assertEqual(r.returncode, 2)
        self.assertIn("fleet init", r.stderr)
        self.assertEqual(tps.snapshot(bare), before)

    def test_unedited_files_move_and_uninstall_works(self):
        self.tpl_edit("project/review.md", "<!-- new review rules -->\n")
        self.tpl_edit("project/block.md", self.new_block())
        guard = self.engine / "templates/hooks/portable-edit-guard.sh"
        guard.write_text(guard.read_text() + "\n# newer\n")
        out = self.update()
        self.assertIn("new review rules", out)
        self.assertEqual((self.repo / REVIEW).read_text(), "<!-- new review rules -->\n")
        self.assertTrue((self.repo / GUARD).read_text().endswith("# newer\n"))
        self.assertTrue(os.access(self.repo / GUARD, os.X_OK))
        self.assertIn("New line.", (self.repo / "CLAUDE.md").read_text())
        self.assertEqual((self.repo / ".fleet/VERSION").read_text(), "v-new\n")
        self.assertEqual(self.record()["files"][REVIEW], hashlib.sha256(b"<!-- new review rules -->\n").hexdigest())
        self.assertEqual(self.update().count("diff --git"), 0)
        self.assertIn("up to date", self.update())
        self.ok("uninstall", "--project", cwd=self.repo)
        self.assertEqual(tps.snapshot(self.repo), tps.snapshot(self.make_repo("again", {"CLAUDE.md": b"Rules.\n"})))

    def test_edited_file_is_kept_with_diff_and_stays_edited(self):
        (self.repo / REVIEW).write_text("My rules.\n")
        self.tpl_edit("project/review.md", "<!-- new review rules -->\n")
        out = self.update()
        self.assertIn("edited", out)
        self.assertIn("+<!-- new review rules -->", out)
        self.assertEqual((self.repo / REVIEW).read_text(), "My rules.\n")
        self.assertEqual((self.repo / ".fleet/VERSION").read_text(), "v-new\n")
        out = self.update()  # the second run still sees the edit
        self.assertIn("+<!-- new review rules -->", out)
        self.assertEqual((self.repo / REVIEW).read_text(), "My rules.\n")
        r = self.ok("uninstall", "--project", cwd=self.repo)
        self.assertIn(REVIEW, r.stdout)
        self.assertEqual((self.repo / REVIEW).read_text(), "My rules.\n")

    def test_edit_with_unchanged_template_is_kept_silently(self):
        (self.repo / REVIEW).write_text("My rules.\n")
        self.tpl_edit("project/adversarial.md", "<!-- changed -->\n")
        out = self.update()
        self.assertNotIn(REVIEW, out)
        self.assertEqual((self.repo / REVIEW).read_text(), "My rules.\n")

    def test_edited_block_is_kept_with_diff(self):
        path = self.repo / "CLAUDE.md"
        path.write_text(path.read_text().replace("Second opinions", "My second opinions", 1))
        edited = path.read_bytes()
        self.tpl_edit("project/block.md", self.new_block())
        out = self.update()
        self.assertIn("+New line.", out)
        self.assertEqual(path.read_bytes(), edited)

    def test_removed_template(self):
        (self.engine / "templates/project/adversarial.md").unlink()
        self.update()
        self.assertFalse((self.repo / ADVERSARIAL).exists())
        self.assertNotIn(ADVERSARIAL, self.record()["files"])
        (self.repo / REVIEW).write_text("Mine.\n")
        (self.engine / "templates/project/review.md").unlink()
        out = self.update()
        self.assertIn(REVIEW, out)
        self.assertEqual((self.repo / REVIEW).read_text(), "Mine.\n")
        self.assertNotIn(REVIEW, self.record()["files"])

    def test_init_again_after_a_template_was_removed(self):
        (self.engine / "templates/project/adversarial.md").unlink()
        (self.engine / "templates/project/review.md").unlink()
        (self.repo / REVIEW).write_text("Mine.\n")
        # init checks the sandbox too, and would report it on stderr where user namespaces are blocked.
        fake = self.root / "fake-bwrap"
        fake.mkdir()
        (fake / "bwrap").write_text("#!/bin/sh\nexit 0\n")
        (fake / "bwrap").chmod(0o755)
        self.env["PATH"] = f"{fake}:{self.env['PATH']}"

        def init_changes_nothing():
            before = tps.snapshot(self.repo)
            r = self.run_new("init")
            self.assertEqual((r.returncode, r.stderr), (0, ""))
            self.assertEqual(tps.snapshot(self.repo), before)
            return r.stdout

        out = init_changes_nothing()
        self.assertIn(f"kept: {ADVERSARIAL} (from another Fleet version; run fleet update --project)", out)
        self.assertIn(f"kept: {REVIEW} (edited, left alone)", out)
        saved = (self.repo / ADVERSARIAL).read_bytes()
        (self.repo / ADVERSARIAL).unlink()
        init_changes_nothing()
        (self.repo / ADVERSARIAL).write_bytes(saved)
        self.update()
        self.assertFalse((self.repo / ADVERSARIAL).exists())
        init_changes_nothing()
        self.assertEqual((self.repo / REVIEW).read_text(), "Mine.\n")

    def test_first_init_without_a_template_writes_nothing(self):
        (self.engine / "templates/project/adversarial.md").unlink()
        fresh = self.make_repo("fresh")
        before = tps.snapshot(fresh)
        r = self.run_new("init", cwd=fresh)
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn(f"The template for {ADVERSARIAL} is missing", r.stderr)
        self.assertEqual(tps.snapshot(fresh), before)

    def test_killed_update_can_be_repeated_and_removed(self):
        self.tpl_edit("project/review.md", "<!-- new review rules -->\n")
        self.tpl_edit("project/adversarial.md", "<!-- new attack rules -->\n")
        # State after a kill: one file placed, the record and VERSION still old.
        (self.repo / REVIEW).write_text("<!-- new review rules -->\n")
        r = self.run_new("uninstall", "--project")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.repo / REVIEW).exists())
        self.assertFalse((self.repo / ".fleet").exists())

    def test_killed_update_repeat(self):
        self.tpl_edit("project/review.md", "<!-- new review rules -->\n")
        self.tpl_edit("project/adversarial.md", "<!-- new attack rules -->\n")
        (self.repo / REVIEW).write_text("<!-- new review rules -->\n")
        out = self.update()
        self.assertNotIn("edited", out)
        self.assertEqual((self.repo / ADVERSARIAL).read_text(), "<!-- new attack rules -->\n")
        self.assertEqual(self.record()["files"][REVIEW], hashlib.sha256(b"<!-- new review rules -->\n").hexdigest())

    def test_a_file_from_before_init_is_never_recorded(self):
        # It equals the new template by chance, or the old one when init ran.
        for text in (b"<!-- new review rules -->\n", (ROOT / "templates/project/review.md").read_bytes()):
            with self.subTest(text):
                repo = self.make_repo(f"own-{len(text)}", {REVIEW: (ROOT / "templates/project/review.md").read_bytes()})
                self.ok("init", cwd=repo)
                (repo / REVIEW).write_bytes(text)
                (self.engine / "templates/project/review.md").write_bytes(text)
                r = self.run_new("update", "--project", cwd=repo)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.run_new("uninstall", "--project", cwd=repo).returncode, 0)
                self.assertEqual((repo / REVIEW).read_bytes(), text)

    def test_a_version_file_from_before_init_is_not_replaced(self):
        own = (self.repo / ".fleet/VERSION").read_bytes()
        repo = self.make_repo("own-version", {".fleet/VERSION": own})
        self.ok("init", cwd=repo)
        before = tps.snapshot(repo)
        r = self.run_new("update", "--project", cwd=repo)
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn(".fleet/VERSION exists with other content", r.stderr)
        self.assertEqual(tps.snapshot(repo), before)

    def test_missing_parts_come_back(self):
        done = tps.snapshot(self.repo)
        (self.repo / SKILL).unlink()
        (self.repo / ".claude/skills/fleet").unlink()
        (self.repo / "AGENTS.md").unlink()
        (self.repo / "CLAUDE.md").write_bytes(b"Rules.\n")
        self.ok("update", "--project", cwd=self.repo)
        self.assertEqual(tps.snapshot(self.repo), done)

    def test_update_killed_at_every_write(self):
        """The old install lacks one file and one settings file that the new engine has, and has one it dropped."""
        before = tps.snapshot(self.make_repo("pristine", {"CLAUDE.md": b"Rules.\n"}))
        (self.repo / ADVERSARIAL).unlink()
        (self.repo / ".agents/hooks.json").unlink()
        rec = self.record()
        del rec["files"][ADVERSARIAL]
        del rec["settings"][".agents/hooks.json"]
        (self.repo / ".fleet/installed.json").write_text(json.dumps(rec))
        self.tpl_edit("project/review.md", "<!-- new review rules -->\n")
        self.tpl_edit("project/block.md", self.new_block())
        (self.engine / "templates/project/fleet-command.rules").unlink()
        self.fake_commands()
        whole, states = self.kill_points(
            self.repo, lambda cwd, **env: self.run_new("update", "--project", cwd=cwd, **env), 6
        )
        done = tps.snapshot(whole)
        for n, run in enumerate(states, 1):
            with self.subTest(kill_at=n):
                removal = self.root / f"removal-{n}"
                shutil.copytree(run, removal, symlinks=True)
                again = self.run_new("update", "--project", cwd=run)
                self.assertEqual(again.returncode, 0, again.stderr)
                self.assertEqual(tps.snapshot(run), done)
                gone = self.run_new("uninstall", "--project", cwd=removal)
                self.assertEqual(gone.returncode, 0, gone.stderr)
                self.assertEqual(tps.snapshot(removal), before)

    def test_init_names_update(self):
        self.tpl_edit("project/review.md", "<!-- new review rules -->\n")
        r = self.run_new("init")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("fleet update --project", r.stdout)
        self.assertNotIn("(edited", r.stdout.split(REVIEW)[1].split("\n")[0])

    # Scenario 10: the model registry files and entries
    def test_init_writes_a_comments_only_tiers_file(self):
        text = (self.repo / TIERS).read_text()
        self.assertTrue(text.strip())
        self.assertTrue(all(line.startswith("#") for line in text.splitlines() if line.strip()))
        self.assertIn(TIERS, self.record()["files"])

    def phase_three(self):
        """Turn the project into one that Phase 3 set up: no tiers file, no models entries."""
        rules = self.repo / ".codex/rules/fleet-command.rules"
        old = rules.read_text().replace(', "models", "quota"', "")
        rules.write_text(old)
        (self.repo / TIERS).unlink()
        entries = ["Bash(fleet models *)", "Bash(fleet quota *)"]
        settings = self.repo / ".claude/settings.json"
        data = json.loads(settings.read_text())
        for entry in entries:
            data["permissions"]["allow"].remove(entry)
        settings.write_text(json.dumps(data, indent=2) + "\n")
        record = self.record()
        del record["files"][TIERS]
        record["files"][".codex/rules/fleet-command.rules"] = hashlib.sha256(old.encode()).hexdigest()
        for entry in entries:
            record["settings"][".claude/settings.json"]["allow"].remove(entry)
        before = hashlib.sha256(settings.read_bytes()).hexdigest()
        (self.repo / ".fleet/installed.json").write_text(json.dumps(record, indent=2) + "\n")
        return before

    def test_update_from_a_phase_three_project_adds_the_new_files_and_entries(self):
        self.phase_three()
        out = self.run_new("update", "--project")
        self.assertEqual(out.returncode, 0, out.stderr + out.stdout)
        self.assertTrue((self.repo / TIERS).exists())
        self.assertIn("Bash(fleet models *)", json.loads((self.repo / ".claude/settings.json").read_text())["permissions"]["allow"])
        self.assertIn('"models", "quota"', (self.repo / ".codex/rules/fleet-command.rules").read_text())
        self.assertIn('"command(fleet models)"', out.stdout)
        self.assertIn('"command(fleet quota)"', out.stdout)
        self.assertIn("Bash(fleet quota *)", json.loads((self.repo / ".claude/settings.json").read_text())["permissions"]["allow"])
        self.assertIn(TIERS, self.record()["files"])
        self.assertIn("Bash(fleet models *)", self.record()["settings"][".claude/settings.json"]["allow"])
        self.assertIn("up to date", self.update())
        self.assertNotIn("command(fleet", self.run_new("update", "--project").stdout)

    def test_edited_tiers_file_is_kept_and_uninstall_leaves_nothing_else(self):
        (self.repo / TIERS).write_text("claude newmodel claude general - default\n")
        self.update()
        self.assertEqual((self.repo / TIERS).read_text(), "claude newmodel claude general - default\n")
        r = self.ok("uninstall", "--project", cwd=self.repo)
        self.assertIn(f"kept: {TIERS}", r.stdout)
        left = [p for p in tps.snapshot(self.repo) if not p.startswith(".git")]
        self.assertEqual(sorted(left), sorted([".fleet", ".fleet/installed.json", TIERS, "CLAUDE.md", "README", "sub", "sub/file"]))

    def test_uninstall_after_init_removes_the_tiers_file(self):
        self.ok("uninstall", "--project", cwd=self.repo)
        self.assertFalse((self.repo / ".fleet").exists())

    # Scenario 10: the config file
    def test_init_writes_a_comments_only_config_file_and_no_allow_entry_for_config(self):
        text = (self.repo / CONFIG).read_text()
        self.assertTrue(text.strip())
        self.assertTrue(all(line.startswith("#") for line in text.splitlines() if line.strip()))
        self.assertIn(CONFIG, self.record()["files"])
        self.assertNotIn("fleet config", (self.repo / ".claude/settings.json").read_text())
        self.assertNotIn("config", (self.repo / ".codex/rules/fleet-command.rules").read_text())

    def test_update_adds_a_missing_config_file_and_keeps_one_edited_by_config_critical_add(self):
        (self.repo / CONFIG).unlink()
        record = self.record()
        del record["files"][CONFIG]
        (self.repo / ".fleet/installed.json").write_text(json.dumps(record, indent=2) + "\n")
        self.update()
        self.assertTrue((self.repo / CONFIG).exists())
        added = self.run_new("config", "critical", "add", "src/*")
        self.assertEqual(added.returncode, 0, added.stderr)
        self.tpl_edit("project/config", "# newer text\n")
        self.update()
        self.assertIn("critical=src/*", (self.repo / CONFIG).read_text())
        gone = self.ok("uninstall", "--project", cwd=self.repo)
        self.assertIn(f"kept: {CONFIG}", gone.stdout)
        left = [p for p in tps.snapshot(self.repo) if not p.startswith(".git")]
        self.assertEqual(sorted(left), sorted([".fleet", ".fleet/installed.json", CONFIG, "CLAUDE.md", "README", "sub", "sub/file"]))

    def test_uninstall_after_init_removes_the_config_file(self):
        self.ok("uninstall", "--project", cwd=self.repo)
        self.assertFalse((self.repo / ".fleet").exists())

    # Scenario 10: the critique file and entry
    def test_update_from_a_project_without_critique_adds_the_file_and_entry(self):
        crit = ".fleet/prompts/critique.md"
        rules = self.repo / ".codex/rules/fleet-command.rules"
        old = rules.read_text().replace(' "critique",', "")
        rules.write_text(old)
        (self.repo / crit).unlink()
        entry = "Bash(fleet critique *)"
        settings = self.repo / ".claude/settings.json"
        data = json.loads(settings.read_text())
        data["permissions"]["allow"].remove(entry)
        settings.write_text(json.dumps(data, indent=2) + "\n")
        record = self.record()
        del record["files"][crit]
        record["files"][".codex/rules/fleet-command.rules"] = hashlib.sha256(old.encode()).hexdigest()
        record["settings"][".claude/settings.json"]["allow"].remove(entry)
        (self.repo / ".fleet/installed.json").write_text(json.dumps(record, indent=2) + "\n")
        out = self.run_new("update", "--project")
        self.assertEqual(out.returncode, 0, out.stderr + out.stdout)
        self.assertTrue((self.repo / crit).read_text().startswith("<!--"))
        self.assertIn(entry, json.loads(settings.read_text())["permissions"]["allow"])
        self.assertIn('"critique"', rules.read_text())
        self.assertIn('"command(fleet critique)"', out.stdout)
        # An edited critique file is kept on removal.
        (self.repo / crit).write_text("Check the rollback.\n")
        gone = self.ok("uninstall", "--project", cwd=self.repo)
        self.assertIn(f"kept: {crit}", gone.stdout)
        self.assertEqual((self.repo / crit).read_text(), "Check the rollback.\n")


if __name__ == "__main__":
    unittest.main()
