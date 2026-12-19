"""Exercise the Codex login copy and the Codex and agy result parsing, with a fake bwrap."""

import base64
import json
import re
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_setup  # noqa: E402  (imported as a module so that its tests are not collected twice)

INTERRUPTED = "Review was interrupted. Please re-run /review and wait for it to complete."
FAILED_TEXT = "Reviewer failed to output a response."
REFRESH_LINE = "codex.sh: run codex in a terminal once to refresh the login\n"
NO_BUDGET = "{}.sh: warning: running without the shared systemd memory budget\n"
SECRET = "SECRETSIGNATURE"

# Replaces the fake bwrap of test_setup: it runs that one, then reports on the Codex login copy
# (yes or no only) and answers with the fixture result and exit status from the environment.
WRAPPER = f"""#!{sys.executable}
import json
import os
import stat
import subprocess
import sys
from datetime import datetime
from pathlib import Path

args = sys.argv[1:]
subprocess.run([os.environ["FAKE_BASE_BWRAP"], *args], stdout=subprocess.DEVNULL, check=True)
home = os.environ["HOME"] + "/.codex"
for index, flag in enumerate(args[:-2]):
    if flag == "--bind" and args[index + 2] == home:
        copy = Path(args[index + 1]) / "auth.json"
        host = json.loads(Path(os.environ["FAKE_HOST_AUTH"]).read_text())
        mine = json.loads(copy.read_text())
        stamp = datetime.fromisoformat(mine["last_refresh"].replace("Z", "+00:00"))
        checks = {{
            "same access token": mine["tokens"]["access_token"] == host["tokens"]["access_token"],
            "empty refresh token": mine["tokens"]["refresh_token"] == "",
            "new last_refresh": mine["last_refresh"] != host.get("last_refresh") and stamp.year >= 2026,
            "mode 600": stat.S_IMODE(copy.stat().st_mode) == 0o600,
            "directory mode 700": stat.S_IMODE(copy.parent.stat().st_mode) == 0o700,
            "other fields kept": mine["extra"] == host["extra"],
        }}
        Path(os.environ["FAKE_REPORT"]).write_text(
            "".join(f"{{name}}: {{'yes' if ok else 'no'}}\\n" for name, ok in checks.items())
        )
if "FAKE_RESULT" in os.environ:
    sys.stdout.buffer.write(Path(os.environ["FAKE_RESULT"]).read_bytes())
sys.exit(int(os.environ.get("FAKE_EXIT", "0")))
"""

# A jq that fails when it is the result parser (or the login copy, with FAKE_JQ_FAIL=login).
JQ = """#!/bin/bash
case "$*" in
    *"--argjson status"*) [[ "${FAKE_JQ_FAIL-}" == result ]] && exit 7 ;;
    *"--argjson timeout"*) [[ "${FAKE_JQ_FAIL-}" == login ]] && exit 7 ;;
esac
exec /usr/bin/jq "$@"
"""


def b64(value):
    raw = value if isinstance(value, bytes) else json.dumps(value).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def token(payload=None, header=None, signature=SECRET):
    payload = {"exp": time.time() + 10800} if payload is None else payload
    return f"{b64({'alg': 'none'} if header is None else header)}.{b64(payload)}.{signature}"


def line(**event):
    return json.dumps(event).encode() + b"\n"


def message(text, **extra):
    return line(type="item.completed", item={"type": "agent_message", "text": text, **extra})


STARTED = line(type="turn.started")
COMPLETED = line(type="turn.completed")


