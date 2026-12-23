"""Exercise the quota gate, alone and through the launchers, with fake CLIs."""

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_setup  # noqa: E402  (imported as a module so that its tests are not collected twice)

GRACE = 8  # the limit of 1 or 2 seconds, timeout's 2 s kill delay, and a slow machine


def agy_reply(*buckets, group="Gemini Models"):
    return {"command": {"data": {"groups": [{"name": group, "buckets": list(buckets)}]}}}


def bucket(fraction, window="weekly", **extra):
    return {"window": window, "remaining_fraction": fraction, "reset_time": "later", **extra}


def codex_reply(used=10, **extra):
    primary = {"usedPercent": used, "windowDurationMins": 300, "resetsAt": 86460}
    return {"id": 2, "result": {"rateLimits": {"primary": primary, "secondary": None}, **extra}}


def default_interrupt():
    """Let the child trap INT even if the tests run as a background job, which ignores it."""
    signal.signal(signal.SIGINT, signal.SIG_DFL)


def emit(value):
    text = value if isinstance(value, str) else json.dumps(value)
    return f"printf '%s\\n' '{text}'\n"


def alive(pid):
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (FileNotFoundError, ProcessLookupError):
        return False
    return state not in "ZX"


class QuotaCase(unittest.TestCase):
    object_format = "sha1"
    setUp_repo = test_setup.PortableSetup.setUp
    run_command = test_setup.PortableSetup.run_command
    git = test_setup.PortableSetup.git
    script = test_setup.PortableSetup.script
    create_worktree = test_setup.PortableSetup.create_worktree
    fake_workers = test_setup.PortableSetup.fake_workers
    prepare_worker = test_setup.PortableSetup.prepare_worker

    def setUp(self):
        self.setUp_repo()
        scratch = tempfile.TemporaryDirectory(prefix="quota-")
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)
        self.temp = self.scratch / "tmp"
        self.temp.mkdir()
        self.pids = self.scratch / "pids"
        self.env.update(TMPDIR=str(self.temp), WORKER_QUOTA_SECONDS="2")
        self.addCleanup(self.kill_leftovers)

    def kill_leftovers(self):
        for pid in self.recorded():
            if alive(pid):
                os.kill(pid, signal.SIGKILL)

    def forget_pids(self):
        """Start a new case; a process that a failed case left must not outlive its record."""
        self.kill_leftovers()
        self.pids.unlink(missing_ok=True)

    def recorded(self):
        return [int(word) for word in self.pids.read_text().split()] if self.pids.exists() else []

    def fake(self, body, name="cli", path=None):
        """A Bash CLI that records its process ID before it runs the body."""
        path = path or self.scratch / name
        path.write_text(f"#!/bin/bash\necho $$ >>'{self.pids}'\n{body}")
        path.chmod(0o755)
        return path

    def child(self, command="exec sleep 30"):
        """Start a recorded descendant and wait for it."""
        return f"bash -c 'echo $$ >>\"$1\"; {command}' sh '{self.pids}' &\nwait\n"

    def gate(self, tool, body, minimum=3, model="", binary=None, family=""):
        started = time.monotonic()
        result = subprocess.run(
            [self.setup / "scripts/worker_quota.sh", tool, binary or self.fake(body), str(minimum), model, family],
            env=self.env,
            text=True,
            capture_output=True,
            timeout=40,
        )
        result.seconds = time.monotonic() - started
        self.assertEqual(result.stdout, "")
        return result

    def assert_gate(self, result, code, text):
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertIn(text, result.stderr)
        self.assertEqual(len(result.stderr.splitlines()), 1, result.stderr)
        self.assert_clean()

    def assert_clean(self):
        self.wait_for(lambda: not any(map(alive, self.recorded())), "a CLI process is left")
        self.assertEqual(list(self.temp.iterdir()), [])

    def wait_for(self, condition, message):
        deadline = time.monotonic() + GRACE
        while not condition():
            self.assertLess(time.monotonic(), deadline, message)
            time.sleep(0.02)


