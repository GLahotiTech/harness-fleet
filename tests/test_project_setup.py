"""Exercise `fleet init`, `fleet uninstall --project` and the project review rules with temporary repositories."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_setup  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FLEET = ROOT / "bin" / "fleet"
START = b"<!-- fleet:start -->"


class Link(str):
    """A symbolic link target in a layout."""


def layouts(text):
    return {
        "empty": {},
        "claude": {"CLAUDE.md": text},
        "agents": {"AGENTS.md": text},
        "claude-links-agents": {"AGENTS.md": text, "CLAUDE.md": Link("AGENTS.md")},
        "agents-links-claude": {"CLAUDE.md": text, "AGENTS.md": Link("CLAUDE.md")},
        "separate": {"CLAUDE.md": b"C " + text, "AGENTS.md": b"A " + text},
        "import": {"CLAUDE.md": b"@AGENTS.md\n", "AGENTS.md": text},
    }


TEXTS = {"newline": b"Rules.\n", "no-final-newline": b"Rules.", "crlf": b"Rules.\r\nMore.\r\n", "empty": b""}


def snapshot(root):
    """Every path with its type, mode, link target or bytes. Git's own directory is left out."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        if dirpath == str(root) and ".git" in dirnames:
            dirnames.remove(".git")
        if dirpath == str(root) and ".git" in filenames:
            filenames.remove(".git")
        for name in dirnames + filenames:
            p = Path(dirpath) / name
            rel = str(p.relative_to(root))
            mode = p.lstat().st_mode & 0o7777
            if p.is_symlink():
                out[rel] = ("link", os.readlink(p))
            elif p.is_dir():
                out[rel] = ("dir", mode)
            else:
                out[rel] = ("file", mode, p.read_bytes())
    return out


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="fleet-init-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": str(self.home),
            # Never reach a real CLI from init's login check.
            "CLAUDE_BIN": "/nonexistent",
            "CODEX_BIN": "/nonexistent",
            "AGY_BIN": "/nonexistent",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
            "GIT_AUTHOR_NAME": "Fixture",
            "GIT_AUTHOR_EMAIL": "fixture@example.com",
            "GIT_COMMITTER_NAME": "Fixture",
            "GIT_COMMITTER_EMAIL": "fixture@example.com",
        }

    def git(self, *args, cwd):
        return subprocess.run(["git", *args], cwd=cwd, env=self.env, check=True, capture_output=True, text=True).stdout

    def make_repo(self, name, files=None):
        repo = self.root / name
        repo.mkdir()
        self.git("init", "-qb", "main", cwd=repo)
        # Git would otherwise start maintenance in the background, which changes .git while a test copies it.
        self.git("config", "maintenance.auto", "false", cwd=repo)
        (repo / "README").write_text("readme\n")
        (repo / "sub").mkdir()
        (repo / "sub" / "file").write_text("x\n")
        for rel, body in (files or {}).items():
            path = repo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(body, Link):
                path.symlink_to(str(body))
            else:
                path.write_bytes(body)
        self.git("add", "-A", cwd=repo)
        self.git("commit", "-qm", "start", cwd=repo)
        return repo

    def fleet(self, *args, cwd, **env):
        return subprocess.run(
            [str(FLEET), *args], cwd=cwd, env={**self.env, **env}, capture_output=True, text=True, timeout=120
        )

    def ok(self, *args, cwd, **env):
        r = self.fleet(*args, cwd=cwd, **env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def refused(self, *args, cwd, **env):
        before = snapshot(cwd)
        r = self.fleet(*args, cwd=cwd, **env)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertEqual(snapshot(cwd), before, "a refused run wrote something")
        return r

    def fake_commands(self):
        """Put the fake `mv` and `rm` first on PATH. They share one counter, so a run can stop at any call."""
        fake = self.root / "fakebin"
        fake.mkdir()
        for name in ("mv", "rm"):
            (fake / name).write_text(FAKE_COMMAND.replace("@NAME@", name))
            (fake / name).chmod(0o755)
        self.env["PATH"] = f"{fake}:{self.env['PATH']}"

    def kill_points(self, start, command, at_least):
        """Run command(cwd, **env) once on a copy of start; return the finished copy and, for each `mv` and `rm`,
        the project as a kill at that call leaves it. Real kills at three calls show that the copies are right."""
        record, whole, count = self.root / "recorded", self.root / "whole", self.root / "count"
        record.mkdir()
        shutil.copytree(start, whole, symlinks=True)
        count.write_text("0")
        r = command(whole, FAKE_MV_COUNT=str(count), FAKE_MV_RECORD=str(record))
        self.assertEqual(r.returncode, 0, r.stderr)
        total = int(count.read_text())
        self.assertGreaterEqual(total, at_least, "the fake commands did not see enough calls")
        states = [record / str(n) for n in range(1, total + 1)]
        self.assertEqual({p.name for p in record.iterdir()}, {p.name for p in states})
        for n in sorted({1, (total + 1) // 2, total}):
            killed = self.root / f"killed-{n}"
            shutil.copytree(start, killed, symlinks=True)
            count.write_text("0")
            r = command(killed, FAKE_MV_COUNT=str(count), FAKE_MV_KILL_AT=str(n))
            self.assertEqual(r.returncode, -9, r.stderr)
            self.assertEqual(snapshot(killed), snapshot(states[n - 1]), f"a kill at call {n} leaves something else")
        return whole, states

    def init(self, repo):
        return self.ok("init", cwd=repo)

    def uninstall(self, repo):
        return self.ok("uninstall", "--project", cwd=repo)


class InitAndUninstall(Base):
    # Scenarios 1 and 2
    def test_init_then_uninstall_restores_the_tree_newline(self):
        self.check_round_trip("newline")

    def test_init_then_uninstall_restores_the_tree_no_final_newline(self):
        self.check_round_trip("no-final-newline")

    def test_init_then_uninstall_restores_the_tree_crlf(self):
        self.check_round_trip("crlf")

    def test_init_then_uninstall_restores_the_tree_empty(self):
        self.check_round_trip("empty")

    def check_round_trip(self, wanted):
        # Every layout starts with a settings file for half of the texts and without one for the others.
        # The empty layout has no text, so it needs only these two cases. Fleet never looks at whether its
        # files are committed, so one committed case is enough.
        cases = [
            (text_name, name, files, False, (i + j) % 2 == 0)
            for i, (text_name, text) in enumerate(TEXTS.items())
            for j, (name, files) in enumerate(layouts(text).items())
            if files or i < 2
        ]
        cases.append(("newline", "separate", layouts(TEXTS["newline"])["separate"], True, True))
        self.assertEqual(len(TEXTS), 4, "add a test for the new text")
        for text_name, name, files, committed, settings in cases:
            if text_name != wanted:
                continue
            with self.subTest(text=text_name, layout=name, committed=committed, settings=settings):
                present = {**files, ".claude/settings.json": b"{}"} if settings else files
                repo = self.make_repo(f"{text_name}-{name}-{committed}", present)
                before = snapshot(repo)
                self.init(repo)
                self.check_block(repo, name, files, before)
                after = snapshot(repo)
                again = self.ok("init", cwd=repo)
                self.assertEqual(snapshot(repo), after, "a second init changed something")
                self.assertIn("nothing to change", again.stdout)
                if committed:
                    self.git("add", "-A", cwd=repo)
                    self.git("commit", "-qm", "fleet", cwd=repo)
                self.uninstall(repo)
                self.assertEqual(snapshot(repo), before)

    def check_block(self, repo, name, files, before):
        """The block appears once where each CLI reads, and the user's text and links stay."""
        for reader in ("CLAUDE.md", "AGENTS.md"):
            seen = (repo / reader).read_bytes()
            if name == "import" and reader == "CLAUDE.md":
                seen += (repo / "AGENTS.md").read_bytes()
            self.assertEqual(seen.count(START), 1, reader)
        for rel, body in files.items():
            if isinstance(body, Link):
                self.assertEqual(os.readlink(repo / rel), str(body))
            else:
                self.assertTrue((repo / rel).read_bytes().startswith(body), rel)
        if name == "import":
            self.assertEqual((repo / "CLAUDE.md").read_bytes(), before["CLAUDE.md"][2])
        for link in (".claude/skills/fleet", ".agents/skills/fleet"):
            self.assertEqual(os.readlink(repo / link), "../../.fleet/skills/fleet")
        self.assertTrue((repo / ".fleet/skills/fleet/SKILL.md").read_text().startswith("---\nname: fleet\n"))

    def test_init_adds_back_what_is_missing_and_keeps_edits(self):
        repo = self.make_repo("repo", {"CLAUDE.md": b"Rules.\n"})
        self.init(repo)
        (repo / ".fleet/prompts/review.md").write_text("my rules\n")
        (repo / ".fleet/prompts/adversarial.md").unlink()
        (repo / ".agents/skills/fleet").unlink()
        r = self.init(repo)
        self.assertEqual((repo / ".fleet/prompts/review.md").read_text(), "my rules\n")
        self.assertTrue((repo / ".fleet/prompts/adversarial.md").is_file())
        self.assertTrue((repo / ".agents/skills/fleet").is_symlink())
        self.assertIn("review.md", r.stdout)
        self.uninstall(repo)
        self.assertEqual(
            sorted(p for p in snapshot(repo) if p.startswith(".")), [".fleet", ".fleet/installed.json", ".fleet/prompts", ".fleet/prompts/review.md"]
        )

    def test_one_skills_directory_linking_to_the_other_gets_one_link(self):
        repo = self.make_repo("repo", {".agents/skills/other/x": b"x"})
        (repo / ".claude").mkdir()
        (repo / ".claude/skills").symlink_to("../.agents/skills")
        before = snapshot(repo)
        self.init(repo)
        self.assertTrue((repo / ".agents/skills/fleet").is_symlink())
        self.assertTrue((repo / ".claude/skills/fleet/SKILL.md").is_file())
        self.uninstall(repo)
        self.assertEqual({k: v for k, v in snapshot(repo).items() if k != ".claude"}, {k: v for k, v in before.items() if k != ".claude"})
        self.assertTrue((repo / ".claude/skills").is_symlink())

    def test_linked_worktree_and_subdirectory(self):
        repo = self.make_repo("repo", {"CLAUDE.md": b"Rules.\n"})
        tree = repo / ".trees" / "w"
        self.git("worktree", "add", "-q", "-b", "task/w", str(tree), cwd=repo)
        before = snapshot(tree)
        self.ok("init", cwd=tree / "sub")
        self.assertTrue((tree / ".fleet/installed.json").is_file())
        self.assertFalse((repo / ".fleet").exists())
        self.ok("uninstall", "--project", cwd=tree / "sub")
        self.assertEqual(snapshot(tree), before)
        before = snapshot(repo)
        self.ok("init", cwd=repo / "sub")
        self.assertTrue((repo / ".fleet/installed.json").is_file())
        self.ok("uninstall", "--project", cwd=repo / "sub")
        self.assertEqual(snapshot(repo), before)

    def test_ignored_paths_are_named(self):
        ignored = {".claude/settings.json", ".fleet/VERSION", ".fleet/installed.json"}
        repo = self.make_repo("ignoring", {".gitignore": "".join(f"/{rel}\n" for rel in sorted(ignored)).encode()})
        warning = r"(?m)^fleet: warning: Git ignores (.*); other checkouts will not get them\.$"
        found = re.search(warning, self.ok("init", cwd=repo).stderr)
        self.assertIsNotNone(found)
        self.assertEqual(sorted(found[1].split(" ")), sorted(ignored))
        self.assertNotRegex(self.ok("init", cwd=self.make_repo("plain")).stderr, warning)

    def test_uninstall_without_install(self):
        repo = self.make_repo("repo")
        before = snapshot(repo)
        r = self.uninstall(repo)
        self.assertIn("not set up", r.stdout)
        self.assertEqual(snapshot(repo), before)

    def test_existing_equal_files_are_not_removed(self):
        repo = self.make_repo("repo", {"CLAUDE.md": b"Rules.\n"})
        self.init(repo)
        (repo / ".fleet/installed.json").unlink()
        self.git("add", "-A", cwd=repo)
        self.git("commit", "-qm", "fleet", cwd=repo)
        # Same files, no record: nothing is claimed, and every command says how to get the record back.
        self.assertIn("restore it from Git", self.init(repo).stderr)
        self.assertIn("restore it from Git", self.refused("uninstall", "--project", cwd=repo).stderr)
        self.assertIn("restore it from Git", self.refused("update", "--project", cwd=repo).stderr)
        self.assertTrue((repo / ".fleet/skills/fleet/SKILL.md").is_file())


class Edits(Base):
    # Scenario 3
    def test_edits_stay_and_are_listed(self):
        repo = self.make_repo("repo", {"CLAUDE.md": b"Rules.\n"})
        self.init(repo)
        with open(repo / ".fleet/skills/fleet/SKILL.md", "a") as f:
            f.write("mine\n")
        (repo / ".fleet/prompts/review.md").write_text("my review rules\n")
        with open(repo / "CLAUDE.md", "a") as f:
            f.write("mine too\n")
        r = self.uninstall(repo)
        self.assertEqual((repo / "CLAUDE.md").read_bytes(), b"Rules.\nmine too\n")
        self.assertTrue((repo / ".fleet/skills/fleet/SKILL.md").read_text().endswith("mine\n"))
        self.assertEqual((repo / ".fleet/prompts/review.md").read_text(), "my review rules\n")
        self.assertFalse((repo / ".fleet/prompts/adversarial.md").exists())
        self.assertFalse((repo / ".claude").exists())
        self.assertIn("SKILL.md", r.stdout)
        self.assertIn("review.md", r.stdout)
        self.ok("init", cwd=repo)
        self.assertEqual((repo / ".fleet/prompts/review.md").read_text(), "my review rules\n")

    def test_text_added_after_the_block_stays_on_its_own_line(self):
        for text in (b"Never push", b"Never push\n", b"A\r\n"):
            with self.subTest(text):
                repo = self.make_repo(f"after-{len(text)}", {"CLAUDE.md": text})
                self.init(repo)
                with (repo / "CLAUDE.md").open("ab") as f:
                    f.write(b"Always test\n")
                self.uninstall(repo)
                want = text if text.endswith(b"\n") else text + b"\n"
                self.assertEqual((repo / "CLAUDE.md").read_bytes(), want + b"Always test\n")

    def test_a_file_changed_to_crlf_loses_the_whole_separator(self):
        for text in (b"one\r\ntwo\r\n", b"one\r\ntwo"):
            with self.subTest(text):
                repo = self.make_repo(f"crlf-{len(text)}", {"CLAUDE.md": text})
                self.init(repo)
                path = repo / "CLAUDE.md"
                path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
                self.uninstall(repo)
                self.assertEqual(path.read_bytes(), text)

    def test_a_removed_blank_line_does_not_cost_the_users_newline(self):
        repo = self.make_repo("repo", {"CLAUDE.md": b"Rules.\n"})
        self.init(repo)
        path = repo / "CLAUDE.md"
        path.write_bytes(path.read_bytes().replace(b"Rules.\n\n", b"Rules.\n"))
        self.uninstall(repo)
        self.assertEqual(path.read_bytes(), b"Rules.\n")

    def test_edited_block_stays(self):
        repo = self.make_repo("repo", {"CLAUDE.md": b"Rules.\n"})
        self.init(repo)
        text = (repo / "CLAUDE.md").read_text().replace("<!-- fleet:end -->", "My own line.\n<!-- fleet:end -->")
        (repo / "CLAUDE.md").write_text(text)
        r = self.uninstall(repo)
        self.assertEqual((repo / "CLAUDE.md").read_text(), text)
        self.assertIn("block was edited", r.stdout)
        self.ok("uninstall", "--project", cwd=repo)

    def test_created_file_with_other_text_stays(self):
        repo = self.make_repo("repo")
        self.init(repo)
        with open(repo / "CLAUDE.md", "a") as f:
            f.write("mine\n")
        r = self.uninstall(repo)
        self.assertEqual((repo / "CLAUDE.md").read_text(), "mine\n")
        self.assertIn("other text", r.stdout)
        self.assertFalse((repo / "AGENTS.md").exists())


class OtherVersion(Base):
    def test_unedited_content_of_another_version_is_removed(self):
        repo = self.make_repo("repo", {"CLAUDE.md": b"Rules.\n"})
        before = snapshot(repo)
        self.init(repo)
        old = b"<!-- fleet:start -->\nOld text\n<!-- fleet:end -->\n"
        (repo / "CLAUDE.md").write_bytes(b"Rules.\n\n" + old)
        (repo / ".fleet/VERSION").write_bytes(b"v0\n")
        path = repo / ".fleet/installed.json"
        rec = json.loads(path.read_text())
        rec["blocks"]["CLAUDE.md"]["sha256"] = hashlib.sha256(old).hexdigest()
        rec["files"][".fleet/VERSION"] = hashlib.sha256(b"v0\n").hexdigest()
        path.write_text(json.dumps(rec))
        self.assertIn("another Fleet version", self.init(repo).stdout)
        self.uninstall(repo)
        self.assertEqual(snapshot(repo), before)


class Refusals(Base):
    # Scenario 4
    def test_refused_with_nothing_written(self):
        def foreign_skill(repo):
            (repo / ".claude/skills/fleet").mkdir(parents=True)
            (repo / ".claude/skills/fleet/x").write_text("x")

        def symlinked_fleet(repo):
            (repo / "elsewhere").mkdir()
            (repo / ".fleet").symlink_to("elsewhere")

        def symlinked_claude(repo):
            (repo / "elsewhere").mkdir()
            (repo / ".claude").symlink_to("elsewhere")

        def foreign_prompt(repo):
            (repo / ".fleet/prompts").mkdir(parents=True)
            (repo / ".fleet/prompts/review.md").write_text("mine\n")

        def foreign_link(repo):
            (repo / ".agents/skills").mkdir(parents=True)
            (repo / ".agents/skills/fleet").symlink_to("../../elsewhere")

        def skills_file(repo):
            (repo / ".agents").mkdir()
            (repo / ".agents/skills").write_text("x")

        def invalid_record(repo):
            (repo / ".fleet").mkdir()
            (repo / ".fleet/installed.json").write_text("{not json")

        def markers(*lines):
            def make(repo):
                (repo / "CLAUDE.md").write_text("\n".join(lines) + "\n")
            return make

        cases = {
            "foreign skill": foreign_skill,
            "symlinked .fleet": symlinked_fleet,
            "symlinked .claude": symlinked_claude,
            "foreign prompt": foreign_prompt,
            "foreign link": foreign_link,
            "invalid record": invalid_record,
            "skills is a file": skills_file,
            "start only": markers("a", "<!-- fleet:start -->", "b"),
            "end first": markers("<!-- fleet:end -->", "<!-- fleet:start -->"),
            "twice": markers("<!-- fleet:start -->", "<!-- fleet:end -->", "<!-- fleet:start -->", "<!-- fleet:end -->"),
            "not a whole line": markers("see <!-- fleet:start --> here", "<!-- fleet:end -->"),
        }
        for name, setup in cases.items():
            with self.subTest(name):
                repo = self.make_repo(name.replace(" ", "-"))
                setup(repo)
                self.refused("init", cwd=repo)

    def test_a_worktree_where_the_guard_blocks_every_edit_is_refused(self):
        repo = self.make_repo("repo")
        tree = self.root / "elsewhere"
        self.git("worktree", "add", "-q", "-b", "task/w", str(tree), cwd=repo)
        self.assertIn(".trees/", self.refused("init", cwd=tree).stderr)

    def test_a_home_directory_checkout_is_refused(self):
        repo = self.make_repo("dotfiles")
        (repo / "notes").mkdir()
        self.env["HOME"] = str(repo)
        self.refused("init", cwd=repo / "notes")
        alias = self.root / "alias"
        alias.symlink_to(repo)
        self.env["HOME"] = str(alias)
        self.assertIn("home directory", self.refused("init", cwd=repo).stderr)

    def test_a_linked_staging_directory_is_not_followed(self):
        for command in (["init"], ["uninstall", "--project"]):
            with self.subTest(command):
                repo = self.make_repo("stage-" + command[0], {"CLAUDE.md": b"Rules.\n"})
                self.init(repo)
                outside = self.root / ("outside-" + command[0])
                outside.mkdir()
                for name in ("record", "pre", "post", "new"):
                    (outside / name).write_text("mine\n")
                (repo / ".fleet/.tmp").symlink_to(outside)
                before = snapshot(outside)
                self.ok(*command, cwd=repo)
                self.assertEqual(snapshot(outside), before)

    def test_uninstall_does_not_remove_directories_through_a_link(self):
        repo = self.make_repo("repo")
        self.init(repo)
        shutil.rmtree(repo / ".claude")
        outside = self.root / "outside"
        (outside / "skills").mkdir(parents=True)
        (repo / ".claude").symlink_to(outside)
        self.uninstall(repo)
        self.assertTrue((outside / "skills").is_dir())

    def test_links_that_lead_elsewhere_are_refused(self):
        repo = self.make_repo("repo", {"CLAUDE.md": b"c\n", "other.md": b"o\n"})
        (repo / "AGENTS.md").symlink_to("other.md")
        self.refused("init", cwd=repo)
        repo = self.make_repo("dangling")
        (repo / "AGENTS.md").symlink_to("missing.md")
        self.refused("init", cwd=repo)

    def sha(self, text):
        return hashlib.sha256(text).hexdigest()

    def record(self, repo):
        return json.loads((repo / ".fleet/installed.json").read_text())

    def forged(self, **changes):
        repo = self.make_repo(f"forged-{len(list(self.root.iterdir()))}", {"CLAUDE.md": b"Rules.\n"})
        self.init(repo)
        (repo / "decoy").mkdir()
        (repo / "decoy/review.md").write_bytes((repo / ".fleet/prompts/review.md").read_bytes())
        rec = self.record(repo)
        for key, value in changes.items():
            rec[key] = value(rec[key]) if callable(value) else value
        (repo / ".fleet/installed.json").write_text(json.dumps(rec))
        return repo

    def test_forged_records_delete_nothing_else(self):
        digest = self.sha(b"x")
        bad = {
            "outside path": {"files": lambda f: {**f, "../x": digest}},
            "other repository file": {"files": lambda f: {**f, "README": self.sha(b"readme\n")}},
            "file not in the list": {"files": lambda f: {**f, ".fleet/other": digest}},
            "directory not in the list": {"dirs": lambda d: d + ["sub"]},
            "link not in the list": {"links": lambda lk: lk + ["README"]},
            "block of another file": {"blocks": lambda b: {**b, "README": {"created": True, "newlines": 0, "sha256": digest}}},
            "extra key": {"extra": 1},
            "bad hash": {"files": lambda f: {**f, ".fleet/VERSION": "zz"}},
            "bad block hash": {"blocks": lambda b: {k: {**v, "sha256": "x"} for k, v in b.items()}},
            "bad newlines": {"blocks": lambda b: {k: {**v, "newlines": 9} for k, v in b.items()}},
        }
        for name, change in bad.items():
            with self.subTest(name):
                repo = self.forged(**change)
                self.refused("uninstall", "--project", cwd=repo)
                self.refused("init", cwd=repo)
                self.assertTrue((repo / "README").is_file())

    def test_forged_record_cannot_reach_through_links(self):
        repo = self.forged()
        # A link with another target is not ours, and a recorded path behind a link is not touched.
        link = repo / ".claude/skills/fleet"
        link.unlink()
        link.symlink_to("../../decoy")
        shutil.rmtree(repo / ".fleet/prompts")
        (repo / ".fleet/prompts").symlink_to("../decoy")
        r = self.uninstall(repo)
        self.assertTrue(link.is_symlink())
        self.assertEqual(os.readlink(link), "../../decoy")
        self.assertTrue((repo / "decoy/review.md").is_file())
        self.assertIn(".claude/skills/fleet", r.stdout)

    def test_forged_record_cannot_remove_an_unlisted_equal_entry(self):
        repo = self.forged()
        (repo / "AGENTS.md").unlink()
        (repo / "AGENTS.md").symlink_to("decoy/review.md")
        rec = self.record(repo)
        rec["instruction_links"] = ["AGENTS.md"]
        (repo / ".fleet/installed.json").write_text(json.dumps(rec))
        self.uninstall(repo)
        self.assertTrue((repo / "AGENTS.md").is_symlink())
        self.assertTrue((repo / "decoy/review.md").is_file())


FAKE_COMMAND = """#!/bin/sh
[ -n "$FAKE_MV_COUNT" ] || exec /usr/bin/@NAME@ "$@"
n=0
[ ! -e "$FAKE_MV_COUNT" ] || read -r n <"$FAKE_MV_COUNT"
n=$((n + 1))
echo "$n" >"$FAKE_MV_COUNT"
# The project as a kill at this call would leave it. A failed copy must not go unnoticed.
if [ -n "$FAKE_MV_RECORD" ] && ! cp -a -- . "$FAKE_MV_RECORD/$n"; then
    kill -9 "$PPID"
    exit 1
fi
if [ "$n" = "$FAKE_MV_KILL_AT" ]; then
    kill -9 "$PPID"
    exit 1
fi
if [ -n "$FAKE_MV_HOLD" ] && [ "$n" = 1 ]; then
    : >"$FAKE_MV_HOLD"
    i=0
    while [ ! -e "$FAKE_MV_HOLD.release" ] && [ "$i" -lt 300 ]; do sleep 0.1; i=$((i + 1)); done
fi
exec /usr/bin/@NAME@ "$@"
"""


class Rules(unittest.TestCase):
    """Scenario 6: a review gets Fleet's prompt plus the project rules from the base commit."""

    object_format = "sha1"
    setUp = test_setup.PortableSetup.setUp
    run_command = test_setup.PortableSetup.run_command
    git = test_setup.PortableSetup.git
    script = test_setup.PortableSetup.script
    create_worktree = test_setup.PortableSetup.create_worktree
    fake_workers = test_setup.PortableSetup.fake_workers

    def prepare(self, rules=None, mode_bits=None):
        # The branch starts before the rules, so that an unusable .fleet on the default branch does not
        # stop `fleet tree new`, which reads .fleet/config from there.
        self.create_worktree()
        for rel, body in (rules or {}).items():
            path = self.repo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(body, Link):
                path.symlink_to(str(body))
            else:
                path.write_bytes(body)
        self.git("add", "-A")
        self.git("commit", "-qm", "rules", "--allow-empty")
        self.fake_workers()
        dump = self.repo.parent / "dump.json"
        wrapper = self.bin / "bwrap"
        wrapper.write_text(
            f"""#!{sys.executable}
import json, os, sys
open({str(dump)!r}, "w").write(json.dumps(sys.argv[1:]))
print(json.dumps({{"status": "SUCCESS", "response": "done"}}))
"""
        )
        (self.tree / "tracked.txt").write_text("committed\n")
        self.git("commit", "-qam", "Feature", cwd=self.tree)
        return dump

    def review(self, mode="review", tool="agy"):
        return self.script(f"{tool}.sh", mode, self.tree, check=False)

    def prompt(self, dump):
        return "\n".join(json.loads(dump.read_text()))

    def test_base_rules_are_added_and_branch_rules_are_not(self):
        dump = self.prepare({".fleet/prompts/review.md": b"BASE RULES\n", ".fleet/prompts/adversarial.md": b"BASE ATTACK\n"})
        (self.tree / ".fleet/prompts").mkdir(parents=True)
        (self.tree / ".fleet/prompts/review.md").write_text("BRANCH RULES\n")
        self.git("add", "-A", cwd=self.tree)
        self.git("commit", "-qm", "weaken", cwd=self.tree)
        r = self.review()
        self.assertEqual(r.returncode, 0, r.stderr)
        text = self.prompt(dump)
        self.assertIn("BASE RULES", text)
        self.assertNotIn("BRANCH RULES", text)
        self.assertIn("Review the committed changes", text)
        self.assertIn("project rules", r.stderr)
        r = self.review("adversarial")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("BASE ATTACK", self.prompt(dump))

    def test_no_rules_in_the_base_means_only_fleets_prompt(self):
        dump = self.prepare()
        (self.tree / ".fleet/prompts").mkdir(parents=True)
        (self.tree / ".fleet/prompts/review.md").write_text("BRANCH RULES\n")
        self.git("add", "-A", cwd=self.tree)
        self.git("commit", "-qm", "branch rules", cwd=self.tree)
        r = self.review()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("BRANCH RULES", self.prompt(dump))
        self.assertIn("Review the committed changes", self.prompt(dump))
        self.assertNotIn("project rules", r.stderr)

    def test_the_untouched_template_is_no_rules(self):
        template = (ROOT / "templates/project/review.md").read_bytes()
        dump = self.prepare({".fleet/prompts/review.md": template})
        r = self.review()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("project's own rules", self.prompt(dump))
        self.assertNotIn("project rules", r.stderr)

    def test_a_rule_between_comments_is_kept(self):
        dump = self.prepare({".fleet/prompts/review.md": b"<!-- auth --> CHECK HANDLERS <!-- end -->\n<!-- note -->\r\n"})
        r = self.review()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("CHECK HANDLERS", self.prompt(dump))
        self.assertNotIn("<!-- note -->", self.prompt(dump))

    def test_unusable_rules_stop_the_run(self):
        cases = {
            "link": ({".fleet/prompts/review.md": Link("../../README")}, "regular file"),
            "binary": ({".fleet/prompts/review.md": b"ab\x00cd"}, "NUL"),
            "too large": ({".fleet/prompts/review.md": b"x" * 32769}, "32 KiB"),
            "linked directory": ({".fleet": Link("elsewhere")}, "not a directory"),
        }
        for name, (rules, reason) in cases.items():
            with self.subTest(name):
                self.setUp()
                self.prepare(rules)
                r = self.review()
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn(reason, r.stderr)

    def test_exactly_the_size_limit_is_allowed(self):
        dump = self.prepare({".fleet/prompts/review.md": b"x" * 32768})
        r = self.review()
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_git_error_stops_the_run(self):
        dump = self.prepare({".fleet/prompts/review.md": b"BASE RULES\n"})
        real = shutil.which("git")
        fake = self.bin / "git"
        fake.write_text(f'#!/bin/sh\nfor a in "$@"; do [ "$a" = ls-tree ] && exit 1; done\nexec {real} "$@"\n')
        fake.chmod(0o755)
        r = self.review()
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("Could not read", r.stderr)
        self.assertFalse(dump.exists())


if __name__ == "__main__":
    unittest.main()