class ResultCase(unittest.TestCase):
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
        self.prepare_worker()
        base = self.bin / "bwrap"
        base.rename(self.bin / "bwrap-base")
        base.write_text(WRAPPER)
        base.chmod(0o755)
        (self.bin / "jq").write_text(JQ)
        (self.bin / "jq").chmod(0o755)
        self.auth = self.home / ".codex/auth.json"
        self.report = self.home / "report"
        self.kept = self.home / "kept"
        self.kept.mkdir()
        self.env.update(
            FAKE_BASE_BWRAP=str(self.bin / "bwrap-base"),
            FAKE_HOST_AUTH=str(self.auth),
            FAKE_REPORT=str(self.report),
            TMPDIR=str(self.kept),
        )

    def write_login(self, access=None, **tokens):
        data = {
            "tokens": {"access_token": token() if access is None else access, "refresh_token": "RT", **tokens},
            "last_refresh": "2020-01-01T00:00:00Z",
            "extra": {"kept": [1, 2]},
        }
        self.auth.write_text(json.dumps(data))

    def launch(self, tool, result=None, code=0, mode="review", **env):
        """Run one launcher; the fixture result is a file, so it can hold invalid bytes."""
        saved = self.env
        self.env = saved | env | {"FAKE_EXIT": str(code)}
        if result is not None:
            fixture = self.home / "fixture-result"
            fixture.write_bytes(result)
            self.env["FAKE_RESULT"] = str(fixture)
        try:
            extra = (self.brief,) if mode == "task" else ()
            result = self.script(f"{tool}.sh", mode, self.tree, *extra, check=False)
            result.stderr = result.stderr.replace(NO_BUDGET.format(tool), "")
            result.stderr = re.sub(r"\w+\.sh: warning: \d+ uncommitted paths[^\n]*\n", "", result.stderr)
            return result
        finally:
            self.env = saved

    def codex(self, *events, code=0, **kwargs):
        return self.launch("codex", b"".join(events), code, **kwargs)

    def agy(self, result, code=0, **kwargs):
        body = result if isinstance(result, bytes) else json.dumps(result).encode()
        return self.launch("agy", body, code, **kwargs)

    def assert_failed(self, result, text, stdout=""):
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(text, result.stderr)
        self.assertEqual(result.stdout, stdout)


class CodexLogin(ResultCase):
    def test_valid_login_is_copied_without_the_refresh_token(self):
        self.write_login()
        before = self.auth.read_bytes()
        result = self.codex(STARTED, message("done"), COMPLETED)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.report.read_text().splitlines(),
            [
                "same access token: yes",
                "empty refresh token: yes",
                "new last_refresh: yes",
                "mode 600: yes",
                "directory mode 700: yes",
                "other fields kept: yes",
            ],
        )
        self.assertEqual(self.auth.read_bytes(), before)
        self.assertNotIn("RT", result.stdout + result.stderr)

    def test_unusable_logins_are_refused_before_the_box_starts(self):
        now = time.time()
        timeout = 1800
        good = token()
        parts = good.split(".")
        cases = {
            "expired": token({"exp": now - 10}),
            "soon expiring": token({"exp": now + timeout + 500}),
            "no exp": token({"iss": "x"}),
            "string exp": token({"exp": str(now + 10800)}),
            "boolean exp": token({"exp": True}),
            "huge exp": token({"exp": 1e30}),
            "infinite exp": None,
            "milliseconds": token({"exp": (now + 10800) * 1000}),
            "two parts": ".".join(parts[:2]),
            "four parts": good + ".more",
            "bad character": good + "+",
            "trailing newline": good + "\n",
            "empty part": f"{parts[0]}..{SECRET}",
            "payload not base64": f"{parts[0]}.!!!.{SECRET}",
            "payload not JSON": f"{parts[0]}.{b64(b'plain text')}.{SECRET}",
            "payload not object": token([1, 2]),
            "header not object": token(header=[1]),
            "access token not a string": 7,
        }
        for name, access in cases.items():
            with self.subTest(name):
                self.report.unlink(missing_ok=True)
                if name == "infinite exp":
                    access = f"{parts[0]}.{b64(b'{\"exp\": 1e999}')}.{SECRET}"
                self.write_login(access)
                self.refused(self.codex(STARTED, message("done"), COMPLETED))
        for name, body in {
            "no tokens": {"last_refresh": "x"},
            "tokens not an object": {"tokens": []},
            "no access token": {"tokens": {"refresh_token": "RT"}},
            "not an object": [],
            "two documents": None,
            "not JSON": None,
        }.items():
            with self.subTest(name):
                text = {"two documents": json.dumps({"tokens": {"access_token": good}}) * 2,
                        "not JSON": "{"}.get(name) or json.dumps(body)
                self.auth.write_text(text)
                self.refused(self.codex(STARTED, message("done"), COMPLETED))
        with self.subTest("missing"):
            self.auth.unlink()
            self.refused(self.codex(STARTED, message("done"), COMPLETED))
        with self.subTest("jq fails"):
            self.write_login()
            self.refused(self.codex(STARTED, message("done"), COMPLETED, FAKE_JQ_FAIL="login"))

    def refused(self, result):
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stderr, REFRESH_LINE)
        self.assertEqual(result.stdout, "")
        self.assertFalse(self.report.exists(), "the box started")


