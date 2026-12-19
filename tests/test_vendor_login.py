"""Exercise the vendor login check of `fleet init` with fake CLIs. No real CLI or login is ever run."""

import fcntl
import os
import pty
import select
import signal
import subprocess
import tempfile
import termios
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "vendor_login.sh"
FLEET = ROOT / "bin" / "fleet"

FAKE = """#!/bin/sh
echo "$*" >> "$FAKE_LOG"
state=$(cat "$FAKE_STATE/$FAKE_NAME" 2>/dev/null || echo out)
case "$*" in
    "auth status" | "login status" | "login --status")
        echo "SECRET-ACCOUNT"
        echo "SECRET-ACCOUNT" >&2
        case "$state" in
            hang) exec sleep 30 ;;
            in) exit 0 ;;
            fail) exit 3 ;;
            *) exit 1 ;;
        esac ;;
    *) echo in > "$FAKE_STATE/$FAKE_NAME" ;;
esac
"""
COMMANDS = {"claude": "auth login", "codex": "login", "agy": "login"}


def own_terminal():
    """Make stdin the controlling terminal, or Ctrl-C sends no signal. A test run in the background ignores SIGINT."""
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    signal.signal(signal.SIGINT, signal.SIG_DFL)


class Login(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="fleet-login-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "state"
        self.state.mkdir()
        self.log = self.root / "log"
        self.log.touch()
        self.env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": str(self.root),
            "FAKE_LOG": str(self.log),
            "FAKE_STATE": str(self.state),
            "FLEET_LOGIN_TIMEOUT": "1",
        }
        for cli in COMMANDS:
            self.env[f"{cli.upper()}_BIN"] = str(self.root / "missing" / cli)

    def install(self, cli, state):
        path = self.root / "bin" / cli
        path.parent.mkdir(exist_ok=True)
        path.write_text(FAKE)
        path.chmod(0o755)
        (self.state / cli).write_text(state + "\n")
        self.env[f"{cli.upper()}_BIN"] = str(path)

    def run_script(self):
        # The fake reads FAKE_NAME from the environment, so give each CLI its own wrapper name.
        env = dict(self.env)
        for cli in COMMANDS:
            path = Path(env[f"{cli.upper()}_BIN"])
            if path.exists():
                wrapper = self.root / "wrap" / cli
                wrapper.parent.mkdir(exist_ok=True)
                wrapper.write_text(f'#!/bin/sh\nFAKE_NAME={cli} exec "{path}" "$@"\n')
                wrapper.chmod(0o755)
                env[f"{cli.upper()}_BIN"] = str(wrapper)
        return env

    def run_login(self):
        env = self.run_script()
        return subprocess.run(
            [str(SCRIPT)], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60
        )

    def calls(self):
        return self.log.read_text().splitlines()

    def test_missing_prints_the_install_command(self):
        r = self.run_login()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("claude: not installed. Install it with: curl -fsSL https://claude.ai/install.sh | bash", r.stdout)
        self.assertIn("codex: not installed", r.stdout)
        self.assertIn("agy: not installed", r.stdout)
        self.assertIn("No CLI is logged in", r.stdout)
        self.assertEqual(self.calls(), [])

    def test_logged_in_and_logged_out_without_a_terminal(self):
        self.install("claude", "in")
        self.install("codex", "out")
        r = self.run_login()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("claude: logged in", r.stdout)
        self.assertIn("codex: not logged in", r.stdout)
        self.assertIn("Log in later with: codex login", r.stdout)
        self.assertIn("Only one CLI is logged in, so reviews would not be independent", r.stdout)
        self.assertEqual(sorted(self.calls()), ["auth status", "login status"])

    def test_two_logged_in_says_nothing_about_independence(self):
        self.install("claude", "in")
        self.install("agy", "in")
        r = self.run_login()
        self.assertNotIn("independent", r.stdout)
        self.assertIn("agy: logged in", r.stdout)
        self.assertIn("login --status", self.calls())

    def test_failing_status_is_not_checked_and_not_counted(self):
        self.install("claude", "in")
        self.install("codex", "fail")
        r = self.run_login()
        self.assertIn("codex: could not check the login, so it is not counted", r.stdout)
        self.assertIn("Could not check: codex.", r.stdout)
        self.assertIn("Only one CLI is logged in", r.stdout)
        self.assertNotIn("Log in later", r.stdout)

    def test_hanging_status_times_out(self):
        self.install("claude", "hang")
        started = time.monotonic()
        r = self.run_login()
        self.assertLess(time.monotonic() - started, 15)
        self.assertIn("claude: could not check the login", r.stdout)
        self.assertEqual(r.returncode, 0)

    def test_status_output_never_appears(self):
        for cli in COMMANDS:
            self.install(cli, "in")
        r = self.run_login()
        self.assertNotIn("SECRET", r.stdout + r.stderr)
        self.assertNotIn("independent", r.stdout)

    def terminal_run(self, answers, timeout=60):
        env = self.run_script()
        master, slave = pty.openpty()
        proc = subprocess.Popen([str(SCRIPT)], env=env, stdin=slave, stdout=slave, stderr=slave, close_fds=True)
        os.close(slave)
        os.write(master, answers.encode())
        out = b""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not select.select([master], [], [], 0.2)[0]:
                if proc.poll() is not None:
                    break
                continue
            try:
                chunk = os.read(master, 4096)
            except OSError:
                break
            if not chunk:
                break
            out += chunk
        proc.wait(timeout=10)
        os.close(master)
        return proc.returncode, out.decode()

    def test_login_runs_on_a_terminal_only_after_yes(self):
        for cli in COMMANDS:
            self.install(cli, "out")
        code, out = self.terminal_run("y\nn\nyes\n")
        self.assertEqual(code, 0, out)
        self.assertIn("Log in to Claude now? [y/N]", out)
        self.assertIn("Log in to Codex now? [y/N]", out)
        self.assertIn("Log in to Antigravity now? [y/N]", out)
        calls = self.calls()
        self.assertIn("auth login", calls)
        self.assertIn("login", calls)  # agy
        self.assertEqual(calls.count("login"), 1)  # codex said no
        self.assertIn("claude: logged in", out)
        self.assertIn("agy: logged in", out)
        self.assertIn("Log in later with: codex login", out)
        self.assertEqual((self.state / "codex").read_text().strip(), "out")
        self.assertNotIn("SECRET", out)

    def test_anything_else_than_yes_is_no(self):
        self.install("claude", "out")
        code, out = self.terminal_run("yep\n")
        self.assertEqual(code, 0, out)
        self.assertNotIn("auth login", self.calls())

    def test_failed_login_is_reported_and_the_script_goes_on(self):
        self.install("claude", "out")
        # This fake login does not log in: it changes nothing.
        path = Path(self.env["CLAUDE_BIN"])
        path.write_text(FAKE.replace('echo in > "$FAKE_STATE/$FAKE_NAME" ;;', "exit 4 ;;"))
        code, out = self.terminal_run("y\n")
        self.assertEqual(code, 0, out)
        self.assertIn("claude: login ended with status 4", out)
        self.assertIn("claude: still not logged in", out)

    def test_ctrl_c_ends_the_login_and_not_init(self):
        text = self.interrupt_init(at_prompt=False)
        self.assertIn("claude: still not logged in", text)

    def test_ctrl_c_at_the_prompt_is_no_and_not_a_failed_init(self):
        self.install("agy", "out")
        text = self.interrupt_init(at_prompt=True)
        self.assertIn("Log in later with: claude auth login", text)
        self.assertIn("Log in later with: agy login", text)
        self.assertNotIn("Antigravity now?", text)
        self.assertNotIn("auth login", self.calls())

    def interrupt_init(self, at_prompt):
        self.install("claude", "out")
        self.install("codex", "in")
        path = Path(self.env["CLAUDE_BIN"])
        path.write_text(FAKE.replace('echo in > "$FAKE_STATE/$FAKE_NAME" ;;', "echo WAITING; exec sleep 30 ;;"))
        repo = self.root / "repo"
        env = {**self.run_script(), "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}
        subprocess.run(["git", "init", "-qb", "trunk", str(repo)], env=env, check=True)
        master, slave = pty.openpty()
        proc = subprocess.Popen(
            [str(FLEET), "init"], cwd=repo, env=env, stdin=slave, stdout=slave, stderr=slave,
            start_new_session=True, preexec_fn=own_terminal,
        )
        os.close(slave)
        out, sent = b"", 0
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            if not select.select([master], [], [], 0.2)[0]:
                continue
            try:
                out += os.read(master, 4096)
            except OSError:
                break
            if sent == 0 and b"Log in to Claude now?" in out:
                os.write(master, b"\x03" if at_prompt else b"y\n")
                sent = 2 if at_prompt else 1
            elif sent == 1 and b"WAITING" in out:
                os.write(master, b"\x03")
                sent = 2
        os.close(master)
        text = out.decode()
        self.assertEqual(proc.wait(timeout=10), 0, text)
        self.assertEqual(sent, 2, text)
        self.assertIn("codex: logged in", text)
        self.assertTrue((repo / ".fleet/installed.json").is_file())
        return text


class Init(unittest.TestCase):
    def test_init_runs_the_check_after_the_files_and_keeps_its_status(self):
        with tempfile.TemporaryDirectory(prefix="fleet-login-init-") as tmp:
            root = Path(tmp)
            repo = root / "repo"
            repo.mkdir()
            env = {
                "PATH": "/usr/local/bin:/usr/bin:/bin",
                "HOME": str(root),
                "GIT_CONFIG_GLOBAL": "/dev/null",
                "GIT_CONFIG_SYSTEM": "/dev/null",
                "CLAUDE_BIN": "/nonexistent",
                "CODEX_BIN": "/nonexistent",
                "AGY_BIN": "/nonexistent",
            }
            subprocess.run(["git", "init", "-qb", "trunk"], cwd=repo, env=env, check=True)
            r = subprocess.run([str(FLEET), "init"], cwd=repo, env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue((repo / ".fleet" / "installed.json").exists())
            self.assertIn("claude: not installed", r.stdout)


if __name__ == "__main__":
    unittest.main()