class GateReaders(QuotaCase):
    def test_agy_groups_and_tightest_window(self):
        reply = agy_reply(bucket(0.5, "5h"), bucket(0.2), bucket(0.0, "off", disabled=True))
        reply["command"]["data"]["groups"].append({"name": "Claude and GPT", "buckets": [bucket(0.9)]})
        self.assert_gate(
            self.gate("agy", emit(reply), model="gemini-4-neon-low", family="gemini"),
            0,
            "agy quota: 20% left in the tightest window (Gemini Models weekly), resets later",
        )
        self.assert_gate(
            self.gate("agy", emit(reply), model="claude-opus-5-5-low", family="claude"), 0, "90% left"
        )

    def test_equality_is_enough_despite_float_noise(self):
        for fraction, minimum in ((0.03, 3), (0.07, 7), (0.035, 3.5)):
            reply = emit(agy_reply(bucket(fraction)))
            self.assert_gate(self.gate("agy", reply, minimum), 0, f"{minimum}% left")
        self.assert_gate(self.gate("agy", emit(agy_reply(bucket(0.0346))), 3.5), 3, "quota: 3.4% left")

    def test_claude_applies_only_the_requested_family(self):
        text = (
            "Current session: 40% used · resets 5pm\n"
            "Current week (all models): 50% used\n"
            "Current week (Opus): 99% used · resets Monday\n"
            "Current week (Sonnet only): 70% used · resets Tuesday"
        )
        self.assert_gate(
            self.gate("claude", emit(text), model="sonnet"),
            0,
            "claude quota: 30% left in the tightest window (Current week (Sonnet only)), resets Tuesday",
        )
        self.assert_gate(self.gate("claude", emit(text), model="opus"), 3, "1% left")
        self.assert_gate(self.gate("claude", emit(text), model="haiku"), 0, "resets unknown")

    def test_claude_gets_the_token_and_it_is_not_printed(self):
        self.env["CLAUDE_CODE_OAUTH_TOKEN"] = "secret-token"
        body = '[[ $CLAUDE_CODE_OAUTH_TOKEN == secret-token && "$*" == "-p /usage" ]] || exit 9\n'
        result = self.gate("claude", body + emit("Current session: 1% used"))
        self.assert_gate(result, 0, "99% left")
        self.assertNotIn("secret-token", result.stderr)

    def test_unknown_answers(self):
        good = agy_reply(bucket(0.5))
        cases = {
            "nonzero": emit(good) + "exit 7\n",
            "invalid": emit("not json"),
            "several": emit(good) + emit(good),
            "empty": "",
            "shape": emit({"command": {"data": {"groups": {}}}}),
            "string value": emit(agy_reply(bucket(0.5), bucket("0.5"))),
            "missing value": emit(agy_reply({"window": "weekly"})),
            "nan": emit('{"command":{"data":{"groups":[{"name":"Gemini","buckets":'
                        '[{"remaining_fraction":NaN}]}]}}}'),
            "no window": emit(agy_reply(bucket(0.5), group="Other")),
        }
        for label, body in cases.items():
            with self.subTest(label):
                self.assert_gate(self.gate("agy", body), 4, "agy quota unreadable: ")
        self.assert_gate(self.gate("claude", emit("Current session: n/a% used")), 4, "not a number")
        self.assert_gate(self.gate("claude", emit("nothing")), 4, "no window applies")
        missing = self.scratch / "missing"
        for tool in ("agy", "claude", "codex"):
            with self.subTest(tool):
                self.assert_gate(self.gate(tool, "", binary=missing), 4, "unreadable")

    def test_a_low_window_refuses_even_if_another_is_unreadable(self):
        session = "Current session: n/a% used\nCurrent week (all models): "
        low = codex_reply(99)
        low["result"]["rateLimits"]["secondary"] = {}
        denied = codex_reply(None, ordinaryUsageAllowed=False)
        cases = (
            ("claude", emit(session + "100% used"), 3, "0% left"),
            ("claude", emit(session + "50% used"), 4, "not a number"),
            ("agy", emit(agy_reply(bucket("x", "5h"), bucket(0.01))), 3, "1% left"),
            ("codex", self.server(low), 3, "1% left"),
            ("codex", self.server(denied), 3, "(codex usage not allowed)"),
        )
        for tool, body, code, text in cases:
            with self.subTest(tool=tool, text=text):
                self.assert_gate(self.gate(tool, body), code, text)

    def test_a_cli_that_exits_leaves_no_child(self):
        # The child records itself before the CLI answers, and keeps running in the background.
        child = f"bash -c 'echo $$ >>\"$1\"; exec sleep 30' sh '{self.pids}' >/dev/null &\n"
        child += f"until (($(wc -l <'{self.pids}') > 1)); do sleep 0.01; done\n"
        for tool, answer in (
            ("agy", emit(agy_reply(bucket(0.5)))),
            ("claude", emit("Current session: 50% used")),
            ("codex", self.server(codex_reply(50))),
        ):
            with self.subTest(tool):
                self.forget_pids()
                self.assert_gate(self.gate(tool, child + answer), 0, "50% left")
                self.assertEqual(len(self.recorded()), 2)

    def test_wrong_usage(self):
        for args in ((), ("other", "x", "3"), ("agy", "x", "many"), ("agy", "x")):
            result = self.run_command(self.setup / "scripts/worker_quota.sh", *args, check=False)
            self.assertEqual(result.returncode, 1, args)
            self.assertIn("Usage:", result.stderr)

    def server(self, *replies, after=""):
        """A fake app-server that reads the three requests, answers, and leaves."""
        return "read -r a; read -r b; read -r c\n" + "".join(map(emit, replies)) + after

    def test_codex_reads_the_answer_after_notifications_and_exit(self):
        notes = [{"method": "note", "params": {"id": 2}}] * 50 + ["not json", '"id" but not JSON']
        result = self.gate("codex", self.server(*notes, codex_reply(40)))
        self.assert_gate(
            result,
            0,
            "codex quota: 60% left in the tightest window (codex 300 min), resets 1970-01-02T00:01+00:00",
        )

    def test_codex_answer_split_across_writes_and_longer_than_a_chunk(self):
        text = json.dumps(codex_reply(98, padding="x" * 10000))
        body = self.server() + (
            f"printf '%s' '{text[:20]}'; sleep 0.2; printf '%s' '{text[20:9000]}'; sleep 0.2\n"
            f"printf '%s\\n' '{text[9000:]}'; exec sleep 30\n"
        )
        result = self.gate("codex", body)
        self.assert_gate(result, 3, "2% left")
        self.assertLess(result.seconds, GRACE)

    def test_codex_refusals_and_bad_values(self):
        refused = codex_reply(10, ordinaryUsageAllowed=False)
        self.assert_gate(self.gate("codex", self.server(refused)), 3, "(codex usage not allowed)")
        for reply in ({"id": 2, "error": {"message": "no"}}, codex_reply("10"), {"id": 2, "result": {}}):
            with self.subTest(reply=reply):
                self.assert_gate(self.gate("codex", self.server(reply)), 4, "codex quota unreadable")
        closed = self.gate("codex", self.server(after="printf '{\"id\"'\n"))
        self.assert_gate(closed, 4, "closed before it answered")

    def test_hung_and_endless_clis_are_stopped(self):
        self.env["WORKER_QUOTA_SECONDS"] = "1"
        cases = {
            "hung": "exec sleep 30\n",
            "ignores TERM": "trap '' TERM\nsleep 30\n",
            "has a child": self.child(),
            "has a stubborn child": self.child('trap "" TERM; exec sleep 30'),
        }
        servers = {
            "silent": "exec sleep 30\n",
            "noisy": "while :; do echo '{\"id\":1}'; sleep 0.01; done\n",
            "flood of lines": "exec yes '\"id\"'\n",
            "no newlines": "while :; do printf '%01000d' 0; done\n",
            "stubborn": "trap '' TERM\n" + self.child("exec sleep 30"),
        }
        for tool, bodies in (("agy", cases), ("claude", cases), ("codex", servers)):
            for label, body in bodies.items():
                with self.subTest(tool=tool, case=label):
                    self.forget_pids()
                    result = self.gate(tool, body)
                    # The reason shows that the CLI ran and was stopped, and did not just fail to start.
                    self.assert_gate(result, 4, f"{tool} quota unreadable: ")
                    reasons = ["did not answer in time" if tool == "codex" else "the CLI did not finish in time"]
                    if label == "no newlines":
                        reasons.append("sent too long a line")  # a fast computer gets there first
                    self.assertTrue(any(reason in result.stderr for reason in reasons), result.stderr)
                    self.assertTrue(self.recorded(), "the CLI did not start")
                    self.assertLess(result.seconds, GRACE)

    def test_line_cap_and_temporary_directory_failure(self):
        self.env["WORKER_QUOTA_SECONDS"] = "30"
        result = self.gate("codex", "yes | tr -d '\\n'\n")
        self.assert_gate(result, 4, "too long a line")
        self.env["TMPDIR"] = str(self.scratch / "absent")
        result = self.gate("agy", emit(agy_reply(bucket(0.5))))
        self.assertEqual(result.returncode, 4, result.stderr)
        self.assertIn("no temporary directory", result.stderr)

    def test_locale_is_kept_for_the_cli_and_not_for_numbers(self):
        installed = subprocess.run(["locale", "-a"], capture_output=True, text=True).stdout.split()
        comma = next((name for name in installed if name.lower().startswith(("de_", "fr_"))), None)
        if not comma and shutil.which("localedef"):
            built = self.scratch / "locales"
            built.mkdir()
            command = ["localedef", "-i", "de_DE", "-f", "UTF-8", built / "de_DE.UTF-8"]
            if subprocess.run(command, capture_output=True).returncode == 0:
                comma = "de_DE.UTF-8"
                self.env["LOCPATH"] = str(built)
        seen = self.scratch / "locale"
        record = f"printf '%s\\n' \"${{LC_ALL-unset}}\" >'{seen}'\n" + emit(agy_reply(bucket(0.305)))
        for locale in (None, "C.UTF-8", comma):
            self.env.pop("LC_ALL", None)
            if locale:
                self.env["LC_ALL"] = locale
            self.assert_gate(self.gate("agy", record), 0, "quota: 30.5% left")
            self.assertEqual(seen.read_text().strip(), locale or "unset")
        if not comma:
            self.skipTest("no comma-decimal locale available; only C.UTF-8 and unset were checked")

    def test_signals_stop_the_cli(self):
        self.env["WORKER_QUOTA_SECONDS"] = "30"
        stubborn = "trap '' TERM\n" + self.child()
        for tool in ("agy", "codex"):
            for number, code in ((signal.SIGINT, 130), (signal.SIGTERM, 143), (signal.SIGHUP, 129)):
                with self.subTest(tool=tool, signal=number):
                    self.forget_pids()
                    process = subprocess.Popen(
                        [self.setup / "scripts/worker_quota.sh", tool, self.fake(stubborn), "3"],
                        env=self.env,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        preexec_fn=default_interrupt,
                    )
                    self.addCleanup(process.kill)
                    self.wait_for(lambda: len(self.recorded()) == 2, "the CLI did not start")
                    process.send_signal(number)
                    time.sleep(0.1)
                    process.send_signal(number)
                    process.communicate(timeout=GRACE)
                    self.assertEqual(process.returncode, code)
                    self.assert_clean()


