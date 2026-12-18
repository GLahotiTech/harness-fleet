"""Exercise the edit guard hook in each CLI's format against temp Git repositories."""

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parents[1] / "templates/hooks/portable-edit-guard.sh"
FORMATS = ("claude", "codex", "agy")


def payload(fmt, cwd, target):
    if fmt == "claude":
        return {"cwd": str(cwd), "tool_name": "Edit", "tool_input": {"file_path": target}}
    if fmt == "codex":
        patch = f"*** Begin Patch\n*** Add File: {target}\n+x\n*** End Patch"
        return {"cwd": str(cwd), "tool_name": "apply_patch", "tool_input": {"command": patch}}
    return {"cwd": str(cwd), "toolCall": {"name": "write_file", "args": {"Path": target}}}


class GuardCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="guard-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "main repo"
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.root / "home"),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
            "GIT_AUTHOR_NAME": "Fixture",
            "GIT_AUTHOR_EMAIL": "fixture@example.com",
            "GIT_COMMITTER_NAME": "Fixture",
            "GIT_COMMITTER_EMAIL": "fixture@example.com",
        }
        self.repo.mkdir()
        self.git("init", "-qb", "trunk")
        self.guard = self.repo / ".claude/hooks/portable-edit-guard.sh"
        self.guard.parent.mkdir(parents=True)
        shutil.copy2(TEMPLATE, self.guard)
        (self.repo / "tracked.txt").write_text("base\n")
        self.git("add", ".")
        self.git("commit", "-qm", "init")
        (self.repo / ".git/info/exclude").write_text("/.trees/\n")
        self.git("worktree", "add", "-q", "-b", "task/wt", str(self.repo / ".trees/wt"))
        self.wt = self.repo / ".trees/wt"
        self.outside = self.root / "outside"
        self.outside.mkdir()

    def git(self, *args, cwd=None):
        result = subprocess.run(
            ["git", *args], cwd=cwd or self.repo, env=self.env, capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def run_guard(self, data, *args, env=None, guard=None):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        return subprocess.run(
            [str(guard or self.guard), *args], input=data, env=env or self.env,
            capture_output=True,
        )

    def verdict(self, result, agy):
        """Return "allow" or "deny" after checking the output contract."""
        out, err = result.stdout.decode(), result.stderr.decode()
        if agy:
            self.assertEqual((result.returncode, err), (0, ""))
            reply = json.loads(out)
            if reply == {}:
                return "allow"
            self.assertEqual(set(reply), {"decision", "reason"})
            self.assertEqual(reply["decision"], "deny")
            self.assertRegex(reply["reason"], r"^Blocked: [^\n]+$")
            return "deny"
        if result.returncode == 0:
            self.assertEqual((out, err), ("", ""))
            return "allow"
        self.assertEqual(result.returncode, 2)
        self.assertEqual(out, "")
        self.assertRegex(err, r"^Blocked: [^\n]+\n$")
        return "deny"

    def decide(self, fmt, cwd, target, **kwargs):
        args = ("--agy",) if fmt == "agy" else ()
        return self.verdict(self.run_guard(payload(fmt, cwd, target), *args, **kwargs), fmt == "agy")

    def expect(self, want, cwd, targets, formats=FORMATS):
        for target in targets:
            for fmt in formats:
                with self.subTest(fmt=fmt, target=target):
                    self.assertEqual(self.decide(fmt, cwd, target), want)


class Targets(GuardCase):
    def test_edits_inside_a_linked_worktree_are_allowed(self):  # scenario 1
        (self.wt / "sub dir").mkdir()
        (self.wt / "outlink").symlink_to(self.outside, target_is_directory=True)
        sibling = Path(f"{self.repo}-two")
        sibling.mkdir()
        targets = [
            "new.txt", "tracked.txt", "sub dir/new file.txt", "a*b.txt", "[x].txt", "-dash.txt",
            "new/deeper/file.txt", "./new.txt", "outlink/file.txt",
            str(self.wt / "abs.txt"), str(self.wt / "sub dir/abs file.txt"),
            str(self.outside / "elsewhere.txt"), str(sibling / "x.txt"),
        ]
        self.expect("allow", self.wt, targets)
        self.expect("allow", self.wt / "sub dir", ["x.txt", "../y.txt"])

    def test_edits_in_the_primary_checkout_are_refused(self):  # scenario 2
        alias = self.root / "alias"
        alias.symlink_to(self.repo, target_is_directory=True)
        (self.wt / "ok.txt").write_text("x")
        (self.wt / "to_primary").symlink_to(self.repo / "tracked.txt")
        (self.wt / "to_primary_dir").symlink_to(self.repo, target_is_directory=True)
        (self.wt / "to_new_file").symlink_to(self.repo / "not-yet.txt")
        # With the trailing newline cut off, this link would point at an allowed file.
        (self.wt / "newline").symlink_to(f"{self.wt}/ok.txt\n")
        targets = [
            "../../tracked.txt", str(self.repo / "tracked.txt"), "to_primary", "to_primary_dir/x",
            "to_new_file", "newline", str(alias / "tracked.txt"), str(alias / "new.txt"),
            str(self.repo / ".git/config"), str(self.repo / ".claude/hooks/x.sh"), str(self.repo),
            str(self.repo / ".trees"), str(self.repo / ".trees/x.txt"), "sub/../../../x.txt",
        ]
        self.expect("deny", self.wt, targets)
        self.expect("deny", self.repo, ["new.txt", "tracked.txt", "../main repo/x.txt"])
        self.expect("deny", alias, ["x.txt"])

    def test_the_guard_works_through_a_symlinked_checkout_path(self):
        alias = self.root / "alias"
        alias.symlink_to(self.repo, target_is_directory=True)
        gitfile = self.wt / ".git"
        gitfile.write_text(gitfile.read_text().replace(str(self.repo), str(alias)))
        self.expect("allow", alias / ".trees/wt", ["new.txt"])
        self.expect("deny", alias / ".trees/wt", [str(alias / "tracked.txt")])
        copy = self.wt / ".claude/hooks/portable-edit-guard.sh"
        self.assertEqual(self.decide("claude", self.wt, "new.txt", guard=copy), "allow")
        self.assertEqual(self.decide("claude", self.wt, "../../x.txt", guard=copy), "deny")

    def test_secret_paths_are_refused_everywhere(self):  # scenario 3
        (self.outside / ".env").write_text("x")
        (self.wt / "harmless").symlink_to(self.outside / ".env")
        (self.wt / "harmless_dir").symlink_to(self.outside, target_is_directory=True)
        (self.outside / "secrets").mkdir()
        (self.wt / "indirect").symlink_to(self.outside / "secrets", target_is_directory=True)
        targets = [
            ".env", ".env.local", "a.env", "k.key", "k.pem", "k.p12", "k.pfx", ".npmrc", ".pypirc",
            "id_rsa", "id_ed25519.pub", "secrets/x", "sub/secrets-old/x", "credentials.json",
            "a/credentials/x", "harmless", "harmless_dir/.env", "indirect/x.txt",
            str(self.outside / ".env"), str(self.outside / "secrets/x"), "newdir/.env",
        ]
        self.expect("deny", self.wt, targets)

    def test_other_tools_and_fields(self):
        for tool, field in (("Write", "file_path"), ("NotebookEdit", "notebook_path")):
            for target, want in (("a.ipynb", "allow"), ("../../a.ipynb", "deny")):
                data = {"cwd": str(self.wt), "tool_name": tool, "tool_input": {field: target}}
                self.assertEqual(self.verdict(self.run_guard(data), False), want)
        data = {"cwd": str(self.wt), "toolCall": {"name": "edit_file", "args": {"Path": "a"}}}
        self.assertEqual(self.verdict(self.run_guard(data, "--agy"), True), "allow")

    def test_the_environment_cannot_point_git_elsewhere(self):
        env = dict(self.env, GIT_DIR=str(self.outside), GIT_WORK_TREE=str(self.outside),
                   GIT_COMMON_DIR=str(self.outside), GIT_INDEX_FILE=str(self.outside / "i"))
        data = payload("claude", self.wt, "new.txt")
        self.assertEqual(self.verdict(self.run_guard(data, env=env), False), "allow")
        data = payload("claude", self.wt, "../../tracked.txt")
        self.assertEqual(self.verdict(self.run_guard(data, env=env), False), "deny")


class Notes(GuardCase):
    def setUp(self):
        super().setUp()
        self.trees = self.repo / ".trees"
        (self.trees / "briefs/sub").mkdir(parents=True)

    def test_ignored_markdown_notes_are_allowed(self):  # scenario 4
        self.expect("allow", self.repo, [
            ".trees/progress.md", ".trees/briefs/plan.md", ".trees/briefs/sub/x.md",
            str(self.trees / "briefs/new dir/x.md"),
        ])

    def test_cases_refused_today_stay_refused(self):
        (self.trees / "tracked.md").write_text("x")
        self.git("add", "-f", ".trees/tracked.md")
        (self.trees / "link.md").symlink_to(self.repo / "tracked.txt")
        (self.trees / "out.md").symlink_to(self.outside / "o.md")
        (self.trees / "other").mkdir()
        self.git("init", "-q", str(self.trees / "briefs/nested"))
        self.expect("deny", self.repo, [
            ".trees/notes.txt", ".trees/briefs/x.sh", ".trees/other/x.md", ".trees/briefs/.env.md",
            ".trees/tracked.md", ".trees/link.md", ".trees/out.md", ".trees/briefs/nested/x.md",
            ".trees/briefs/a*.md", ".trees/briefs/[a].md", ".trees",
        ])

    def test_a_symlinked_briefs_or_trees_is_refused(self):
        (self.repo / "real").mkdir()
        (self.trees / "briefs/sub").rmdir()
        (self.trees / "briefs").rmdir()
        (self.trees / "briefs").symlink_to(self.repo / "real", target_is_directory=True)
        self.expect("deny", self.repo, [".trees/briefs/x.md"])
        (self.trees / "briefs").unlink()
        (self.trees / "briefs").mkdir()
        self.expect("allow", self.repo, [".trees/briefs/x.md"])
        self.wt.rename(self.repo / "moved")
        self.trees.rename(self.repo / "moved2")
        self.trees.symlink_to(self.repo / "moved2", target_is_directory=True)
        self.expect("deny", self.repo, [".trees/notes.md"])

    def test_unignored_notes_are_refused(self):
        (self.repo / ".git/info/exclude").write_text("")
        self.expect("deny", self.repo, [".trees/x.md", ".trees/briefs/x.md"])

    def test_briefs_that_is_a_worktree_follows_the_worktree_rules(self):
        shutil.rmtree(self.trees / "briefs")
        self.git("worktree", "add", "-q", "-b", "task/briefs", str(self.trees / "briefs"))
        self.expect("allow", self.repo, [".trees/briefs/x.txt", ".trees/briefs/x.md"])
        self.expect("deny", self.repo, [".trees/briefs/.env"])
        other = self.root / "other repo"
        other.mkdir()
        self.git("init", "-qb", "trunk", cwd=other)
        (other / "f").write_text("x")
        self.git("add", ".", cwd=other)
        self.git("commit", "-qm", "init", cwd=other)
        self.git("worktree", "remove", "--force", str(self.trees / "briefs"))
        self.git("worktree", "add", "-q", "-b", "b", str(self.trees / "briefs"), cwd=other)
        self.expect("deny", self.repo, [".trees/briefs/x.md", ".trees/briefs/x.txt"])


class Patches(GuardCase):
    def run_patch(self, patch, cwd=None):
        data = {"cwd": str(cwd or self.wt), "tool_name": "apply_patch", "tool_input": {"command": patch}}
        return self.verdict(self.run_guard(data), False)

    def test_every_path_in_a_patch_is_checked(self):  # scenario 5
        def wrap(*body):
            return "\n".join(["*** Begin Patch", *body, "*** End Patch"])

        ok = wrap("*** Add File: a.txt", "+x", "*** Update File: b.txt", "*** Move to: c.txt",
                  "@@ def f():", " \tkeep", "-\told", "+\tnew", "@@", "*** End of File",
                  "*** Delete File: d.txt")
        self.assertEqual(self.run_patch(ok), "allow")
        self.assertEqual(self.run_patch("  " + ok + "\n\n"), "allow")
        self.assertEqual(self.run_patch(ok.replace("\n", "\r\n")), "allow")
        self.assertEqual(self.run_patch(wrap("*** Add File: dir with space/a b.txt", "+x")), "allow")
        bad = "../../tracked.txt"
        cases = {
            "add": wrap("*** Add File: a.txt", "+x", f"*** Add File: {bad}", "+x"),
            "update": wrap("*** Add File: a.txt", "+x", f"*** Update File: {bad}", "@@", "-a", "+b"),
            "update first": wrap(f"*** Update File: {bad}", "@@", "-a", "+b", "*** Add File: a", "+x"),
            "delete": wrap("*** Add File: a.txt", "+x", f"*** Delete File: {bad}"),
            "move to": wrap("*** Update File: a.txt", f"*** Move to: {bad}", "@@", "-a", "+b"),
            "move from": wrap(f"*** Update File: {bad}", "*** Move to: ok.txt", "@@", "-a", "+b"),
            "secret": wrap("*** Add File: a.txt", "+x", "*** Add File: .env", "+x"),
            "unknown op": wrap("*** Add File: a.txt", "+x", "*** Frobnicate File: b.txt",
                               "+x", "*** Add File: c.txt", "+x"),
            "unknown op after delete": wrap("*** Delete File: a.txt", "*** Frobnicate File: b"),
            "bare line": wrap("*** Add File: a.txt", "x"),
            "line before header": wrap("+x", "*** Add File: a.txt", "+x"),
            "move not first": wrap("*** Update File: a.txt", "@@", "*** Move to: b.txt"),
            "bad update line": wrap("*** Update File: a.txt", "oops"),
            "empty": wrap(),
            "no end": "*** Begin Patch\n*** Add File: a.txt\n+x",
            "no begin": "*** Add File: a.txt\n+x\n*** End Patch",
            "tab in path": wrap("*** Add File: a\tb.txt", "+x"),
            "nbsp in path": wrap("*** Add File: a\u00a0b.txt", "+x"),
            "blank path": wrap("*** Add File:  ", "+x"),
            "home": wrap("*** Add File: ~/x", "+x"),
            "control": wrap("*** Add File: a\x01b", "+x"),
        }
        for name, patch in cases.items():
            with self.subTest(name):
                self.assertEqual(self.run_patch(patch), "deny")

    def test_patch_field_must_be_text(self):
        for command in (None, 5, ["x"], {"a": 1}):
            data = {"cwd": str(self.wt), "tool_name": "apply_patch", "tool_input": {"command": command}}
            self.assertEqual(self.verdict(self.run_guard(data), False), "deny")


class Layouts(GuardCase):
    def test_directories_that_are_not_this_repositorys_worktrees_are_refused(self):  # scenario 6
        trees = self.repo / ".trees"
        (trees / "plain").mkdir()
        (trees / "plain/x.txt").write_text("x")
        (trees / "linked").mkdir()
        (trees / "linked/.git").symlink_to(self.wt / ".git")
        (trees / "dirgit").mkdir()
        (trees / "dirgit/.git").mkdir()
        other = self.root / "other repo"
        other.mkdir()
        self.git("init", "-qb", "trunk", cwd=other)
        (other / "f").write_text("x")
        self.git("add", ".", cwd=other)
        self.git("commit", "-qm", "init", cwd=other)
        self.git("worktree", "add", "-q", "-b", "b", str(trees / "foreign"), cwd=other)
        (trees / "link_wt").symlink_to(self.wt, target_is_directory=True)
        self.git("init", "-q", str(trees / "nested"))
        for name in ("plain", "linked", "dirgit", "foreign", "link_wt", "nested", "missing"):
            self.expect("deny", self.repo, [f".trees/{name}/x.txt"])
        self.expect("allow", self.repo, [".trees/wt/x.txt"])
        self.expect("deny", trees / "foreign", ["x.txt"])

    def test_a_guard_outside_a_repository_refuses(self):
        loose = self.root / "loose/.claude/hooks"
        loose.mkdir(parents=True)
        copy = loose / "portable-edit-guard.sh"
        shutil.copy2(TEMPLATE, copy)
        self.assertEqual(self.decide("claude", self.wt, "new.txt", guard=copy), "deny")

    def test_a_guard_in_the_wrong_place_refuses(self):
        deep = self.repo / "a/b/c"
        deep.mkdir(parents=True)
        copy = deep / "portable-edit-guard.sh"
        shutil.copy2(TEMPLATE, copy)
        self.assertEqual(self.decide("claude", self.wt, "new.txt", guard=copy), "deny")


class Requests(GuardCase):
    def good(self):
        return payload("claude", self.wt, "new.txt")

    def check_raw(self, data, agy=False):
        args = ("--agy",) if agy else ()
        self.assertEqual(self.verdict(self.run_guard(data, *args), agy), "deny", data)

    def test_malformed_requests_are_refused(self):  # scenario 7
        good = json.dumps(self.good())
        raws = [
            b"", b"not json", b"[]", b"null", b'"x"', b"{}", good.encode() + b"{}",
            good.encode() + b" " + good.encode(), good.encode() + b"x", b"\xff\xfe",
        ]
        for raw in raws:
            with self.subTest(raw=raw):
                self.check_raw(raw)
                self.check_raw(raw, agy=True)

    def test_bad_fields_are_refused(self):
        wt = str(self.wt)
        edit = lambda **kw: {"cwd": wt, "tool_name": "Edit", "tool_input": {"file_path": "a"}} | kw
        cases = [
            edit(cwd="relative"), edit(cwd=""), edit(cwd=None), edit(cwd=5), edit(cwd=wt + "\x01"),
            edit(cwd=wt + "\n"), edit(cwd="\ufffd" + wt),
            edit(tool_name="Bash"), edit(tool_name="edit"), edit(tool_name=None), edit(tool_name=["Edit"]),
            edit(tool_input=None), edit(tool_input=[]), edit(tool_input={}),
            edit(tool_input={"file_path": None}), edit(tool_input={"file_path": 5}),
            edit(tool_input={"file_path": ""}), edit(tool_input={"file_path": " "}),
            edit(tool_input={"file_path": ["a"]}), edit(tool_input={"notebook_path": "a"}),
            edit(tool_input={"file_path": "a\nb"}), edit(tool_input={"file_path": "a\x00b"}),
            edit(tool_input={"file_path": "a\tb"}), edit(tool_input={"file_path": "a\x1bb"}),
            edit(tool_input={"file_path": "a\x7fb"}), edit(tool_input={"file_path": "a\u0085b"}),
            edit(tool_input={"file_path": "a\ufffdb"}), edit(tool_input={"file_path": "a\n"}),
            edit(tool_input={"file_path": "~"}), edit(tool_input={"file_path": "~/x"}),
            edit(tool_input={"file_path": "~root/x"}), edit(tool_input={"file_path": "/proc/self/x"}),
            edit(tool_input={"file_path": "/proc"}), edit(tool_input={"file_path": "/dev/fd/1"}),
            edit(tool_input={"file_path": "/dev/stdin"}), edit(tool_input={"file_path": "/dev/fd"}),
            edit(tool_input={"file_path": "../" * 12 + "proc/self/environ"}),
            {"tool_name": "Edit", "tool_input": {"file_path": "a"}},
            {"cwd": wt, "tool_input": {"file_path": "a"}},
            {"cwd": wt, "toolCall": {"name": "write_file", "args": {"Path": "a"}}},
        ]
        for case in cases:
            with self.subTest(case=case):
                self.check_raw(case)
        agy = lambda **kw: {"cwd": wt, "toolCall": {"name": "write_file", "args": {"Path": "a"}}} | kw
        cases = [
            agy(toolCall=None), agy(toolCall={}), agy(toolCall={"name": "run_command", "args": {"Path": "a"}}),
            agy(toolCall={"name": "write_file", "args": None}),
            agy(toolCall={"name": "write_file", "args": {}}),
            agy(toolCall={"name": "write_file", "args": {"Path": 5}}),
            agy(toolCall={"name": "write_file", "args": {"Path": "~/x"}}),
            agy(toolCall={"name": "write_file", "args": {"Path": "a\x01"}}),
            agy(toolCall={"name": "write_file", "args": {"Path": "/proc/self/mem"}}),
            {"cwd": wt, "tool_name": "Edit", "tool_input": {"file_path": "a"}},
        ]
        for case in cases:
            with self.subTest(case=case):
                self.check_raw(case, agy=True)

    def test_invalid_utf8_is_refused(self):
        good = json.dumps(self.good(), ensure_ascii=False).encode()
        for raw in (good.replace(b"new.txt", b"n\xffw.txt"), good.replace(b"new.txt", b"n\xc3.txt"),
                    good.replace(str(self.wt).encode(), str(self.wt).encode() + b"\xfe")):
            self.check_raw(raw)

    def test_arguments(self):
        good = self.good()
        for args in (["--agy", "x"], ["x"], ["--other"], [""], ["--agy", "--agy"], ["-h"]):
            with self.subTest(args=args):
                result = self.run_guard(good, *args)
                self.assertNotEqual(self.verdict(result, "--agy" in args), "allow")
        self.assertEqual(self.verdict(self.run_guard(good, "--agy"), True) , "deny")  # claude shape
        agy = payload("agy", self.wt, "new.txt")
        self.assertEqual(self.verdict(self.run_guard(agy, "--agy"), True), "allow")
        self.assertEqual(self.verdict(self.run_guard(good), False), "allow")

    def test_duplicate_keys_use_the_last_value(self):
        raw = b'{"cwd": "' + str(self.wt).encode() + b'", "tool_name": "Edit", ' \
              b'"tool_input": {"file_path": "new.txt", "file_path": "../../tracked.txt"}}'
        self.check_raw(raw)


class FailingTools(GuardCase):
    def tools(self, **replace):
        """A PATH holding only env, bash, jq, git and realpath; replace one with a script or None to omit it."""
        bindir = Path(tempfile.mkdtemp(dir=self.root))
        for name in ("jq", "git", "realpath", "env", "bash"):
            real = shutil.which(name)
            body = replace.get(name, real)
            if body is None:
                continue
            link = bindir / name
            if body is real:
                link.symlink_to(real)
            else:
                link.write_text(f"#!/bin/sh\n{body}\n")
                link.chmod(0o755)
        return dict(self.env, PATH=str(bindir))

    def test_the_reference_setup_allows(self):
        self.assertEqual(self.decide("claude", self.wt, "new.txt", env=self.tools()), "allow")

    def test_a_failing_or_missing_tool_refuses_with_one_line(self):  # scenario 8
        wt = str(self.wt)
        real = {name: shutil.which(name) for name in ("jq", "git", "realpath")}
        faking = {
            # Looks like a good answer but ends with a failure status.
            "jq": f"printf '%s\\n' '{wt}' new.txt; exit 3",
            "jq-fail": "exit 1",
            "git": "exit 1",
            "git-lies": f"printf '%s\\n' '{self.repo}/.git'; exit 1",
            "realpath": "exit 1",
            "realpath-lies": f"printf '%s\\0' '{wt}/new.txt'; exit 1",
            "realpath-short": "exit 0",
            "realpath-junk": "printf 'relative\\0'",
        }
        for name, body in faking.items():
            tool = name.split("-")[0]
            for fmt in FORMATS:
                with self.subTest(tool=name, fmt=fmt):
                    env = self.tools(**{tool: body})
                    self.assertEqual(self.decide(fmt, self.wt, "new.txt", env=env), "deny")
        for tool in real:
            for fmt in FORMATS:
                with self.subTest(missing=tool, fmt=fmt):
                    env = self.tools(**{tool: None})
                    self.assertEqual(self.decide(fmt, self.wt, "new.txt", env=env), "deny")

    def test_a_failing_git_check_ignore_refuses_a_note(self):
        env = self.tools(git='case "$*" in *check-ignore*) exit 0 ;; esac; exec ' + shutil.which("git") + ' "$@"')
        self.assertEqual(self.decide("claude", self.repo, ".trees/x.md", env=env), "allow")
        env = self.tools(git='case "$*" in *check-ignore*) exit 1 ;; esac; exec ' + shutil.which("git") + ' "$@"')
        self.assertEqual(self.decide("claude", self.repo, ".trees/x.md", env=env), "deny")

    def test_noisy_tools_leave_one_line(self):
        env = self.tools(git='echo noise >&2; exec ' + shutil.which("git") + ' "$@"',
                         jq='echo noise >&2; exec ' + shutil.which("jq") + ' "$@"',
                         realpath='echo noise >&2; exec ' + shutil.which("realpath") + ' "$@"')
        self.assertEqual(self.decide("claude", self.wt, "new.txt", env=env), "allow")
        self.assertEqual(self.decide("claude", self.wt, "../../x", env=env), "deny")


if __name__ == "__main__":
    unittest.main()
