"""Exercise the login expiry check and the result check of scripts/claude.sh with a fake bwrap."""

import json
import re
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_setup  # noqa: E402  (imported as a module so that its tests are not collected twice)

LOGIN_MARKER = "SECRETVALUE"

# Stands in for bubblewrap: records what the box would get, edits the work copy in task mode, and
# prints the fixture result with the fixture exit status.
FAKE_BWRAP = r"""#!/bin/bash
args=("$@")
for i in "${!args[@]}"; do
    [[ "${args[i]}" != --chdir ]] || target=${args[i + 1]}
done
for ((i = 0; i < ${#args[@]} - 2; i++)); do
    case "${args[i]}" in
        --bind | --ro-bind)
            [[ "${args[i + 2]}" != "$target" || -n "${work-}" ]] || { work=${args[i + 1]}; flag=${args[i]}; }
            [[ "${args[i + 2]}" != "$HOME/.claude" ]] || cp -- "${args[i + 1]}/.credentials.json" "$FAKE_LOG/box-login"
            ;;
    esac
done
: >"$FAKE_LOG/started"
[[ "$flag" != --bind ]] || printf 'hello\n' >"$work/greeting.txt"
[[ ! -e "$FAKE_LOG/result" ]] || cat -- "$FAKE_LOG/result"
exit "$(cat -- "$FAKE_LOG/status")"
"""

# Wraps jq: on its first read of a login copy it logs what it reads, then replaces the original login.
FAKE_JQ = r"""#!/bin/bash
for arg; do
    if [[ "$arg" == */.credentials.json && ! -e "$FAKE_LOG/swapped" ]]; then
        cp -- "$arg" "$FAKE_LOG/jq-read"
        cp -- "$FAKE_LOG/replacement" "$HOME/.claude/.credentials.json"
        : >"$FAKE_LOG/swapped"
    fi
done
exec /usr/bin/jq "$@"
"""


def success(**changes):
    result = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "result": "done",
        "permission_denials": [],
    }
    result.update(changes)
    return result


def login(expires_in=None, nested=True, unit=1000):
    body = {"claudeAiOauth": {"accessToken": LOGIN_MARKER}}
    if expires_in is not None:
        at = int((time.time() + expires_in) * unit)
        if nested:
            body["claudeAiOauth"]["expiresAt"] = at
        else:
            body["expiresAt"] = at
    return json.dumps(body)