class GateInLaunchers(QuotaCase):
    def setUp(self):
        super().setUp()
        self.prepare_worker()
        del self.env["WORKER_QUOTA_MIN"]

    def quota_cli(self, tool, body):
        self.fake(body, path=(self.bin / tool).resolve())

    def replies(self, left):
        percent = 100 - left
        return {
            "agy": emit(agy_reply(bucket(left / 100))),
            "claude": emit(f"Current session: {percent}% used"),
            "codex": "read -r a; read -r b; read -r c\n" + emit(codex_reply(percent)),
        }

    def test_enough_low_and_unknown(self):
        for left, code, text in ((50, 0, "50% left"), (3.4, 2, "below 3.5%"), (3.5, 0, "3.5% left"), (None, 0, "unreadable")):
            for tool, body in self.replies(left or 0).items():
                with self.subTest(tool=tool, left=left):
                    self.quota_cli(tool, body if left is not None else "exit 1\n")
                    result = self.script(f"{tool}.sh", "review", self.tree, check=False)
                    self.assertEqual(result.returncode, code, result.stderr)
                    self.assertIn(f"{tool} quota", result.stderr)
                    self.assertIn(text, result.stderr)
                    self.assertEqual(result.stdout.strip(), "" if code else "done")
                    self.assertEqual("running anyway" in result.stderr, left is None)

    def test_zero_minimum_skips_the_check(self):
        self.env["WORKER_QUOTA_MIN"] = "0"
        self.quota_cli("agy", "exit 1\n")
        self.script("agy.sh", "review", self.tree)
        self.assertEqual(self.recorded(), [])

    def test_low_quota_option_skips_the_check(self):
        self.quota_cli("claude", "exit 1\n")
        for mode, *rest in (("review",), ("task", self.brief)):
            result = self.script("claude.sh", mode, self.tree, *rest, "--low-quota")
            self.assertIn("the quota is not checked (--low-quota)", result.stderr)
        self.assertEqual(self.recorded(), [])

    def test_signal_to_the_launcher_stops_the_check_and_the_run(self):
        self.env["WORKER_QUOTA_SECONDS"] = "30"
        # Each case is (tool, signal, whether the whole process group gets it, as from a terminal).
        cases = (
            ("agy", signal.SIGINT, False),
            ("agy", signal.SIGINT, True),
            ("claude", signal.SIGTERM, False),
            ("claude", signal.SIGHUP, True),
            ("codex", signal.SIGTERM, True),
            ("codex", signal.SIGHUP, False),
        )
        for tool, number, group in cases:
            with self.subTest(tool=tool, signal=number, group=group):
                self.quota_cli(tool, "trap '' TERM\n" + self.child())
                self.interrupt(tool, number, group)

    def interrupt(self, tool, number, group):
        self.forget_pids()
        process = subprocess.Popen(
            [self.setup / "scripts" / f"{tool}.sh", "review", self.tree],
            cwd=self.repo,
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
            preexec_fn=default_interrupt,
        )
        self.addCleanup(process.kill)
        self.wait_for(lambda: len(self.recorded()) == 2, "the CLI did not start")
        send = (lambda: os.killpg(process.pid, number)) if group else (lambda: process.send_signal(number))
        send()
        time.sleep(0.1)
        send()
        out, err = process.communicate(timeout=GRACE)
        self.assertEqual(process.returncode, 2, err)
        self.assertIn("quota check interrupted", err)
        self.assertEqual(out, "")
        self.assert_clean()