class CodexResult(ResultCase):
    def setUp(self):
        super().setUp()
        self.write_login()

    def test_final_answer_of_the_last_completed_turn(self):
        result = self.codex(
            STARTED,
            message("old answer"),
            COMPLETED,
            b"not json\n[1]\n{\"type\": 3}\n\n",
            STARTED,
            message("thinking aloud", phase="commentary"),
            message("the answer", phase="final_answer"),
            message("more commentary", phase="commentary"),
            COMPLETED,
        )
        self.assertEqual((result.returncode, result.stdout), (0, "the answer\n"), result.stderr)
        self.assertEqual(result.stderr, "codex.sh: model gpt-6.1-terra, tier general, effort medium\n")

    def test_null_phase_counts_as_final(self):
        result = self.codex(STARTED, message("plain", phase=None), COMPLETED)
        self.assertEqual((result.returncode, result.stdout), (0, "plain\n"), result.stderr)

    def test_invalid_byte_becomes_a_replacement_character(self):
        raw = b'{"type":"item.completed","item":{"type":"agent_message","text":"bad \xff byte"}}\n'
        result = self.codex(STARTED, raw, COMPLETED)
        self.assertEqual((result.returncode, result.stdout), (0, "bad \ufffd byte\n"), result.stderr)

    def test_recovered_error_is_a_warning(self):
        result = self.codex(
            STARTED,
            line(type="error", message="stream dropped"),
            line(type="error"),
            message("recovered"),
            COMPLETED,
        )
        self.assertEqual((result.returncode, result.stdout), (0, "recovered\n"), result.stderr)
        self.assertEqual(
            result.stderr,
            "codex.sh: model gpt-6.1-terra, tier general, effort medium\n"
            "codex.sh: warning: stream dropped\ncodex.sh: warning: error\n",
        )

    def test_failures(self):
        failed = line(type="turn.failed", error={"message": "model overloaded"})
        cases = {
            "turn.failed": ([STARTED, message("x"), COMPLETED, STARTED, failed], "turn.failed: model overloaded"),
            "turn.failed with a plain error": (
                [STARTED, message("x"), line(type="turn.failed", error="boom")], "turn.failed: boom"),
            "failed before a completion": ([STARTED, failed, message("x"), COMPLETED], "run failed"),
            "error after the last completion": (
                [STARTED, message("x"), COMPLETED, line(type="error", message="late")], "error: late"),
            "no completed turn": ([STARTED, message("x")], "last turn event: turn.started"),
            "no events": ([], "last turn event: none"),
            "empty answer": ([STARTED, message(""), COMPLETED], "run failed"),
            "blank answer": ([STARTED, message(" \n\t"), COMPLETED], "run failed"),
            "non-text answer": ([STARTED, message(7), COMPLETED], "run failed"),
            "no answer": ([STARTED, COMPLETED], "run failed"),
            "answer of an earlier turn": ([STARTED, message("x"), COMPLETED, STARTED, COMPLETED], "run failed"),
            "commentary only": ([STARTED, message("x", phase="commentary"), COMPLETED], "run failed"),
        }
        for name, (events, text) in cases.items():
            with self.subTest(name):
                self.assert_failed(self.codex(*events), text)

    def test_nonzero_exit_and_timeouts(self):
        good = (STARTED, message("done"), COMPLETED)
        self.assert_failed(self.codex(*good, code=3), "run failed (exit 3, last turn event: turn.completed)")
        result = self.codex(*good, code=124)
        self.assert_failed(result, "codex.sh: timed out after 30m\n")
        self.assertIn("run failed (exit 124", result.stderr)
        result = self.codex(*good, code=137)
        self.assert_failed(result, "timed out or killed by the memory budget")
        self.assertIn("run failed (exit 137", result.stderr)

    def test_fixed_review_texts(self):
        for text in (INTERRUPTED, FAILED_TEXT):
            with self.subTest(text):
                self.assert_failed(self.codex(STARTED, message(text), COMPLETED), f"codex.sh: {text}\n")
        task = self.codex(STARTED, message(FAILED_TEXT), COMPLETED, mode="task")
        self.assertEqual((task.returncode, task.stdout), (0, FAILED_TEXT + "\n"), task.stderr)


