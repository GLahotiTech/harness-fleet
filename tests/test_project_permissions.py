"""Exercise the permissions, rules and edit guard that `fleet init` writes, and their removal."""

import json
import os
import shutil
import stat
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_project_setup import Base, Link, snapshot  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "templates/hooks/portable-edit-guard.sh"
RULES = ROOT / "templates/project/fleet-command.rules"
GUARD = ".fleet/hooks/portable-edit-guard.sh"
CLAUDE, CODEX, AGY = ".claude/settings.json", ".codex/hooks.json", ".agents/hooks.json"
ALLOWED = ["task", "review", "attack", "critique", "tree", "doctor", "version", "models", "quota", "handoff"]
ALLOW = [f"Bash(fleet {c} *)" for c in ALLOWED]


def load(repo, rel):
    return json.loads((repo / rel).read_text(encoding="utf-8"))


def hook_entries(repo, rel):
    data = load(repo, rel)
    return data["portable-edit-guard" if rel == AGY else "hooks"]["PreToolUse"]


class Permissions(Base):
    def made(self, name, files=None):
        return self.make_repo(name, {k: v if isinstance(v, (bytes, Link)) else v.encode() for k, v in (files or {}).items()})

    def uninstalled_tree_equals(self, repo, before):
        self.uninstall(repo)
        self.assertEqual(snapshot(repo), before)


class Written(Permissions):
    def test_init_writes_the_guard_the_entries_and_the_rules(self):
        repo = self.made("repo")
        r = self.init(repo)
        guard = repo / GUARD
        self.assertEqual(guard.read_bytes(), TEMPLATE.read_bytes())
        self.assertEqual(stat.S_IMODE(guard.stat().st_mode), 0o755)
        self.assertEqual((repo / ".codex/rules/fleet-command.rules").read_bytes(), RULES.read_bytes())
        self.assertEqual(load(repo, CLAUDE)["permissions"]["allow"], ALLOW)
        self.assertNotIn("permissions", load(repo, CODEX))
        entries = {rel: hook_entries(repo, rel) for rel in (CLAUDE, CODEX, AGY)}
        for rel, entry in entries.items():
            self.assertEqual(len(entry), 1, rel)
            self.assertIn(GUARD, entry[0]["hooks"][0]["command"])
        self.assertEqual(entries[CLAUDE][0]["matcher"], "^(Edit|Write|NotebookEdit)$")
        self.assertEqual(entries[CODEX][0]["matcher"], "^apply_patch$")
        self.assertIn("--agy", entries[AGY][0]["hooks"][0]["command"])
        self.assertEqual(sorted(ALLOWED), sorted(["task", "review", "attack", "critique", "tree", "doctor", "version", "models", "quota", "handoff"]))
        rules = "".join(line for line in RULES.read_text().splitlines() if line.startswith("prefix_rule"))
        for command in ("init", "update", "uninstall"):
            self.assertNotIn(command, rules)
        self.assertIn("trust this project in Claude Code and in Codex", r.stdout)
        self.assertIn("~/.gemini/antigravity-cli/settings.json", r.stdout)
        for command in ALLOWED:
            self.assertIn(f'"command(fleet {command})"', r.stdout)
        self.assertEqual(list(self.home.iterdir()), [], "init wrote to the home directory")

    def test_the_guard_is_executable_in_the_stage_and_after_a_lost_bit(self):
        repo = self.made("repo")
        self.init(repo)
        (repo / GUARD).chmod(0o644)
        settings = (repo / CLAUDE).read_bytes()
        r = self.init(repo)
        self.assertIn("executable", r.stdout)
        self.assertEqual(stat.S_IMODE((repo / GUARD).stat().st_mode), 0o755)
        self.assertEqual((repo / CLAUDE).read_bytes(), settings)
        again = snapshot(repo)
        self.assertIn("nothing to change", self.init(repo).stdout)
        self.assertEqual(snapshot(repo), again)

    def test_a_second_init_with_existing_settings_writes_nothing(self):
        repo = self.made("repo", {CLAUDE: '{"z": 1, "permissions": {"allow": ["Read"]}}'})
        self.init(repo)
        after = snapshot(repo)
        self.assertIn("nothing to change", self.init(repo).stdout)
        self.assertEqual(snapshot(repo), after)

    def test_entries_removed_by_hand_come_back_and_still_uninstall(self):
        repo = self.made("repo", {CODEX: "{}\n"})
        self.init(repo)
        (repo / CLAUDE).write_text('{"permissions": {"allow": ["Read"]}}\n')
        (repo / CODEX).write_text("{}\n")
        self.init(repo)
        self.assertEqual(load(repo, CLAUDE)["permissions"]["allow"], ["Read", *ALLOW])
        self.assertEqual(len(hook_entries(repo, CODEX)), 1)
        self.uninstall(repo)
        self.assertEqual(load(repo, CLAUDE), {"permissions": {"allow": ["Read"]}})
        self.assertEqual(load(repo, CODEX), {})
        self.assertFalse((repo / GUARD).exists())
        self.assertFalse((repo / ".agents").exists())