class ListMode(QuotaCase):
    def listing(self, tool, body):
        result = subprocess.run(
            [self.setup / "scripts/worker_quota.sh", "--list", tool, self.fake(body)],
            env=self.env, text=True, capture_output=True, timeout=40,
        )
        self.assert_clean()
        return result

    def test_every_window_is_listed_and_not_filtered_by_model(self):
        text = "Current session: 40% used · resets 5pm\nCurrent week (Opus): n/a% used\n"
        result = self.listing("claude", emit(text))
        self.assertEqual(
            result.stdout.splitlines(), ["Current session\t60\t5pm", "Current week (Opus)\tunknown\tunknown"]
        )
        reply = agy_reply(bucket(0.5, "5h"), bucket(0.0, "off", disabled=True))
        reply["command"]["data"]["groups"].append({"name": "Claude and GPT", "buckets": [bucket(0.25)]})
        result = self.listing("agy", emit(reply))
        self.assertEqual(result.stdout.splitlines(), ["Gemini Models 5h\t50\tlater", "Claude and GPT weekly\t25\tlater"])
        self.assertEqual(result.stderr, "")

    def test_a_cli_out_of_time_exits_5_and_a_failure_exits_4(self):
        self.env["WORKER_QUOTA_SECONDS"] = "1"
        result = self.listing("claude", "exec sleep 30\n")
        self.assertEqual((result.returncode, result.stdout), (5, ""))
        self.forget_pids()
        result = self.listing("claude", "exit 1\n")
        self.assertEqual((result.returncode, result.stdout), (4, ""))
        self.forget_pids()
        self.assertEqual(self.listing("claude", emit("nothing here")).returncode, 4)


