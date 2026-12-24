"""Saved steps and fleet handoff, with fake CLIs and a fake bwrap.

Scenario 9: a run refused for quota or login is handed to another CLI with the same brief, base, goal,
tier and effort; a read-only task stays read-only; two runs at once keep their own steps.
Scenario 10 (the steps part): fleet uninstall --project removes the steps of all worktrees.
"""

import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_setup  # noqa: E402  (imported as a module so that its tests are not collected twice)

# The fake box waits while FAKE_WAIT names a file that does not exist yet.
FAKE_BWRAP = r"""#!/bin/bash
trap 'sleep 0.3; : >"$FAKE_LOG/stopped"; exit 143' TERM
grep SigIgn /proc/$$/status >"$FAKE_LOG/ignored"
: >"$FAKE_LOG/started"
printf '%s\n' "$@" >"$FAKE_LOG/args"
cat >"$FAKE_LOG/stdin"
while [[ -n ${FAKE_WAIT-} && ! -e $FAKE_WAIT ]]; do sleep 0.05; done
case " $* " in
    *" exec "*) printf '%s\n' '{"type":"turn.started"}' \
        '{"type":"item.completed","item":{"type":"agent_message","text":"done"}}' '{"type":"turn.completed"}' ;;
    *" --mode "*) printf '%s\n' '{"status":"SUCCESS","response":"done"}' ;;
    *) printf '%s\n' '{"type":"result","subtype":"success","is_error":false,"result":"done"}' ;;
esac
"""
FAKE_GATE = '#!/bin/sh\n[ -z "$FAKE_QUOTA_LOW" ] || exit 3\nexit 0\n'


