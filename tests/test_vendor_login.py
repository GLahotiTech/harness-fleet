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
echo "@NAME@ $*" >> "$FAKE_LOG"
state=$(cat "$FAKE_STATE/@NAME@" 2>/dev/null || echo out)
case "$*" in
    "auth status" | "login status" | "login --status")
        echo "SECRET-ACCOUNT"
        echo "SECRET-ACCOUNT" >&2
        [ "@NAME@" != claude ] || [ -z "$CLAUDE_CODE_OAUTH_TOKEN" ] || exit 0
        case "$state" in
            hang) exec sleep 30 ;;
            in) exit 0 ;;
            fail) exit 3 ;;
            *) exit 1 ;;
        esac ;;
    *) echo in > "$FAKE_STATE/@NAME@" ;;
esac
"""
# Stands in for every download, so that no test can run a real vendor installer. The "installer" it prints
# copies a prepared CLI to ~/.local/bin.
FAKE_CURL = """#!/bin/sh
echo "curl $*" >> "$FAKE_LOG"
case "$*" in *claude*) cli=claude ;; *chatgpt*) cli=codex ;; *) cli=agy ;; esac
[ -d "$FAKE_OFFER/$cli" ] || exit 22
echo "mkdir -p '$HOME/.local/bin' && cp -r '$FAKE_OFFER/$cli' '$HOME/$cli-release' && ln -s '$HOME/$cli-release/bin/$cli' '$HOME/.local/bin/$cli'"
"""
COMMANDS = {"claude": "auth login", "codex": "login", "agy": "login"}
LOGINS = {"claude": ".claude/.credentials.json", "codex": ".codex/auth.json", "agy": ".gemini/antigravity-cli/antigravity-oauth-token"}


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
        (self.root / "fake").mkdir()
        curl = self.root / "fake/curl"
        curl.write_text(FAKE_CURL)
        curl.chmod(0o755)
        self.env = {
            "PATH": f"{self.root}/fake:/usr/local/bin:/usr/bin:/bin",
            "HOME": str(self.root),
            "FAKE_LOG": str(self.log),
            "FAKE_STATE": str(self.state),
            "FAKE_OFFER": str(self.root / "offer"),
            "FLEET_LOGIN_TIMEOUT": "1",
        }

    def release(self, cli, parent):
        """A fake release of cli below parent, with the login file that the workers copy."""
        path = self.root / parent / cli / "bin" / cli
        path.parent.mkdir(parents=True)
        for name in [cli] + ["codex-exec-server"] * (cli == "codex"):
            path.with_name(name).write_text(FAKE.replace("@NAME@", cli))
            path.with_name(name).chmod(0o755)
        login = self.root / LOGINS[cli]
        login.parent.mkdir(parents=True, exist_ok=True)
        login.write_text('{"tokens": {"access_token": "x"}}')
        return path

    def install(self, cli, state):
        self.env[f"{cli.upper()}_BIN"] = str(self.release(cli, "installed"))
        (self.state / cli).write_text(state + "\n")

    def run_login(self, *args, **env):
        return subprocess.run(
            [str(SCRIPT), *args], env={**self.env, **env}, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60
        )

    def calls(self):
        return self.log.read_text().splitlines()

    def test_nothing_installed_prints_the_commands_and_runs_none(self):
        r = self.run_login()
        self.assertEqual(r.returncode, 0, r.stderr)
        for cli in ("Claude Code", "Codex", "Antigravity"):
            self.assertRegex(r.stdout, rf"(?m)^  {cli} +not installed$")
        self.assertIn("Install Claude Code later with: curl -fsSL https://claude.ai/install.sh | bash", r.stdout)
        self.assertIn("No harness is logged in", r.stdout)
        self.assertEqual(self.calls(), [])

    def test_one_logged_in_and_one_logged_out_without_a_terminal(self):
        self.install("claude", "in")
        self.install("codex", "out")
        r = self.run_login()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout, r"(?m)^  Claude Code +logged in$")
        self.assertRegex(r.stdout, r"(?m)^  Codex +not logged in$")
        self.assertIn("Log in later with: codex login", r.stdout)
        self.assertIn("Only Claude Code is logged in. Fleet works, but", r.stdout)
        self.assertEqual(sorted(self.calls()), ["claude auth status", "codex login status"])

    def test_antigravity_alone_has_two_model_families(self):
        self.install("agy", "in")
        r = self.run_login()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Only Antigravity is logged in. Its Gemini and Claude models can review each other", r.stdout)
        self.assertNotIn("second harness", r.stdout)

    def test_two_are_complete_and_the_third_is_one_line(self):
        self.install("claude", "in")
        self.install("agy", "in")
        r = self.run_login()
        self.assertIn("Optional: add Codex with: fleet init codex", r.stdout)
        self.assertIn("Logged in: Claude Code and Antigravity. They can review each other.", r.stdout)
        self.assertNotIn("curl", r.stdout)

    def test_failing_and_hanging_status_do_not_count(self):
        self.install("claude", "hang")
        self.install("codex", "fail")
        started = time.monotonic()
        r = self.run_login()
        self.assertLess(time.monotonic() - started, 15)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.count("installed, could not check the login"), 2)
        self.assertIn("No harness is logged in", r.stdout)

    def test_status_output_never_appears(self):
        for cli in COMMANDS:
            self.install(cli, "in")
        r = self.run_login()
        self.assertNotIn("SECRET", r.stdout + r.stderr)
        self.assertIn("Logged in: Claude Code, Codex and Antigravity.", r.stdout)

    def test_a_login_the_workers_cannot_use_does_not_count(self):
        for cli in COMMANDS:
            self.install(cli, "in")
        (self.root / LOGINS["claude"]).unlink()
        (self.root / LOGINS["codex"]).write_text('{"OPENAI_API_KEY": "SECRET", "tokens": null}')
        (self.root / LOGINS["agy"]).unlink()
        r = self.run_login()
        self.assertEqual(r.stdout.count("not one that Fleet's workers can use"), 3)
        self.assertIn("No harness is logged in", r.stdout)
        self.assertNotIn("SECRET", r.stdout + r.stderr)

    def test_claude_worker_token_counts_and_wins_over_a_login(self):
        self.install("claude", "out")
        (self.root / LOGINS["claude"]).unlink()
        token = self.root / ".claude/worker-oauth-token"
        token.write_text("SECRET-TOKEN\n")
        r = self.run_login("claude")
        self.assertRegex(r.stdout, r"(?m)^  Claude Code +logged in$")
        self.assertIn(f"Fleet uses the token in {token}", r.stdout)
        self.assertNotIn("SECRET", r.stdout + r.stderr)
        token.write_text("")
        self.assertIn("Token file is empty", self.run_login().stdout)

    def test_codex_binary_with_another_name_is_accepted_like_in_the_launcher(self):
        self.install("codex", "in")
        path = Path(self.env["CODEX_BIN"])
        self.env["CODEX_BIN"] = str(path.rename(path.with_name("codex-x86")))
        self.assertRegex(self.run_login().stdout, r"(?m)^  Codex +logged in$")

    def test_unusable_codex_and_wrong_override_get_the_remedy_and_no_offer(self):
        self.install("codex", "in")
        Path(self.env["CODEX_BIN"]).with_name("codex-exec-server").unlink()
        code, out = self.terminal_run("", CLAUDE_BIN="/nope", AGY_BIN="/nope")
        self.assertEqual(code, 0, out)
        self.assertIn("has no codex-exec-server", out)
        self.assertIn("CLAUDE_BIN is set to /nope", out)
        self.assertNotIn("[y/N]", out)

    def terminal_run(self, answers, *args, timeout=60, **env):
        env = {**self.env, **env}
        master, slave = pty.openpty()
        proc = subprocess.Popen([str(SCRIPT), *args], env=env, stdin=slave, stdout=slave, stderr=slave, close_fds=True)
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
        code, out = self.terminal_run("y\n\nyes\n")
        self.assertEqual(code, 0, out)
        for cli in ("Claude Code", "Codex", "Antigravity"):
            self.assertIn(f"Log in to {cli} now? [y/N]", out)
        self.assertIn("claude auth login", self.calls())
        self.assertIn("agy login", self.calls())
        self.assertNotIn("codex login", self.calls())  # Enter means no
        self.assertIn("Log in later with: codex login", out)
        self.assertIn("Logged in: Claude Code and Antigravity.", out)
        self.assertNotIn("SECRET", out)

    def test_anything_else_than_yes_is_no(self):
        for cli in COMMANDS:
            self.install(cli, "out")
        # \x04 is Ctrl-D.
        code, out = self.terminal_run("yep\n\x04n\n")
        self.assertEqual(code, 0, out)
        self.assertEqual(out.count("[y/N]"), 3)
        self.assertFalse([c for c in self.calls() if "status" not in c.lower()], self.calls())

    def test_nothing_is_asked_with_no_input_or_ci(self):
        self.install("claude", "out")
        for args, env in ((["--no-input"], {}), ([], {"CI": "true"})):
            with self.subTest(args=args, env=env):
                code, out = self.terminal_run("", *args, **env)
                self.assertEqual(code, 0, out)
                self.assertNotIn("[y/N]", out)

    def test_install_after_yes_then_login_and_stop_at_two(self):
        self.install("claude", "in")
        self.release("codex", "offer")
        code, out = self.terminal_run("y\ny\n")
        self.assertEqual(code, 0, out)
        self.assertIn("curl -fsSL https://chatgpt.com/codex/install.sh | sh", out)
        self.assertIn("codex login", self.calls())
        self.assertIn("Optional: add Antigravity with: fleet init agy", out)
        self.assertIn("Logged in: Claude Code and Codex.", out)

    def test_failed_download_is_not_a_success(self):
        code, out = self.terminal_run("y\n", "agy")
        self.assertEqual(code, 0, out)
        self.assertIn("agy: the installer ended with status 22", out)
        self.assertIn("agy: still not found", out)

    def test_one_cli_can_log_in_again(self):
        self.install("claude", "out")
        self.install("codex", "in")
        code, out = self.terminal_run("y\n", "codex")
        self.assertEqual(code, 0, out)
        self.assertIn("Log in to Codex again", out)
        self.assertIn("codex login", self.calls())
        self.assertNotIn("claude auth login", self.calls())
        self.assertNotIn("Log in to Claude", out)

    def test_failed_login_is_reported_and_the_script_goes_on(self):
        self.install("claude", "out")
        # This fake login does not log in: it changes nothing.
        path = Path(self.env["CLAUDE_BIN"])
        path.write_text(path.read_text().replace('echo in > "$FAKE_STATE/claude" ;;', "exit 4 ;;"))
        code, out = self.terminal_run("y\nn\nn\n")
        self.assertEqual(code, 0, out)
        self.assertIn("claude: login ended with status 4", out)
        self.assertIn("claude: still not logged in", out)

    def test_ctrl_c_ends_the_login_and_not_init(self):
        text = self.interrupt_init(at_prompt=False)
        self.assertIn("claude: still not logged in", text)

    def test_ctrl_c_at_the_prompt_is_no_and_not_a_failed_init(self):
        text = self.interrupt_init(at_prompt=True)
        self.assertIn("Log in later with: claude auth login", text)
        self.assertIn("Log in later with: agy login", text)
        self.assertNotIn("Antigravity now?", text)
        self.assertNotIn("claude auth login", self.calls())

    def interrupt_init(self, at_prompt):
        self.install("claude", "out")
        self.install("codex", "in")
        self.install("agy", "out" if at_prompt else "in")
        path = Path(self.env["CLAUDE_BIN"])
        path.write_text(path.read_text().replace('echo in > "$FAKE_STATE/claude" ;;', "echo WAITING; exec sleep 30 ;;"))
        repo = self.root / "repo"
        env = {**self.env, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}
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
            if sent == 0 and b"Log in to Claude Code now?" in out:
                os.write(master, b"\x03" if at_prompt else b"y\n")
                sent = 2 if at_prompt else 1
            elif sent == 1 and b"WAITING" in out:
                os.write(master, b"\x03")
                sent = 2
        os.close(master)
        text = out.decode()
        self.assertEqual(proc.wait(timeout=10), 0, text)
        self.assertEqual(sent, 2, text)
        self.assertRegex(text, r"Codex +logged in")
        self.assertTrue((repo / ".fleet/installed.json").is_file())
        return text


class Init(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="fleet-login-init-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "repo"
        self.env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": str(self.root),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
            "CLAUDE_BIN": "/nonexistent",
            "CODEX_BIN": "/nonexistent",
            "AGY_BIN": "/nonexistent",
        }
        subprocess.run(["git", "init", "-qb", "trunk", str(self.repo)], env=self.env, check=True)

    def fleet_init(self, *args, cwd=None):
        return subprocess.run([str(FLEET), "init", *args], cwd=cwd or self.repo, env=self.env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=120)

    def test_init_lists_new_files_shows_changes_and_ends_with_the_harnesses(self):
        (self.repo / "CLAUDE.md").write_text("# Mine\n")
        r = self.fleet_init()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((self.repo / ".fleet/installed.json").exists())
        self.assertIn("new file .fleet/skills/fleet/SKILL.md\n", r.stdout)
        self.assertIn("new file .fleet/installed.json\n", r.stdout)
        self.assertNotIn("+++ b/.fleet", r.stdout)
        self.assertIn("+++ b/CLAUDE.md", r.stdout)
        self.assertIn("An agent may run these fleet commands without asking: task review", r.stdout)
        self.assertLess(r.stdout.index("Fleet is set up here"), r.stdout.index("Harnesses:"))

    def test_diff_shows_the_new_files(self):
        self.assertIn("+++ b/.fleet/skills/fleet/SKILL.md", self.fleet_init("--diff").stdout)

    def test_one_cli_leaves_the_project_alone(self):
        r = self.fleet_init("codex")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("CODEX_BIN is set to", r.stdout)
        self.assertNotIn("Antigravity", r.stdout)
        self.assertFalse((self.repo / ".fleet").exists())

    def test_outside_a_project_shows_the_harnesses_and_fails_without_a_terminal(self):
        r = self.fleet_init(cwd=self.root)
        self.assertEqual(r.returncode, 2)
        self.assertIn("Harnesses:", r.stdout)
        self.assertIn("This is not a Git project", r.stdout)

    def test_worktree_without_its_repository_is_an_error(self):
        broken = self.root / "broken"
        broken.mkdir()
        (broken / ".git").write_text("gitdir: /nonexistent/x\n")
        r = self.fleet_init(cwd=broken)
        self.assertEqual(r.returncode, 2)
        self.assertIn("fatal: ", r.stderr)  # Git's own message, whose wording depends on its version
        self.assertNotIn("This is not a Git project", r.stdout)

    def test_git_directory_is_refused(self):
        r = self.fleet_init(cwd=self.repo / ".git")
        self.assertEqual(r.returncode, 2)
        self.assertIn("Fleet cannot be set up here", r.stderr)

    def test_failed_project_step_still_shows_the_harnesses(self):
        (self.repo / ".fleet").write_text("mine")
        r = self.fleet_init()
        self.assertEqual(r.returncode, 2)
        self.assertIn("Harnesses:", r.stdout)
        self.assertIn("the project is not set up yet", r.stderr)

    def test_wrong_arguments(self):
        for args in (("gpt",), ("codex", "agy"), ("codex", "--diff"), ("--yes",)):
            with self.subTest(args=args):
                self.assertEqual(self.fleet_init(*args).returncode, 2)


if __name__ == "__main__":
    unittest.main()