class FleetQuota(QuotaCase):
    """fleet quota, with fake CLIs in place of the real ones."""

    def setUp(self):
        super().setUp()
        self.env.update(FLEET_LOGIN_TIMEOUT="1", CLAUDE_BIN="/nonexistent", CODEX_BIN="/nonexistent", AGY_BIN="/nonexistent")
        for name in ("CLAUDECODE", "CODEX_THREAD_ID", "ANTIGRAVITY_AGENT", "WORKER_QUOTA_MIN"):
            self.env.pop(name, None)
        self.tokens = self.scratch / "tokens"

    def cli(self, tool, status, usage):
        """A fake CLI: <status> is the shell for the login check, <usage> for the quota query."""
        variable = f"{tool.upper()}_BIN"
        check = {"claude": '"$1 $2" == "auth status"', "codex": '"$1 $2" == "login status"', "agy": '"$1 $2" == "login --status"'}[tool]
        body = f'echo "${{CLAUDE_CODE_OAUTH_TOKEN-none}}" >>\'{self.tokens}\'\nif [[ {check} ]]; then\n{status}\nfi\n{usage}'
        path = self.fake(f"{body}\n", name=tool)
        self.env[variable] = str(path)

    CLAUDE_USAGE = emit(
        "Current session: 40% used · resets 5pm\nCurrent week (all models): 50% used\nCurrent week (Opus): 99% used · resets Monday"
    )
    CODEX_USAGE = "read -r a; read -r b; read -r c\n" + emit(codex_reply(10))
    HANG = "exec sleep 30\n"

    def fleet(self, **kwargs):
        started = time.monotonic()
        result = subprocess.run(
            [self.setup / "bin/fleet", "quota"], cwd=self.repo, env=self.env, text=True,
            capture_output=True, timeout=40, **kwargs,
        )
        result.seconds = time.monotonic() - started
        return result

    def lines(self, result):
        return [" ".join(line.split()) for line in result.stdout.splitlines()]

    # Scenario 7
    def test_one_fine_one_logged_out_one_hanging_are_all_reported_in_time(self):
        self.cli("claude", "exit 0", self.CLAUDE_USAGE)
        self.cli("codex", "exit 1", "exit 1")
        self.cli("agy", "exit 0", self.HANG)
        result = self.fleet()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.lines(result),
            [
                "claude:",
                "Current session 60% left resets 5pm Entry, General, Expert, SOTA",
                "Current week (all models) 50% left resets unknown Entry, General, Expert, SOTA",
                "Current week (Opus) 1% left resets Monday Expert",
                "codex: logged out",
                "agy: timed out",
                "",
                "Use first (weekly percent left per hour until the reset; the review still needs another model family):",
                "1. claude (not Opus) 0.3",
                "not ranked: claude Opus, below 3.5%",
            ],
        )
        self.assertLess(result.seconds, 10)
        self.assert_clean()

    def ranking(self, *args, **env):
        result = subprocess.run([self.setup / "bin/fleet", "quota", *args], cwd=self.repo, env=self.env | env,
                                text=True, capture_output=True, timeout=40)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        lines = self.lines(result)
        return lines[lines.index("") + 2:]

    def at(self, hours):
        return int(time.time() + hours * 3600)

    def test_quota_that_expires_first_ranks_first(self):
        # As claude prints it, in a zone that is not the computer's, with a comma that date does not take.
        when = time.strftime("%b %-d, %-I:%M%p (UTC)", time.gmtime(self.at(12))).replace("AM", "am").replace("PM", "pm")
        self.cli("claude", "exit 0", emit(
            f"Current session: 10% used · resets 5pm\nCurrent week (all models): 58% used · resets {when}\n"
            f"Current week (Opus): 88% used · resets {when}\nCurrent week (Fable): 0% used · resets {when}"))
        reply = codex_reply(0)
        reply["result"]["rateLimits"]["secondary"] = {"usedPercent": 50, "windowDurationMins": 10080, "resetsAt": self.at(100)}
        self.cli("codex", "exit 0", "read -r a; read -r b; read -r c\n" + emit(reply))
        iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.at(100)))
        reply = agy_reply(bucket(0.9, reset_time=iso), bucket(0.1, "5h"))
        reply["command"]["data"]["groups"].append(
            {"name": "Claude and GPT", "buckets": [bucket(0.08, reset_time=iso), {"window": "5h", "remaining_fraction": 1}]})
        self.cli("agy", "exit 0", emit(reply))
        lines = self.ranking("--orchestrator", "none")
        self.assertEqual([line.rsplit(" ", 1)[0] for line in lines],
                         ["1. claude (not Opus)", "2. claude Opus", "3. codex", "4. agy Gemini", "5. agy Claude"])
        scores = [float(line.rsplit(" ", 1)[1]) for line in lines]
        # 42% / 12 h; 12% / 12 h; 50% / 100 h; 90% / 100 h halved for 10% of the short window; 8% / 100 h times 8/10.
        for got, want in zip(scores, (3.5, 1.0, 0.5, 0.45, 0.06)):
            self.assertAlmostEqual(got, want, delta=0.03)

    def test_the_harness_of_the_session_keeps_a_reserve(self):
        soon = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.at(1)))
        self.cli("agy", "exit 0", emit(agy_reply(bucket(0.9, reset_time=soon), bucket(0.25, "5h"))))
        reply = codex_reply(0)
        reply["result"]["rateLimits"]["secondary"] = {"usedPercent": 90, "windowDurationMins": 10080}
        self.cli("codex", "exit 0", "read -r a; read -r b; read -r c\n" + emit(reply))
        self.assertEqual(self.ranking()[0], "1. agy Gemini 18")
        for args, env in (((), {"ANTIGRAVITY_AGENT": "1"}), (("--orchestrator", "agy"), {})):
            self.assertEqual(self.ranking(*args, **env), [
                "1. codex 0.06", "2. agy Gemini 18 (last: reserve of the harness that runs this session)"])

    def test_a_pool_without_a_model_below_sota_is_not_ranked(self):
        week = "Current session: 10% used\nCurrent week (all models): 50% used\n"
        self.cli("codex", "exit 0", "read -r a; read -r b; read -r c\n" + emit(
            {"id": 2, "result": {"rateLimits": {"primary": {"usedPercent": 50, "windowDurationMins": 10080}}}}))
        self.cli("agy", "exit 0", emit(agy_reply(bucket(0.5))))
        only_opus = "[claude]\nentry =\ngeneral =\n"
        rest = "[codex]\nentry =\ngeneral =\nexpert =\n[agy]\nentry =\ngeneral =\nexpert = claude-opus-5-5\n"
        for tiers, usage, want in (
            (only_opus, week + "Current week (Opus): 50% used", ["1. claude Opus 0.3"]),
            (only_opus + "expert =\n", week, ["none: ask which subscription may be used up"]),
        ):
            with self.subTest(tiers):
                (self.repo / ".fleet").mkdir(exist_ok=True)
                (self.repo / ".fleet/tiers").write_text(tiers + rest)
                self.git("add", ".fleet/tiers")
                self.git("commit", "-qm", "tiers")
                self.cli("claude", "exit 0", emit(usage))
                self.assertEqual(self.ranking(), want)

    def test_the_ranking_uses_the_minimum_of_the_gate(self):
        self.cli("agy", "exit 0", emit(agy_reply(bucket(0.0346))))
        self.assertEqual(self.ranking()[-1], "not ranked: agy Gemini, below 3.5%")
        self.cli("agy", "exit 0", emit(agy_reply(bucket(0.42))))
        self.assertEqual(self.ranking(WORKER_QUOTA_MIN="50")[-1], "not ranked: agy Gemini, below 50%")

    def test_a_named_harness_has_a_reserve_also_with_a_worker_token(self):
        token = self.home / ".claude/worker-oauth-token"
        token.parent.mkdir(parents=True, exist_ok=True)
        token.write_text("worker\n")
        self.cli("claude", "exit 0", emit("Current session: 80% used\nCurrent week (all models): 50% used"))
        self.assertNotIn("reserve", self.ranking(CLAUDECODE="1")[0])
        self.assertIn("reserve", self.ranking("--orchestrator", "claude")[0])

    def test_what_cannot_be_ranked_is_named(self):
        self.cli("claude", "exit 0", emit("Current session: 50% used\nCurrent week (all models): 97% used · resets Dec 40, 5pm (No/Zone)"))
        self.cli("codex", "exit 0", self.CODEX_USAGE)
        reply = agy_reply(bucket("x"))
        self.cli("agy", "exit 0", emit(reply))
        self.assertEqual(self.ranking(), [
            "none: ask which subscription may be used up",
            "not ranked: agy Gemini, a limit cannot be read", "not ranked: claude, below 3.5%",
            "not ranked: codex, no weekly limit"])

    def test_all_failing_is_exit_1_and_each_state_is_named(self):
        self.cli("claude", "exit 1", "exit 1")
        self.cli("codex", "exit 0", "exit 1")
        result = self.fleet()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.lines(result), ["claude: logged out", "codex: unreadable", "agy: not installed"])
        self.assert_clean()

    def test_a_window_lists_only_the_tiers_of_the_models_it_limits(self):
        reply = agy_reply(bucket(0.5, "weekly"))
        reply["command"]["data"]["groups"].append({"name": "Claude and GPT", "buckets": [bucket(0.9)]})
        self.cli("agy", "exit 0", emit(reply))
        self.cli("codex", "exit 0", self.CODEX_USAGE)
        result = self.fleet()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("claude: not installed", self.lines(result))
        self.assertIn("codex 300 min 90% left resets 1970-01-02T00:01+00:00 Entry, General, Expert, SOTA", self.lines(result))
        self.assertIn("Gemini Models weekly 50% left resets later Entry, General, Expert, SOTA", self.lines(result))
        self.assertIn("Claude and GPT weekly 90% left resets later General, Expert", self.lines(result))

    def test_claude_uses_the_worker_token_file_and_never_prints_it(self):
        self.env["CLAUDE_CODE_OAUTH_TOKEN"] = "ambient-token"
        token = self.home / ".claude/worker-oauth-token"
        token.parent.mkdir(parents=True, exist_ok=True)
        token.write_text("worker-secret\n")
        self.cli("claude", "exit 0", self.CLAUDE_USAGE)
        result = self.fleet()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.tokens.read_text().split(), ["worker-secret"] * 2)
        self.assertNotIn("secret", result.stdout + result.stderr)
        # CLAUDE_TOKEN_FILE wins, as for the runs; a missing file is reported, not read.
        other = self.scratch / "other-token"
        other.write_text("other-secret")
        self.env["CLAUDE_TOKEN_FILE"] = str(other)
        self.tokens.unlink()
        self.assertEqual(self.fleet().returncode, 0)
        self.assertEqual(self.tokens.read_text().split(), ["other-secret"] * 2)
        self.env["CLAUDE_TOKEN_FILE"] = str(self.scratch / "missing")
        result = self.fleet()
        self.assertEqual(result.returncode, 1)
        self.assertIn("claude: unreadable: CLAUDE_TOKEN_FILE does not exist", result.stdout)

    def test_signals_stop_every_query_and_leave_nothing(self):
        # A login check that hangs, then a quota query that hangs, with a CLI that ignores TERM.
        self.env["WORKER_QUOTA_SECONDS"] = "30"
        self.env["FLEET_LOGIN_TIMEOUT"] = "30"
        stubborn = "trap '' TERM\n" + self.child()
        for stage, status, starts in (("check", self.HANG, 3), ("query", "exit 0", 6)):
            for number, code in ((signal.SIGINT, 130), (signal.SIGTERM, 143), (signal.SIGHUP, 129)):
                with self.subTest(stage=stage, signal=number):
                    self.forget_pids()
                    for tool in ("claude", "codex", "agy"):
                        self.cli(tool, status, stubborn if stage == "query" else self.HANG)
                    process = subprocess.Popen(
                        [self.setup / "bin/fleet", "quota"], cwd=self.repo, env=self.env,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                        preexec_fn=default_interrupt,
                    )
                    self.addCleanup(process.kill)
                    # The queries record 2 processes each (the CLI, and the child of a stubborn one).
                    self.wait_for(lambda: len(self.recorded()) >= starts, "the CLIs did not start")
                    process.send_signal(number)
                    out, err = process.communicate(timeout=GRACE)
                    self.assertEqual(process.returncode, code, err)
                    self.assertEqual(out, "")
                    self.assert_clean()

    def test_unexpected_argument_and_the_listing_in_help(self):
        result = subprocess.run(
            [self.setup / "bin/fleet", "quota", "extra"], cwd=self.repo, env=self.env, text=True, capture_output=True
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("fleet quota", result.stderr)


class Requirements(QuotaCase):
    def test_launchers_require_jq(self):
        only = self.scratch / "path"
        only.mkdir()
        for name in ("bash", "realpath", "bwrap", "git", "timeout"):
            if found := shutil.which(name):
                (only / name).symlink_to(found)
        if not (only / "bwrap").exists():
            (only / "bwrap").symlink_to("/usr/bin/true")
        self.create_worktree()
        self.env["PATH"] = str(only)
        for tool in ("agy", "claude", "codex"):
            result = self.script(f"{tool}.sh", "review", self.tree, check=False)
            self.assertIn("Required command missing: jq", result.stderr)

    def test_doctor_checks_the_jq_version(self):
        jq = self.bin / "jq"
        accepted = ("1.8.1", "1.8.1-4ubuntu2", "1.8.1+dfsg-1", "1.10")
        refused = ("1.7.1", "1.8.0-4ubuntu2", "1.8.1rc1", "1.8.1-rc1", "1.8rc1")
        for version in accepted + refused:
            with self.subTest(version):
                jq.write_text(f"#!/bin/sh\necho jq-{version}\n")
                jq.chmod(0o755)
                result = self.script("doctor.sh", check=False)
                if version in accepted:
                    self.assertIn(f"jq: {version}\n", result.stdout)
                    self.assertNotIn("need 1.8.1", result.stderr)
                else:
                    self.assertIn(f"jq: {version}, need 1.8.1 or newer", result.stderr)
                    self.assertEqual(result.returncode, 1)


if __name__ == "__main__":
    unittest.main()