class Existing(Permissions):
    # Scenario 7
    def test_other_settings_keep_their_values_and_order(self):
        other = (
            '{"z": 1, "permissions": {"deny": ["Edit(x)"], "allow": ["Read"]}, "big": 12345678901234567890,'
            ' "exact": 1.10, "text": "caf\\u00e9 \u2603", "hooks": {"PostToolUse": [{"a": 1}],'
            ' "PreToolUse": [{"matcher": "^Bash$", "hooks": []}]}}'
        )
        repo = self.made("repo", {CLAUDE: other, CODEX: '{"hooks": {"Stop": []}, "k": [1, 2]}'})
        (repo / CLAUDE).chmod(0o600)
        self.init(repo)
        text = (repo / CLAUDE).read_text(encoding="utf-8")
        for kept in ("12345678901234567890", "1.10", "caf\u00e9 \u2603"):
            self.assertIn(kept, text)
        data = json.loads(text)
        self.assertEqual(list(data), ["z", "permissions", "big", "exact", "text", "hooks"])
        self.assertEqual(list(data["permissions"]), ["deny", "allow"])
        self.assertEqual(data["permissions"]["allow"], ["Read", *ALLOW])
        self.assertEqual(list(data["hooks"]), ["PostToolUse", "PreToolUse"])
        self.assertEqual(data["hooks"]["PreToolUse"][0], {"matcher": "^Bash$", "hooks": []})
        self.assertEqual(len(data["hooks"]["PreToolUse"]), 2)
        self.assertEqual(list(load(repo, CODEX)), ["hooks", "k"])
        self.uninstall(repo)
        self.assertEqual((repo / CLAUDE).read_text(encoding="utf-8").count("big"), 1)
        self.assertEqual(json.loads((repo / CLAUDE).read_text(encoding="utf-8")), json.loads(other))
        self.assertEqual(list(load(repo, CLAUDE)), ["z", "permissions", "big", "exact", "text", "hooks"])
        self.assertIn("12345678901234567890", (repo / CLAUDE).read_text(encoding="utf-8"))
        self.assertEqual(stat.S_IMODE((repo / CLAUDE).stat().st_mode), 0o600)
        self.assertEqual(load(repo, CODEX), {"hooks": {"Stop": []}, "k": [1, 2]})
        self.assertFalse((repo / GUARD).exists())

    def test_common_layouts_come_back_byte_for_byte(self):
        layouts = {
            "empty": b"{}",
            "empty newline": b"{}\n",
            "jq style": b'{\n  "a": [\n    1,\n    2\n  ],\n  "permissions": {\n    "allow": [\n      "Read"\n    ]\n  }\n}\n',
            "jq style no newline": b'{\n  "a": 1\n}',
        }
        for name, body in layouts.items():
            with self.subTest(name):
                repo = self.made(f"repo-{name.replace(' ', '-')}", {CLAUDE: body, CODEX: body})
                before = snapshot(repo)
                self.init(repo)
                self.uninstalled_tree_equals(repo, before)

    def test_other_formatting_keeps_values_and_order(self):
        body = '{"b":1,   "a":{"permissions":2},\n\t"permissions":{"allow":["Read"],"ask":[]}}'
        repo = self.made("repo", {CLAUDE: body})
        self.init(repo)
        self.uninstall(repo)
        self.assertEqual(list(load(repo, CLAUDE)), ["b", "a", "permissions"])
        self.assertEqual(load(repo, CLAUDE), json.loads(body))

    def test_equal_entries_and_empty_containers_survive(self):
        ours = self.made("ours")
        self.init(ours)
        entry = hook_entries(ours, CLAUDE)[0]
        repo = self.made("repo", {
            CLAUDE: json.dumps({
                "permissions": {"allow": ["Read", ALLOW[1]], "ask": []},
                "hooks": {"PreToolUse": [entry], "PostToolUse": []},
                "empty": {},
            }),
            CODEX: json.dumps({"hooks": {"PreToolUse": []}, "x": []}),
            AGY: json.dumps({"portable-edit-guard": {}}),
        })
        self.init(repo)
        data = load(repo, CLAUDE)
        self.assertEqual(data["permissions"]["allow"], ["Read", ALLOW[1], ALLOW[0], *ALLOW[2:]])
        self.assertEqual(data["hooks"]["PreToolUse"], [entry])
        r = self.uninstall(repo)
        self.assertEqual(
            load(repo, CLAUDE),
            {"permissions": {"allow": ["Read", ALLOW[1]], "ask": []}, "hooks": {"PreToolUse": [entry], "PostToolUse": []}, "empty": {}},
        )
        self.assertEqual(load(repo, CODEX), {"hooks": {"PreToolUse": []}, "x": []})
        self.assertEqual(load(repo, AGY), {"portable-edit-guard": {}})
        # The equal hook that was there before still names the guard, so the guard stays.
        self.assertTrue((repo / GUARD).is_file())
        self.assertIn(GUARD, r.stdout)
        self.assertIn(CLAUDE, r.stdout)
        # Once nothing names it, a later uninstall removes it.
        (repo / CLAUDE).write_text(json.dumps({"x": 1}))
        self.uninstall(repo)
        self.assertFalse((repo / GUARD).exists())
        self.assertEqual(load(repo, CLAUDE), {"x": 1})

    def test_a_changed_entry_keeps_the_guard_and_is_listed(self):
        repo = self.made("repo")
        self.init(repo)
        data = load(repo, CODEX)
        data["hooks"]["PreToolUse"][0]["hooks"][0]["timeout"] = 30
        (repo / CODEX).write_text(json.dumps(data))
        r = self.uninstall(repo)
        self.assertTrue((repo / GUARD).is_file())
        self.assertIn(GUARD, r.stdout)
        self.assertEqual(load(repo, CODEX), data)
        self.assertFalse((repo / CLAUDE).exists())
        self.assertFalse((repo / AGY).exists())

    def test_settings_nested_too_deeply_are_never_rewritten(self):
        # jq would replace the inner values by a marker and still succeed.
        for depth in (251, 257, 1000):
            with self.subTest(depth=depth):
                deep = ('{"a":' + "[" * depth + "]" * depth + "}").encode()
                repo = self.make_repo(f"init-{depth}", {CLAUDE: deep})
                self.assertIn("nested too deeply", self.refused("init", cwd=repo).stderr)
                repo = self.make_repo(f"uninstall-{depth}")
                self.init(repo)
                settings = json.loads((repo / CLAUDE).read_text())
                (repo / CLAUDE).write_text(json.dumps(settings)[:-1] + ', "a":' + "[" * depth + "]" * depth + "}")
                edited = (repo / CLAUDE).read_bytes()
                self.assertIn("nested too deeply", self.uninstall(repo).stdout)
                self.assertEqual((repo / CLAUDE).read_bytes(), edited)
                self.assertTrue((repo / GUARD).exists())

    def test_settings_that_cannot_be_read_stay_and_keep_the_guard(self):
        repo = self.made("repo", {CLAUDE: '{"keep": 1}'})
        self.init(repo)
        codex_entries = hook_entries(repo, CODEX)
        for broken in (b"{not json", b'{"a": 1, "a": 2}', b'{"a": NaN}', b'{"a": "\xff"}', b"{}{}"):
            with self.subTest(broken=broken):
                (repo / CODEX).write_bytes(broken)
                r = self.uninstall(repo)
                self.assertEqual((repo / CODEX).read_bytes(), broken)
                self.assertTrue((repo / GUARD).is_file())
                self.assertIn(CODEX, r.stdout)
                self.assertTrue((repo / ".fleet/installed.json").is_file())
                self.assertEqual(load(repo, CLAUDE), {"keep": 1})
                # With the file fixed, the next uninstall finishes the job.
                (repo / CODEX).write_text(json.dumps({"hooks": {"PreToolUse": codex_entries}}))
                self.uninstall(repo)
                self.assertFalse((repo / GUARD).exists())
                self.assertFalse((repo / ".fleet").exists())
                self.init(repo)

    def test_a_file_that_init_created_stays_when_it_holds_other_settings(self):
        repo = self.made("repo")
        self.init(repo)
        data = load(repo, AGY)
        data["mine"] = True
        (repo / AGY).write_text(json.dumps(data))
        self.uninstall(repo)
        self.assertEqual(load(repo, AGY), {"mine": True})
        self.assertTrue((repo / ".agents").is_dir())
        self.assertFalse((repo / CODEX).exists())