class ClaudeLauncher(unittest.TestCase):
    object_format = "sha1"
    setUp_repo = test_setup.PortableSetup.setUp
    run_command = test_setup.PortableSetup.run_command
    git = test_setup.PortableSetup.git
    script = test_setup.PortableSetup.script
    create_worktree = test_setup.PortableSetup.create_worktree

    def setUp(self):
        self.setUp_repo()
        scratch = tempfile.TemporaryDirectory(prefix="claude-launcher-")
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)
        self.log = self.scratch / "log"
        self.log.mkdir()
        self.kept = self.scratch / "kept"
        self.kept.mkdir()
        self.env.update(FAKE_LOG=str(self.log), TMPDIR=str(self.kept), LANG="C.UTF-8")
        self.create_worktree()
        (self.tree / "feature.txt").write_text("feature\n")
        self.git("add", "feature.txt", cwd=self.tree)
        self.git("commit", "-qm", "Feature", cwd=self.tree)
        (self.bin / "claude").write_text("#!/bin/sh\nexit 99\n")
        (self.bin / "claude").chmod(0o755)
        self.install("bwrap", FAKE_BWRAP)
        self.write_login(login())

    def install(self, name, text):
        path = self.bin / name
        path.write_text(text)
        path.chmod(0o755)

    def write_login(self, text):
        path = self.home / ".claude/.credentials.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def launch(self, result=None, status=0, mode="review", timeout=None):
        if result is not None:
            text = result if isinstance(result, str) else json.dumps(result)
            (self.log / "result").write_text(text, encoding="utf-8")
        (self.log / "status").write_text(str(status))
        if timeout:
            self.env["CLAUDE_TIMEOUT"] = timeout
        args = (self.tree, self.brief) if mode == "task" else (self.tree,)
        out = self.script("claude.sh", mode, *args, check=False)
        self.assertEqual(self.git("status", "--porcelain", cwd=self.repo).count("\n"), 0)
        return out

    @property
    def started(self):
        return (self.log / "started").exists()

    def assert_refused(self, out, pattern):
        self.assertEqual(out.returncode, 2, out.stderr)
        self.assertRegex(out.stderr, pattern)
        self.assertEqual(out.stdout, "")
        self.assertNotIn(LOGIN_MARKER, out.stdout + out.stderr)
        self.assertFalse(self.started)
        self.assertEqual(len(out.stderr.strip().splitlines()), 1, out.stderr)

    def assert_failed(self, out, *parts):
        self.assertEqual(out.returncode, 1, out.stderr)
        for part in parts:
            self.assertIn(part, out.stderr)

    # 1
    def test_valid_logins_start(self):
        cases = {
            "milliseconds": login(7200),
            "seconds": login(7200, unit=1),
            "top level": login(7200, nested=False),
            "no expiry": login(),
            "empty nested": '{"claudeAiOauth":{},"expiresAt":%d}' % (time.time() * 1000 + 7.2e6),
            "empty oauth object, no expiry": "{}",
        }
        for name, text in cases.items():
            with self.subTest(name):
                (self.log / "started").unlink(missing_ok=True)
                self.write_login(text)
                out = self.launch(success())
                self.assertEqual((out.returncode, out.stdout), (0, "done\n"), out.stderr)
                self.assertTrue(self.started)

    # 2
    def test_short_or_expired_login_is_refused_with_minutes(self):
        for name, seconds, pattern in (
            ("expired", -86400, r"expire in 0m \(need 40m\); run 'claude auth login'"),
            ("short", 1800, r"expire in (29|30)m \(need 40m\)"),
            ("just under", 2300, r"expire in (37|38)m \(need 40m\)"),
        ):
            with self.subTest(name):
                self.write_login(login(seconds))
                self.assert_refused(self.launch(success()), "claude.sh: OAuth credentials " + pattern)
        self.write_login(login(1000))
        self.assert_refused(self.launch(success(), timeout="2h"), r"\(need 130m\)")
        self.write_login(login(60, nested=False, unit=1))
        self.assert_refused(self.launch(success()), r"expire in (0|1)m")

    # 3
    def test_unusable_logins_are_refused_without_quoting_them(self):
        s = LOGIN_MARKER
        cases = {
            "invalid": '{"claudeAiOauth":{"accessToken":"%s"' % s,
            "empty": "",
            "two documents": '{"a":"%s"}\n{"b":1}' % s,
            "array": '["%s"]' % s,
            "string": '"%s"' % s,
            "text expiry": '{"claudeAiOauth":{"expiresAt":"%s"}}' % s,
            "numeric text expiry": '{"claudeAiOauth":{"expiresAt":"99999999999","k":"%s"}}' % s,
            "boolean expiry": '{"claudeAiOauth":{"expiresAt":false,"k":"%s"}}' % s,
            "true expiry": '{"expiresAt":true,"k":"%s"}' % s,
            "object expiry": '{"claudeAiOauth":{"expiresAt":{"k":"%s"}}}' % s,
            "nan expiry": '{"claudeAiOauth":{"expiresAt":nan,"k":"%s"}}' % s,
            "oauth is text": '{"claudeAiOauth":"%s"}' % s,
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.write_login(text)
                out = self.launch(success())
                self.assert_refused(
                    out, r"^claude\.sh: (invalid credentials JSON|unexpected expiresAt) in .*\.credentials\.json$"
                )
                self.assertIn(str(self.home / ".claude/.credentials.json"), out.stderr)

    # 4
    def test_successful_result_is_printed_intact(self):
        text = "line one\n\u00e9\u4e2d\u6587 \U0001f600\nlast"
        compact = json.dumps(success(result=text), ensure_ascii=False)
        pretty = json.dumps(success(result=text), indent=2)
        cases = {
            "compact": compact,
            "ascii escapes": json.dumps(success(result=text)),
            "indented": pretty,
            "warning before": "warning: slow disk\n" + compact + "\n",
            "blank after": compact + "\n\n  \n",
            "number line before": "42\n" + compact,
        }
        for name, body in cases.items():
            with self.subTest(name):
                out = self.launch(body)
                self.assertEqual((out.returncode, out.stdout), (0, text + "\n"), out.stderr)
                self.assertNotIn("claude.sh: run failed", out.stderr)
        # grep must not drop a result line with a byte that is not UTF-8.
        body = b"warning: slow disk\n" + json.dumps(success(result="a ? b")).encode().replace(b"?", b"\xff") + b"\n"
        (self.log / "result").write_bytes(body)
        out = self.launch()
        self.assertEqual((out.returncode, out.stdout), (0, "a \ufffd b\n"), out.stderr)

    # 5
    def test_failed_results_exit_1_with_the_reason(self):
        two = json.dumps(success()) + " " + json.dumps(success())
        for name, body in {
            "no JSON": "plain text\n",
            "empty": "",
            "several on one line": two,
            "pretty printed pair": json.dumps(success(), indent=1) * 2,
            "array": "[1]",
            "string": '"done"',
            "truncated": '{"type":"result"',
        }.items():
            with self.subTest(name):
                out = self.launch(body)
                self.assert_failed(out, "claude.sh: claude gave no JSON object result (exit 0)")
                self.assertEqual(out.stdout, "")
        out = self.launch(success(), status=3)
        self.assertEqual(out.stdout, "done\n")
        self.assert_failed(out, "run failed: exit=3, subtype=\"success\"")
        out = self.launch("noise", status=7)
        self.assert_failed(out, "no JSON object result (exit 7)")

    def test_each_failing_field_fails_the_run(self):
        base = success()
        drop = lambda key: {k: v for k, v in base.items() if k != key}  # noqa: E731
        cases = {
            "type": success(type="assistant"),
            "type missing": drop("type"),
            "subtype": success(subtype="error_max_turns"),
            "is_error": success(is_error=True),
            "is_error missing": drop("is_error"),
            "is_error null": success(is_error=None),
            "api_error_status": success(api_error_status=529),
            "api_error_status text": success(api_error_status="overloaded"),
            "api_error_status false": success(api_error_status=False),
            "permission_denials": success(permission_denials=[{"tool_name": "Bash"}]),
            "permission_denials object": success(permission_denials={}),
            "permission_denials text": success(permission_denials=""),
            "result missing": drop("result"),
            "result empty": success(result=""),
            "result blank": success(result=" \n\t"),
            "result number": success(result=5),
        }
        for name, result in cases.items():
            with self.subTest(name):
                out = self.launch(result)
                self.assert_failed(out, "claude.sh: run failed: exit=0, subtype=", "is_error=", "api_error_status=",
                                   "terminal_reason=", "permission_denials=")
                expected = result["result"] + "\n" if isinstance(result.get("result"), str) and result["result"] else ""
                self.assertEqual(out.stdout, expected)
        self.assertEqual(self.launch(drop("permission_denials")).returncode, 0)
        self.assertEqual(self.launch(success(permission_denials=None)).returncode, 0)
        self.assertEqual(self.launch(success(api_error_status=None)).returncode, 0)

    def test_nan_in_a_field_is_not_null(self):
        body = json.dumps(success()).replace('"is_error": false', '"is_error": false, "api_error_status": NaN')
        self.assertIn("NaN", body)
        self.assertEqual(self.launch(body).returncode, 1)
        out = self.launch(body.replace("NaN", "nan"))
        self.assert_failed(out, "api_error_status=null")

    def test_failure_line_has_compact_json_values(self):
        out = self.launch(success(is_error=True, subtype="error", terminal_reason="max_turns",
                                  permission_denials=[{"a": 1}], api_error_status=500))
        self.assert_failed(
            out,
            'exit=0, subtype="error", is_error=true, api_error_status=500, terminal_reason="max_turns", '
            'permission_denials=[{"a":1}]',
        )

    def test_read_error_after_a_good_line_fails_the_run(self):
        self.install("grep", """#!/bin/bash
[[ "$1" != -av ]] || { /usr/bin/grep "$@"; exit 2; }
exec /usr/bin/grep "$@"
""")
        out = self.launch("warning\n" + json.dumps(success()))
        self.assertNotEqual(out.returncode, 0)
        self.assertEqual(out.stdout, "")

    # 6
    def test_timeout_prints_its_line(self):
        for status in (124, 137):
            with self.subTest(status):
                out = self.launch(success(), status=status, timeout="2m")
                self.assert_failed(out, f"claude.sh: timed out after 2m (exit {status})")
                out = self.launch("", status=status, timeout="2m")
                self.assert_failed(out, f"timed out after 2m (exit {status})", "no JSON object result")

    # 7
    def test_replaced_login_cannot_reach_the_box_unchecked(self):
        self.install("jq", FAKE_JQ)
        orig = login(7200).replace(LOGIN_MARKER, "ORIGINAL")
        self.write_login(orig)
        (self.log / "replacement").write_text(login(7200).replace(LOGIN_MARKER, "SWAPPED"))
        out = self.launch(success())
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue((self.log / "swapped").exists())
        self.assertEqual((self.log / "jq-read").read_text(), orig)
        self.assertEqual((self.log / "box-login").read_text(), orig)

    def test_replaced_login_that_expires_cannot_be_hidden_by_the_original(self):
        self.install("jq", FAKE_JQ)
        self.write_login(login(-60))
        (self.log / "replacement").write_text(login(7200))
        self.assert_refused(self.launch(success()), r"expire in 0m")

    # 8
    def test_task_patch_still_returns_after_a_failed_or_unparsed_result(self):
        out = self.launch(success(), mode="task")
        self.assertEqual((out.returncode, out.stdout), (0, "done\n"), out.stderr)
        greeting = self.tree / "greeting.txt"
        self.assertEqual(greeting.read_text(), "hello\n")
        greeting.unlink()
        for name, result in {
            "failed result": success(is_error=True),
            "parser failure": "not json at all",
            "permission denial": success(permission_denials=[{"tool_name": "Write"}]),
        }.items():
            with self.subTest(name):
                for old in self.kept.glob("*.patch"):
                    old.unlink()
                out = self.launch(result, mode="task")
                self.assertEqual(out.returncode, 1, out.stderr)
                self.assertIn("patch not applied, kept in", out.stderr)
                self.assertFalse(greeting.exists())
                patches = list(self.kept.glob("*.patch"))
                self.assertEqual(len(patches), 1)
                self.assertIn("greeting.txt", patches[0].read_text())
                self.assertRegex(out.stderr, re.escape(str(patches[0])))


class ClaudeLauncherSha256(ClaudeLauncher):
    """Only the patch depends on the object format; the login and result checks do not."""

    object_format = "sha256"


_kept = ClaudeLauncher.test_task_patch_still_returns_after_a_failed_or_unparsed_result.__name__
for _name in dir(ClaudeLauncher):
    if _name.startswith("test") and _name != _kept:
        setattr(ClaudeLauncherSha256, _name, None)


if __name__ == "__main__":
    unittest.main()