class Handoff(unittest.TestCase):
    setUp_repo = test_setup.PortableSetup.setUp
    run_command = test_setup.PortableSetup.run_command
    git = test_setup.PortableSetup.git
    script = test_setup.PortableSetup.script
    create_worktree = test_setup.PortableSetup.create_worktree
    fake_workers = test_setup.PortableSetup.fake_workers
    object_format = "sha1"

    def setUp(self):
        self.setUp_repo()
        scratch = tempfile.TemporaryDirectory(prefix="handoff-")
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)
        self.env["TMPDIR"] = str(self.scratch)
        self.env["WORKER_QUOTA_MIN"] = "3"
        self.fake_workers()
        (self.bin / "bwrap").write_text(FAKE_BWRAP)
        (self.bin / "bwrap").chmod(0o755)
        gate = self.setup / "scripts/worker_quota.sh"
        gate.write_text(FAKE_GATE)
        gate.chmod(0o755)
        self.counter = 0
        self.create_worktree()
        self.brief = self.scratch / "brief.md"
        self.brief.write_text("Do the thing.\nTwice.\n")
        (self.tree / "other.txt").write_text("new\n")
        self.git("add", "-A", cwd=self.tree)
        self.git("commit", "-qm", "Change", cwd=self.tree)

    def run_in(self, argv, cwd, **env):
        self.counter += 1
        log = self.scratch / f"log{self.counter}"
        log.mkdir()
        result = subprocess.run(
            argv, cwd=cwd, env=self.env | {"FAKE_LOG": str(log)} | env, text=True, capture_output=True,
        )
        return result, {path.name: path.read_text() for path in log.iterdir()}

    def launch(self, cli, mode, *args, **env):
        return self.run_in([self.setup / "scripts" / f"{cli}.sh", mode, self.tree, *map(str, args)], self.repo, **env)

    def handoff(self, *args, cwd=None, **env):
        return self.run_in([self.setup / "bin/fleet", "handoff", *args], cwd or self.tree, **env)

    def step_dir(self, cwd=None):
        return Path(self.git("rev-parse", "--absolute-git-dir", cwd=cwd or self.tree)) / "fleet-handoff"

    def step(self, cli, cwd=None):
        return json.loads((self.step_dir(cwd) / f"{cli}.json").read_text())

    def argv(self, got, flag):
        argv = got["args"].splitlines()
        return argv[argv.index(flag) + 1]

    # Saving
    def test_a_run_saves_its_step_privately_and_records_how_it_ended(self):
        result, _ = self.launch("claude", "review", "--goal", "check it", "--effort", "high")
        self.assertEqual(result.returncode, 0, result.stderr)
        directory = self.step_dir()
        self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((directory / "claude.json").stat().st_mode), 0o600)
        step = self.step("claude")
        self.assertEqual(
            {key: step[key] for key in ("cli", "mode", "read_only", "goal", "tier", "effort", "effort_chosen", "strict")},
            {"cli": "claude", "mode": "review", "read_only": True, "goal": "check it", "tier": "general",
             "effort": "high", "effort_chosen": True, "strict": False},
        )
        self.assertEqual(step["base"], self.git("rev-parse", "main"))
        self.assertEqual(step["head"], self.git("rev-parse", "HEAD", cwd=self.tree))
        self.assertEqual(step["end"], {"how": "finished", "reason": ""})
        text = (directory / "claude.json").read_text()
        for secret in ("fixture", str(self.home)):
            self.assertNotIn(secret, text)

    def test_a_failed_run_is_recorded_as_failed(self):
        (self.bin / "bwrap").write_text("#!/bin/sh\ncat >/dev/null\necho nothing\n")
        result, _ = self.launch("claude", "review")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.step("claude")["end"]["how"], "failed")

    def test_the_effort_is_chosen_only_by_an_option_or_variable(self):
        self.launch("claude", "review")
        self.assertFalse(self.step("claude")["effort_chosen"])
        self.launch("claude", "review", CLAUDE_EFFORT="low")
        self.assertTrue(self.step("claude")["effort_chosen"])

    def test_options_that_are_not_valid_save_nothing(self):
        result, _ = self.launch("claude", "review", "--tier", "nope")
        self.assertEqual(result.returncode, 2)
        self.assertFalse(self.step_dir().exists())

    def test_two_runs_at_once_keep_their_own_steps_and_results(self):
        gate = self.scratch / "release"
        self.counter += 1
        log = self.scratch / "slow"
        log.mkdir()
        slow = subprocess.Popen(
            [self.setup / "scripts/claude.sh", "review", self.tree, "--goal", "first"],
            cwd=self.repo, env=self.env | {"FAKE_LOG": str(log), "FAKE_WAIT": str(gate)},
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        for _ in range(100):
            if (log / "started").exists():
                break
            time.sleep(0.1)
        result, _ = self.launch("claude", "review", "--goal", "second")
        self.assertEqual(result.returncode, 0, result.stderr)
        gate.write_text("")
        slow.communicate(timeout=30)
        step = self.step("claude")
        self.assertEqual(step["goal"], "second")
        self.assertEqual(step["end"]["how"], "finished")
        result, _ = self.launch("codex", "review", "--goal", "other cli", FAKE_QUOTA_LOW="1")
        self.assertEqual((self.step("codex")["goal"], self.step("claude")["goal"]), ("other cli", "second"))

    def stop_after_start(self, argv, number):
        """Start a run whose box never ends, signal it, and return the process and its log."""
        self.counter += 1
        log = self.scratch / f"sig{self.counter}"
        log.mkdir()
        proc = subprocess.Popen(
            argv, cwd=self.tree, env=self.env | {"FAKE_LOG": str(log), "FAKE_WAIT": str(self.scratch / "never")},
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
        )
        self.addCleanup(proc.kill)
        for _ in range(100):
            if (log / "started").exists():
                break
            time.sleep(0.1)
        proc.send_signal(number)
        proc.communicate(timeout=30)
        return proc, log

    def test_a_signal_stops_the_run_and_is_recorded(self):
        for number, code in ((signal.SIGTERM, 143), (signal.SIGINT, 130)):
            with self.subTest(signal=number):
                proc, log = self.stop_after_start([self.setup / "scripts/claude.sh", "review", self.tree], number)
                self.assertEqual(proc.returncode, code)
                self.assertTrue((log / "stopped").exists(), "the launcher left before its box")
                self.assertEqual(self.step("claude")["end"], {"how": "signal", "reason": ""})
                # The worker and its tests must not inherit an ignored SIGINT (bit 1).
                self.assertEqual(int((log / "ignored").read_text().split()[1], 16) & 2, 0)

    def test_a_signal_to_the_handoff_stops_the_run_it_started(self):
        self.launch("claude", "task", self.brief, "--read-only", FAKE_QUOTA_LOW="1")
        proc, log = self.stop_after_start([self.setup / "bin/fleet", "handoff", "codex"], signal.SIGTERM)
        self.assertEqual(proc.returncode, 143)
        self.assertTrue((log / "stopped").exists())
        self.assertEqual(self.step("codex")["end"], {"how": "signal", "reason": ""})
        self.assertEqual([path.name for path in self.scratch.glob("tmp.*")], [])

    # Handoff
    def test_a_review_refused_for_quota_runs_on_another_cli_with_the_same_base_and_goal(self):
        result, _ = self.launch("claude", "review", "--goal", "check auth", "--tier", "expert", FAKE_QUOTA_LOW="1")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.step("claude")["end"], {"how": "refused", "reason": "quota"})
        result, got = self.handoff("codex")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("refused: the quota was too low", result.stdout)
        self.assertIn("tier expert", result.stderr)
        self.assertIn("check auth", got["stdin"] + got["args"])
        self.assertIn(self.step("claude")["base"], got["stdin"] + got["args"])
        self.assertEqual(self.step("codex")["goal"], "check auth")
        self.assertEqual(self.step("codex")["base"], self.step("claude")["base"])

    def test_the_handed_off_run_saves_its_own_step_and_can_be_handed_on(self):
        self.launch("claude", "review", FAKE_QUOTA_LOW="1")
        self.assertEqual(self.handoff("codex")[0].returncode, 0)
        result, _ = self.handoff("agy")
        self.assertIn("step of codex", result.stdout)
        self.assertEqual(self.step("agy")["cli"], "agy")

    def test_a_read_only_task_refused_for_login_stays_read_only(self):
        (self.home / ".claude/.credentials.json").unlink()
        result, _ = self.launch("claude", "task", self.brief, "--read-only")
        self.assertIn("not logged in", result.stderr)
        self.assertEqual(self.step("claude")["end"], {"how": "refused", "reason": "login"})
        result, got = self.handoff("agy")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("login was missing", result.stdout)
        self.assertTrue(self.step("agy")["read_only"])
        self.assertIn("Do the thing.\nTwice.\n", got["stdin"] + got["args"])

    def test_a_critique_is_handed_on_with_its_plan(self):
        self.launch("claude", "critique", self.brief, FAKE_QUOTA_LOW="1")
        result, got = self.handoff("codex")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("The plan:\nDo the thing.\nTwice.", got["stdin"] + got["args"])
        self.assertEqual(self.step("codex")["mode"], "critique")

    def test_a_refused_run_ignores_variables_of_the_caller(self):
        keep = self.scratch / "keep"
        keep.mkdir()
        (keep / "file").write_text("mine\n")
        for cli in ("claude", "codex", "agy"):
            with self.subTest(cli=cli):
                result, _ = self.launch(cli, "review", run=str(keep), **{f"{cli.upper()}_BIN": "/nonexistent"})
                self.assertEqual(result.returncode, 2)
                self.assertTrue((keep / "file").exists())

    def test_an_entry_task_is_handed_to_agy_at_the_entry_tier(self):
        self.launch("claude", "task", self.brief, "--tier", "entry", FAKE_QUOTA_LOW="1")
        result, _ = self.handoff("agy")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("tier entry", result.stderr)
        self.assertEqual(self.step("agy")["tier"], "entry")

    def test_the_saved_brief_is_used_when_the_file_changed_or_is_gone(self):
        self.launch("claude", "task", self.brief, "--read-only", FAKE_QUOTA_LOW="1")
        self.brief.write_text("Something else.\n")
        result, got = self.handoff("codex")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Do the thing.", got["stdin"] + got["args"])
        self.assertNotIn("Something else", got["stdin"] + got["args"])

    def test_the_saved_base_commit_is_used_after_the_branch_moved(self):
        base = self.git("rev-parse", "main")
        self.launch("claude", "review", FAKE_QUOTA_LOW="1")
        (self.repo / "later.txt").write_text("x\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "Later")
        result, got = self.handoff("codex")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(base, got["stdin"] + got["args"], result.stderr)

    def test_a_strict_review_stays_strict(self):
        self.launch("claude", "review", "--strict", FAKE_QUOTA_LOW="1")
        result, got = self.handoff("codex")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("strict review", result.stderr)
        self.assertIn("tier expert, effort high", result.stderr)
        self.assertTrue(self.step("codex")["strict"])

    def test_an_effort_that_was_not_chosen_follows_the_new_cli_and_a_chosen_one_is_kept(self):
        self.launch("claude", "review", FAKE_QUOTA_LOW="1")
        self.assertIn("effort medium", self.handoff("codex")[0].stderr)
        self.launch("claude", "review", "--effort", "high", FAKE_QUOTA_LOW="1")
        self.assertIn("effort high", self.handoff("codex")[0].stderr)
        # agy has no entry model with high effort, so a chosen effort is refused, not changed.
        self.launch("claude", "review", "--tier", "entry", "--effort", "high", FAKE_QUOTA_LOW="1")
        result, _ = self.handoff("agy")
        self.assertEqual(result.returncode, 2)
        self.assertIn("high effort", result.stderr)

    def test_a_named_model_is_not_saved_and_the_new_cli_takes_its_own_of_that_tier(self):
        self.launch("claude", "review", "--model", "opus", FAKE_QUOTA_LOW="1")
        step = self.step("claude")
        self.assertNotIn("model", step)
        self.assertEqual((step["tier"], step["effort_chosen"]), ("expert", False))
        result, _ = self.handoff("codex")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("model gpt-6.2-sol, tier expert, effort medium", result.stderr)
        # An agy model's effort comes with its name: only --effort makes it a chosen one.
        for flags, effort in (((), "medium"), (("--effort", "high"), "high")):
            self.launch("agy", "review", "--model", "claude-opus-5-5-high", *flags, FAKE_QUOTA_LOW="1")
            result, _ = self.handoff("codex", "--from", "agy")
            self.assertIn(f"tier expert, effort {effort}", result.stderr)

    def test_a_target_agy_model_without_suffix_takes_the_effort_of_the_step(self):
        for flags, model in (((), "claude-opus-5-5-medium"), (("--effort", "high"), "claude-opus-5-5-high")):
            self.launch("claude", "review", "--tier", "expert", *flags, FAKE_QUOTA_LOW="1")
            result, _ = self.handoff("agy", "--from", "claude", AGY_MODEL="claude-opus-5-5")
            self.assertIn(f"model {model}, tier expert", result.stderr)

    def test_the_same_cli_is_refused_and_sota_needs_the_option_again(self):
        self.launch("claude", "review", "--tier", "sota", "--sota", FAKE_QUOTA_LOW="1")
        result, got = self.handoff("claude")
        self.assertEqual(result.returncode, 2)
        self.assertIn("another CLI", result.stderr)
        result, got = self.handoff("codex")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--sota", result.stderr)
        self.assertNotIn("started", got)
        result, got = self.handoff("codex", "--sota")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_step_moves_between_the_model_families_of_agy(self):
        self.launch("agy", "review", "--goal", "check auth", FAKE_QUOTA_LOW="1")
        self.assertEqual(self.step("agy")["family"], "gemini")
        result, got = self.handoff("agy", "--model", "claude-sonnet-5-5")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.argv(got, "--model"), "claude-sonnet-5-5-medium")
        self.assertIn("check auth", got["args"])
        self.assertIn(self.git("rev-parse", "main"), got["args"])
        self.assertEqual((self.step("agy")["family"], self.step("agy")["goal"]), ("claude", "check auth"))
        result, got = self.handoff("agy", "--model", "gemini-helium")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.argv(got, "--model"), "gemini-helium-medium")

    def test_a_strict_step_stays_strict_on_the_other_family_of_agy(self):
        self.launch("agy", "review", "--strict", FAKE_QUOTA_LOW="1")
        result, got = self.handoff("agy", "--model", "claude-sonnet-5-5")
        self.assertEqual((result.returncode, got), (2, {}))
        result, got = self.handoff("agy", "--from", "agy", "--model", "claude-opus-5-5")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.argv(got, "--model"), "claude-opus-5-5-high")

    def test_the_same_cli_needs_a_model_of_another_family(self):
        self.launch("agy", "review", FAKE_QUOTA_LOW="1")
        for flags, message in (
            (("--model", "gemini-helium"), "ran on agy with a gemini model already"),
            (("--model", "mystery"), "no model of a known family"),
            (("--model", "claude-none"), "Unknown or disallowed --model"),
            (("--model", "claude-opus-5-5"), "contradicts --tier general"),
            (("--model",), "--model needs a name"),
            (("--model", "--sota"), "--model needs a name"),
        ):
            with self.subTest(flags=flags):
                result, got = self.handoff("agy", *flags)
                self.assertEqual((result.returncode, got), (2, {}))
                self.assertIn(message, result.stderr)
        for cli, model in (("claude", "opus"), ("codex", "gpt-6.2-sol")):
            with self.subTest(cli=cli):
                self.launch(cli, "review", FAKE_QUOTA_LOW="1")
                result, got = self.handoff(cli, "--from", cli, "--model", model)
                self.assertEqual((result.returncode, got), (2, {}))
                self.assertIn("another CLI", result.stderr)
                path = self.step_dir() / f"{cli}.json"
                good = json.loads(path.read_text())
                for change, message in (({"family": "gemini"}, "is not valid"), ({}, "another CLI")):
                    step = {key: value for key, value in good.items() if key != "family"} | change
                    path.write_text(json.dumps(step))
                    result, got = self.handoff(cli, "--from", cli, "--model", model)
                    self.assertEqual((result.returncode, got), (2, {}))
                    self.assertIn(message, result.stderr)

    def quota_gate(self, gemini, claude):
        """A gate that passes every run and lists these weekly percents for agy."""
        gate = self.setup / "scripts/worker_quota.sh"
        gate.write_text(
            "#!/bin/sh\n[ \"$1\" = --list ] || exit 0\n"
            f"printf 'Gemini Models weekly\\t{gemini}\\tlater\\nClaude and GPT models weekly\\t{claude}\\tlater\\n'\n")

    def test_without_a_model_a_step_goes_to_the_other_family_of_agy(self):
        self.quota_gate(90, 10)
        self.launch("agy", "review")
        for flags, name in (("claude", "claude-sonnet-5-5-medium"), ("gemini", "gemini-helium-medium")):
            result, got = self.handoff("agy", AGY_MODEL="gemini-4-neon")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.argv(got, "--model"), name)
            self.assertIn(f"no second opinion if a {flags} model wrote the work", result.stderr)
        self.launch("agy", "review", "--strict")
        self.assertEqual(self.argv(self.handoff("agy")[1], "--model"), "claude-opus-5-5-high")
        self.launch("agy", "task", self.brief, "--tier", "entry", "--read-only")
        result, got = self.handoff("agy")
        self.assertEqual((result.returncode, got), (2, {}))
        self.assertIn("no other family for agy at the entry tier", result.stderr)

    def test_the_quota_chooses_the_family_of_agy_for_a_step_of_another_cli(self):
        self.launch("claude", "review", FAKE_QUOTA_LOW="1")
        for gemini, claude, env, name in (
            (90, 10, {}, "gemini-helium-medium"), (10, 90, {}, "claude-sonnet-5-5-medium"),
            ("unknown", "unknown", {}, "gemini-helium-medium"),
            (10, 90, {"AGY_MODEL": "gemini-helium"}, "gemini-helium-medium"),
        ):
            with self.subTest(gemini=gemini, claude=claude, env=env):
                self.quota_gate(gemini, claude)
                result, got = self.handoff("agy", "--from", "claude", **env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.argv(got, "--model"), name)
        result, got = self.handoff("agy", "--from", "claude", "--effort", "xhigh")
        self.assertEqual((result.returncode, got), (2, {}))
        self.assertIn("ran at medium effort, not xhigh", result.stderr)
        self.assertNotIn("agy runs this step", result.stderr)
        # Only models that may run at the effort of the step are candidates.
        self.quota_gate(10, 90)
        self.launch("claude", "review", "--tier", "expert", "--effort", "xhigh")
        result, got = self.handoff("agy", "--from", "claude", "--effort", "xhigh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.argv(got, "--model"), "gemini-4-neon-xhigh")

    def test_a_model_without_an_effort_that_may_be_chosen_is_no_candidate(self):
        self.launch("claude", "adversarial", FAKE_QUOTA_LOW="1")
        (self.repo / ".fleet").mkdir()
        (self.repo / ".fleet/tiers").write_text("[agy]\nexpert = gemini-4-neon:low,xhigh claude-opus-5-5\n")
        self.git("add", ".fleet/tiers")
        self.git("commit", "-qm", "tiers")
        self.quota_gate(90, 10)
        result, got = self.handoff("agy")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.argv(got, "--model"), "claude-opus-5-5-medium")

    def test_a_run_in_the_terminal_sandbox_of_agy_says_so(self):
        (self.home / ".gemini/antigravity-cli/antigravity-oauth-token").unlink()
        (self.bin / "bwrap").write_text("#!/bin/sh\necho 'bwrap: Creating new namespace failed: Function not implemented' >&2\nexit 1\n")
        for argv in (["review", "claude"], ["quota"], ["models", "--check"]):
            with self.subTest(argv=argv):
                result, _ = self.run_in([self.setup / "bin/fleet", *argv], self.tree, ANTIGRAVITY_AGENT="1")
                self.assertEqual(result.returncode, 2)
                self.assertIn("Antigravity's terminal sandbox", result.stderr)
                self.assertIn("BypassSandbox", result.stderr)
        self.assertFalse(self.step_dir().exists())
        result, _ = self.run_in([self.setup / "bin/fleet", "review", "agy"], self.tree)
        self.assertIn("agy is not logged in", result.stderr)
        # A computer without user namespaces is not that sandbox.
        (self.bin / "bwrap").write_text("#!/bin/sh\necho 'bwrap: setting up uid map: Permission denied' >&2\nexit 1\n")
        result, _ = self.run_in([self.setup / "bin/fleet", "review", "agy"], self.tree, ANTIGRAVITY_AGENT="1")
        self.assertIn("agy is not logged in", result.stderr)

    def test_a_step_without_a_family_moves_only_to_another_cli(self):
        self.launch("agy", "review", FAKE_QUOTA_LOW="1")
        path = self.step_dir() / "agy.json"
        step = json.loads(path.read_text())
        path.write_text(json.dumps(step | {"family": None}))
        result, got = self.handoff("codex", "--from", "agy")
        self.assertEqual((result.returncode, got), (2, {}))
        self.assertIn("is not valid", result.stderr)
        del step["family"]
        path.write_text(json.dumps(step))
        result, got = self.handoff("agy", "--model", "claude-sonnet-5-5")
        self.assertEqual((result.returncode, got), (2, {}))
        self.assertIn("does not say which model family", result.stderr)
        self.assertEqual(self.handoff("codex", "--model", "gpt-6.1-terra")[0].returncode, 0)

    def test_xhigh_and_low_quota_are_not_handed_on(self):
        self.launch("claude", "review", "--tier", "expert", "--effort", "xhigh", "--low-quota")
        self.assertEqual(self.step("claude")["effort"], "xhigh")
        self.assertNotIn("quota", json.dumps({**self.step("claude"), "end": None}))
        result, _ = self.handoff("codex", "--from", "claude", FAKE_QUOTA_LOW="1")
        self.assertEqual(result.returncode, 2)
        self.assertIn("this run uses high (pass --effort xhigh to keep it)", result.stderr)
        self.assertEqual(self.step("codex")["effort"], "high")
        result, _ = self.handoff("codex", "--from", "claude", "--effort", "xhigh", "--low-quota", FAKE_QUOTA_LOW="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("tier expert, effort xhigh", result.stderr)
        self.assertIn("the quota is not checked", result.stderr)
        result, _ = self.handoff("codex", "--from", "claude", "--effort", "low")
        self.assertEqual(result.returncode, 2)
        self.assertIn("only --effort xhigh", result.stderr)
        self.launch("claude", "review", "--effort", "high", "--low-quota")
        result, got = self.handoff("codex", "--from", "claude", "--effort", "xhigh", "--low-quota")
        self.assertEqual((result.returncode, got), (2, {}))
        self.assertIn("ran at high effort, not xhigh", result.stderr)

    def test_from_picks_the_step_of_that_cli_and_head_moving_is_said(self):
        self.launch("claude", "review", "--goal", "from claude", FAKE_QUOTA_LOW="1")
        self.launch("codex", "review", "--goal", "from codex", FAKE_QUOTA_LOW="1")
        result, got = self.handoff("agy", "--from", "claude")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("from claude", got["stdin"] + got["args"])
        self.assertNotIn("HEAD moved", result.stderr)
        (self.tree / "more.txt").write_text("x\n")
        self.git("add", "-A", cwd=self.tree)
        self.git("commit", "-qm", "More", cwd=self.tree)
        result, _ = self.handoff("agy", "--from", "codex")
        self.assertIn("step of codex", result.stdout)
        self.assertIn("HEAD moved", result.stderr)

    def test_a_step_that_is_not_valid_is_refused_without_starting_a_cli(self):
        self.launch("claude", "review", FAKE_QUOTA_LOW="1")
        path = self.step_dir() / "claude.json"
        good = json.loads(path.read_text())
        for key, value in (("tier", "$(touch pwned)"), ("base", "-x"), ("mode", "task"), ("cli", "bash"),
                           ("head", "abc"), ("effort_chosen", "yes"), ("family", "$(x)"), ("family", None), ("family", "gemini")):
            with self.subTest(key=key):
                path.write_text(json.dumps(good | {key: value}))
                result, got = self.handoff("codex", "--from", "claude")
                self.assertEqual(result.returncode, 2)
                self.assertNotIn("started", got)
        self.assertFalse((self.tree / "pwned").exists())

    def test_without_a_step_there_is_nothing_to_hand_off(self):
        result, _ = self.handoff("codex")
        self.assertEqual(result.returncode, 2)
        self.assertIn("no saved step", result.stderr)

    # Removal
    def test_uninstall_project_removes_the_steps_of_all_worktrees_without_init(self):
        (self.repo / "other.txt").write_text("x\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "Primary change")
        other = self.repo / ".trees/second"
        self.git("worktree", "add", "-q", "-b", "task/second", other, "main~1")
        (other / "o.txt").write_text("x\n")
        self.git("add", "-A", cwd=other)
        self.git("commit", "-qm", "O", cwd=other)
        self.launch("claude", "review")
        self.run_in([self.setup / "scripts/codex.sh", "review", other], self.repo, FAKE_QUOTA_LOW="")
        self.run_in([self.setup / "scripts/codex.sh", "review", self.repo, "--base", "main~1"], self.repo)
        for cwd in (self.tree, other, self.repo):
            self.assertTrue(self.step_dir(cwd).is_dir(), cwd)
        result, _ = self.run_in([self.setup / "bin/fleet", "uninstall", "--project"], self.repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        for cwd in (self.tree, other, self.repo):
            self.assertFalse(self.step_dir(cwd).exists(), cwd)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_a_refused_uninstall_keeps_the_steps(self):
        self.launch("claude", "review")
        (self.repo / ".fleet").symlink_to(self.scratch)
        result, _ = self.run_in([self.setup / "bin/fleet", "uninstall", "--project"], self.repo)
        self.assertEqual(result.returncode, 2)
        self.assertTrue((self.step_dir() / "claude.json").exists())

    def test_uninstall_project_does_not_follow_a_link_in_place_of_the_steps(self):
        outside = self.scratch / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("keep\n")
        link = self.step_dir(self.repo)
        link.symlink_to(outside)
        result, _ = self.run_in([self.setup / "bin/fleet", "uninstall", "--project"], self.repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(link.is_symlink())
        self.assertEqual((outside / "keep.txt").read_text(), "keep\n")

    def test_a_run_does_not_write_through_a_link_in_place_of_the_steps(self):
        outside = self.scratch / "outside"
        outside.mkdir()
        self.step_dir().symlink_to(outside)
        result, _ = self.launch("claude", "review")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertIn("could not be saved", result.stderr)


if __name__ == "__main__":
    unittest.main()