class Refused(Permissions):
    def test_refused_with_nothing_written(self):
        def put(rel, body):
            def make(repo):
                (repo / rel).parent.mkdir(parents=True, exist_ok=True)
                (repo / rel).write_bytes(body)
            return make

        def symlinked_settings(repo):
            (repo / ".codex").mkdir()
            (repo / "real.json").write_text("{}")
            (repo / CODEX).symlink_to("../real.json")

        def symlinked_dir(repo):
            (repo / "elsewhere").mkdir()
            (repo / ".codex").symlink_to("elsewhere")

        def settings_dir(repo):
            (repo / CODEX).mkdir(parents=True)

        cases = {
            "empty file": put(CODEX, b""),
            "not json": put(CODEX, b"{"),
            "two documents": put(CODEX, b"{}\n{}"),
            "array": put(CLAUDE, b"[]"),
            "duplicate key": put(AGY, b'{"a": {"b": 1, "b": 2}}'),
            "nan": put(CODEX, b'{"a": NaN}'),
            "not utf-8": put(CODEX, b'{"a": "x\xffy"}'),
            "hooks null": put(CODEX, b'{"hooks": null}'),
            "pretooluse object": put(CODEX, b'{"hooks": {"PreToolUse": {}}}'),
            "agy key list": put(AGY, b'{"portable-edit-guard": []}'),
            "permissions string": put(CLAUDE, b'{"permissions": "x"}'),
            "allow object": put(CLAUDE, b'{"permissions": {"allow": {}}}'),
            "foreign guard": put(GUARD, b"#!/bin/sh\nexit 0\n"),
            "foreign rules": put(".codex/rules/fleet-command.rules", b"# mine\n"),
            "symlinked settings": symlinked_settings,
            "symlinked directory": symlinked_dir,
            "settings is a directory": settings_dir,
        }
        for name, setup in cases.items():
            with self.subTest(name):
                repo = self.made(name.replace(" ", "-"))
                setup(repo)
                self.refused("init", cwd=repo)

    def test_a_later_refused_file_stops_the_earlier_ones_too(self):
        repo = self.made("repo", {CLAUDE: '{"ok": true}', AGY: b'{"a": 1, "a": 1}'})
        r = self.refused("init", cwd=repo)
        self.assertIn(AGY, r.stderr)
        self.assertFalse((repo / ".fleet").exists())

    def test_an_old_or_missing_jq_is_refused(self):
        fake = self.root / "oldjq"
        fake.mkdir()
        for body in ("#!/bin/sh\necho '[12345678901234567000]'\n", "#!/bin/sh\nexit 127\n"):
            with self.subTest(body=body):
                (fake / "jq").write_text(body)
                (fake / "jq").chmod(0o755)
                repo = self.made(f"repo{abs(hash(body))}")
                r = self.refused("init", cwd=repo, PATH=f"{fake}:{self.env['PATH']}")
                self.assertIn("jq 1.8.1 or newer", r.stderr)

    def test_forged_settings_records_remove_nothing_else(self):
        def forge(change):
            repo = self.made(f"forged{len(list(self.root.iterdir()))}", {CLAUDE: '{"permissions": {"allow": ["Read", "Bash(rm *)"]}}'})
            self.init(repo)
            rec = json.loads((repo / ".fleet/installed.json").read_text())
            change(rec["settings"])
            (repo / ".fleet/installed.json").write_text(json.dumps(rec))
            return repo

        bad = {
            "allow not ours": lambda s: s[CLAUDE].update(allow=["Read"]),
            "allow rm": lambda s: s[CLAUDE].update(allow=["Bash(rm *)"]),
            "container not allowed": lambda s: s[CODEX].update(created=["permissions"]),
            "container outside": lambda s: s[CLAUDE].update(created=["../x"]),
            "other file": lambda s: s.update({"README": s[CLAUDE]}),
            "extra key": lambda s: s[CLAUDE].update(extra=1),
            "bad hash": lambda s: s[CLAUDE].update(before="zz"),
            "hook string": lambda s: s[CLAUDE].update(hook="yes"),
        }
        for name, change in bad.items():
            with self.subTest(name):
                repo = forge(change)
                self.refused("uninstall", "--project", cwd=repo)
                self.refused("init", cwd=repo)
                self.assertIn("Bash(rm *)", (repo / CLAUDE).read_text())

    def test_a_record_cannot_remove_an_entry_that_is_not_ours(self):
        repo = self.made("repo")
        self.init(repo)
        data = load(repo, CLAUDE)
        data["hooks"]["PreToolUse"][0]["matcher"] = "^Bash$"
        data["permissions"]["allow"] = ["Bash(rm *)"]
        (repo / CLAUDE).write_text(json.dumps(data))
        self.uninstall(repo)
        self.assertEqual(load(repo, CLAUDE), data)