class AgyResult(ResultCase):
    def test_success_prints_the_response(self):
        result = self.agy({"status": "SUCCESS", "response": "all done", "denied_actions": []})
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "all done\n", "agy.sh: model gemini-4-hydrogen-medium, tier general, effort medium\n"))
        for extra in ({}, {"denied_actions": None}):
            result = self.agy({"status": "SUCCESS", "response": "ok", **extra})
            self.assertEqual((result.returncode, result.stdout), (0, "ok\n"), result.stderr)

    def test_failures(self):
        good = {"status": "SUCCESS", "response": "text"}
        cases = {
            "other status": (good | {"status": "ERROR"}, 0, 'status "ERROR", denied null'),
            "no status": ({"response": "text"}, 0, "status null"),
            "denied action": (good | {"denied_actions": [{"tool": "x"}]}, 0, 'denied [{"tool":"x"}]'),
            "denied not a list": (good | {"denied_actions": "x"}, 0, 'denied "x"'),
            "blank response": (good | {"response": "  \n"}, 0, "run failed: exit 0"),
            "empty response": (good | {"response": ""}, 0, "run failed: exit 0"),
            "no response": ({"status": "SUCCESS"}, 0, "run failed: exit 0"),
            "non-text response": (good | {"response": 5}, 0, "run failed: exit 0"),
            "nonzero exit": (good, 3, "run failed: exit 3, status \"SUCCESS\", denied null"),
        }
        for name, (result, code, text) in cases.items():
            with self.subTest(name):
                stdout = result["response"] + "\n" if isinstance(result.get("response"), str) else ""
                self.assert_failed(self.agy(result, code), text, stdout)

    def test_no_json_result(self):
        for name, body in {
            "invalid JSON": b"{not json",
            "empty": b"",
            "array": b"[1]",
            "string": b'"text"',
            "null": b"null",
            "two documents": b'{"status":"SUCCESS","response":"a"}\n{"status":"SUCCESS","response":"b"}\n',
            "trailing text": b'{"status":"SUCCESS","response":"a"} x',
        }.items():
            with self.subTest(name):
                self.assert_failed(self.agy(body, 2), "agy.sh: agy gave no JSON result (exit 2)\n")

    def test_invalid_byte_in_the_response(self):
        raw = b'{"status":"SUCCESS","response":"a \xff b"}'
        result = self.agy(raw)
        self.assertEqual((result.returncode, result.stdout), (0, "a \ufffd b\n"), result.stderr)


class PatchAfterFailure(ResultCase):
    def task(self, tool, **kwargs):
        patches = lambda: list(self.kept.glob("*.patch"))  # noqa: E731
        self.assertEqual(patches(), [])
        result = self.launch(tool, mode="task", **kwargs)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("patch not applied, kept in", result.stderr)
        self.assertEqual(len(patches()), 1)
        self.assertIn("greeting.txt", patches()[0].read_text())
        self.assertFalse((self.tree / "greeting.txt").exists())
        patches()[0].unlink()
        return result

    def test_failed_result_still_returns_the_patch(self):
        self.write_login()
        bad = b"".join((STARTED, message("x"), line(type="turn.failed")))
        result = self.task("codex", result=bad)
        self.assertIn("turn.failed", result.stderr)
        result = self.task("agy", result=b'{"status":"ERROR","response":"x"}')
        self.assertIn("run failed", result.stderr)

    def test_parser_failure_still_returns_the_patch(self):
        self.write_login()
        good_codex = b"".join((STARTED, message("done"), COMPLETED))
        self.task("codex", result=good_codex, FAKE_JQ_FAIL="result")
        self.task("agy", result=b'{"status":"SUCCESS","response":"done"}', FAKE_JQ_FAIL="result")

    def test_good_result_applies_the_patch(self):
        self.write_login()
        result = self.launch("agy", b'{"status":"SUCCESS","response":"done"}', mode="task")
        self.assertEqual((result.returncode, result.stdout), (0, "done\n"), result.stderr)
        self.assertEqual((self.tree / "greeting.txt").read_text(), "hello\n")


if __name__ == "__main__":
    unittest.main()