class Guard(Permissions):
    # Scenario 8
    def decide(self, guard, cwd, path):
        payload = {"cwd": str(cwd), "tool_name": "Edit", "tool_input": {"file_path": path}}
        return subprocess.run(
            [str(guard)], input=json.dumps(payload), env=self.env, capture_output=True, text=True
        ).returncode

    def test_the_guard_refuses_the_primary_checkout_and_allows_a_worktree(self):
        repo = self.made("repo", {"tracked.txt": "x\n"})
        self.init(repo)
        self.git("add", "-A", cwd=repo)
        self.git("commit", "-qm", "fleet", cwd=repo)
        tree = repo / ".trees/sample"
        self.git("worktree", "add", "-q", "-b", "task/sample", str(tree), cwd=repo)
        self.assertEqual(self.decide(repo / GUARD, repo, "tracked.txt"), 2)
        self.assertEqual(self.decide(repo / GUARD, tree, "tracked.txt"), 0)
        self.assertEqual(self.decide(tree / GUARD, tree, "tracked.txt"), 0)
        self.assertEqual(self.decide(tree / GUARD, tree, str(repo / "tracked.txt")), 2)
        self.assertEqual(self.decide(tree / GUARD, tree, ".env"), 2)

    def test_the_commands_in_the_settings_run_the_guard(self):
        repo = self.made("repo", {"tracked.txt": "x\n"})
        self.init(repo)
        command = hook_entries(repo, CODEX)[0]["hooks"][0]["command"]
        payload = json.dumps({"cwd": str(repo), "tool_name": "apply_patch", "tool_input": {"command":
            "*** Begin Patch\n*** Update File: tracked.txt\n@@\n-x\n+y\n*** End Patch"}})
        r = subprocess.run(["bash", "-c", command], cwd=repo, input=payload, env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("primary checkout", r.stderr)

    @unittest.skipUnless(shutil.which("codex"), "codex is not installed")
    def test_codex_allows_the_six_commands_and_asks_for_the_rest(self):
        repo = self.made("repo")
        self.init(repo)
        rules = repo / ".codex/rules/fleet-command.rules"

        def check(*command):
            r = subprocess.run(
                ["codex", "execpolicy", "check", "--rules", str(rules), *command],
                env={**self.env, "PATH": os.environ["PATH"]}, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            return json.loads(r.stdout.strip().splitlines()[-1])

        for command in (["review", "codex"], ["attack", "agy", "--base", "main"], ["task", "claude", "b.md"],
                        ["tree", "new", "x"], ["doctor"], ["version"]):
            self.assertEqual(check("fleet", *command).get("decision"), "allow", command)
        for command in (["update"], ["uninstall"], ["uninstall", "--project"], ["init"], ["help"]):
            self.assertEqual(check("fleet", *command)["matchedRules"], [], command)


if __name__ == "__main__":
    unittest.main()
