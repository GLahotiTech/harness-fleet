import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REAL = ["env", "bash", "realpath", "cat", "head", "git", "jq", "timeout", "dirname", "sed", "tr", "mkdir"]
RECORDER = '#!/bin/sh\necho "$0 $*" >> "$FAKE_CALLS"\nexit 0\n'
INSTALL = {
    "claude": "curl -fsSL https://claude.ai/install.sh | bash",
    "codex": "curl -fsSL https://chatgpt.com/codex/install.sh | sh",
    "agy": "curl -fsSL https://antigravity.google/cli/install.sh | bash",
}

LOGINS = {"claude": ".claude/.credentials.json", "codex": ".codex/auth.json", "agy": ".gemini/antigravity-cli/antigravity-oauth-token"}


class DoctorFix(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.calls = self.tmp / "calls"
        self.root = self.tmp / "root"
        for name in REAL:
            path = shutil.which(name)
            if path:
                (self.bin / name).symlink_to(path)
        for name in ("sudo", "apt-get", "curl"):
            self.fake(name, RECORDER)
        self.fake("bwrap", "#!/bin/sh\nexit 0\n")

    def fake(self, name, text):
        path = self.bin / name
        path.unlink(missing_ok=True)
        path.write_text(text)
        path.chmod(0o755)

    def drop(self, name):
        (self.bin / name).unlink()

    def sysfile(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def cli(self, name, exec_server=True, status=0):
        directory = self.tmp / f"cli-{name}/bin"
        directory.mkdir(parents=True, exist_ok=True)
        login = self.home / LOGINS[name]
        login.parent.mkdir(parents=True, exist_ok=True)
        login.write_text('{"tokens": {"access_token": "x"}}')
        (directory / name).write_text(f"#!/bin/sh\nexit {status}\n")
        (directory / name).chmod(0o755)
        if name == "codex" and exec_server:
            (directory / "codex-exec-server").write_text("#!/bin/sh\n")
            (directory / "codex-exec-server").chmod(0o755)
        self.env[f"{name.upper()}_BIN"] = str(directory / name)

    def run_doctor(self, *args):
        env = {"PATH": str(self.bin), "HOME": str(self.home), "FLEET_DOCTOR_ROOT": str(self.root),
               "FAKE_CALLS": str(self.calls)}
        env.update(self.env)
        return subprocess.run([str(ROOT / "scripts/doctor.sh"), *args], env=env, text=True, capture_output=True)

    @property
    def env(self):
        if not hasattr(self, "_env"):
            self._env = {}
        return self._env

    def fix(self, *args):
        plain = self.run_doctor()
        fixed = self.run_doctor("--fix", *args)
        self.assertEqual(fixed.returncode, plain.returncode)
        self.assertTrue(fixed.stdout.startswith(plain.stdout))
        self.assertNotIn("sysctl -w", fixed.stdout + fixed.stderr)
        self.assertFalse(self.calls.exists(), "a remedy was run")
        return fixed.stdout.split("To fix:\n", 1)[1]

    # Scenario 10
    def test_nothing_to_fix(self):
        for name in INSTALL:
            self.cli(name)
        self.fake("bwrap", "#!/bin/sh\nexit 0\n")
        out = self.fix()
        self.assertNotIn("apt-get", out)
        self.assertNotIn("curl", out)

    def test_plain_doctor_prints_no_fix_list(self):
        self.assertNotIn("To fix", self.run_doctor().stdout)

    def test_unknown_option_exits_2(self):
        result = self.run_doctor("--nope")
        self.assertEqual(result.returncode, 2)
        self.assertIn("Usage: doctor.sh [--fix]", result.stderr)

    def test_missing_packages_in_one_line(self):
        for name in ("git", "jq", "timeout", "bwrap"):
            self.drop(name)
        out = self.fix()
        self.assertIn("sudo apt-get update && sudo apt-get install jq git coreutils bubblewrap\n", out)
        self.assertEqual(out.count("apt-get install"), 1)

    def test_one_missing_package(self):
        self.drop("git")
        self.assertIn("sudo apt-get update && sudo apt-get install git\n", self.fix())

    def test_old_jq(self):
        self.fake("jq", "#!/bin/sh\necho jq-1.6\n")
        out = self.fix()
        self.assertIn("Ubuntu 26.04", out)
        self.assertIn("type -a jq", out)
        self.assertNotIn("apt-get", out)

    def test_no_cli_is_needed_and_others_optional(self):
        out = self.fix()
        for name, command in INSTALL.items():
            self.assertIn(command, out)
        self.assertIn("Install at least one CLI", out)
        self.assertNotIn("Optional", out)
        self.assertNotIn("uv", out)

    def test_one_cli_makes_the_others_optional(self):
        self.cli("claude")
        out = self.fix()
        self.assertNotIn(INSTALL["claude"], out)
        self.assertIn(INSTALL["codex"], out)
        self.assertIn(INSTALL["agy"], out)
        self.assertIn("Optional", out)
        self.assertNotIn("at least one", out)

    def test_codex_without_exec_server_gets_the_codex_command(self):
        self.cli("claude")
        self.cli("codex", exec_server=False)
        out = self.fix()
        self.assertIn(INSTALL["codex"], out)
        self.assertIn(str(self.tmp / "cli-codex/bin/codex") + " has no codex-exec-server", out)
        self.assertEqual(out.count(INSTALL["codex"]), 1)

    def test_logins_are_shown_and_do_not_change_the_exit_status(self):
        self.cli("claude")
        self.cli("codex", status=1)
        self.cli("agy", status=3)
        result = self.run_doctor("--fix")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r"(?m)^claude: .*, logged in$")
        self.assertRegex(result.stdout, r"(?m)^codex: .*, not logged in$")
        self.assertRegex(result.stdout, r"(?m)^agy: .*, could not check the login$")
        self.assertIn("Log in to Codex: codex login", result.stdout)

    def test_host_checks_only_the_computer(self):
        result = self.run_doctor("--host")
        self.assertEqual((result.returncode, result.stdout), (0, "Computer: ready\n"))
        self.drop("bwrap")
        result = self.run_doctor("--host")
        self.assertEqual(result.returncode, 1)
        self.assertIn("sudo apt-get install bubblewrap", result.stdout)
        self.assertNotIn("claude", result.stdout)

    def test_wrong_override_is_named_instead_of_an_install(self):
        self.env["CLAUDE_BIN"] = "/nope"
        out = self.fix()
        self.assertIn("CLAUDE_BIN is set to /nope", out)
        self.assertNotIn(INSTALL["claude"], out)
        self.assertIn(INSTALL["codex"], out)

    def test_bwrap_outside_usr_bin_with_no_namespaces(self):
        self.fake("bwrap", "#!/bin/sh\necho 'bwrap: no permissions to create a new namespace' >&2\nexit 1\n")
        self.sysfile("proc/sys/user/max_user_namespaces", "0\n")
        self.sysfile("proc/sys/kernel/apparmor_restrict_unprivileged_userns", "1\n")
        result = self.run_doctor("--fix")
        self.assertIn("no permissions to create a new namespace", result.stderr)
        out = self.fix()
        self.assertIn("not /usr/bin/bwrap", out)
        self.assertIn("user.max_user_namespaces is 0", out)
        self.assertLess(out.index("not /usr/bin/bwrap"), out.index("user.max_user_namespaces"))
        self.assertNotIn("AppArmor restricts", out)

    def packaged_bwrap(self, text):
        path = self.root / "usr/bin/bwrap"
        path.parent.mkdir(parents=True)
        self.drop("bwrap")
        path.write_text(text)
        path.chmod(0o755)
        (self.bin / "bwrap").symlink_to(path)

    def test_missing_apparmor_profile_is_restored(self):
        self.packaged_bwrap("#!/bin/sh\nexit 1\n")
        self.sysfile("proc/sys/kernel/apparmor_restrict_unprivileged_userns", "1\n")
        out = self.fix()
        self.assertIn("sudo apt-get install --reinstall -o Dpkg::Options::=--force-confmiss apparmor", out)
        self.assertNotIn("not /usr/bin/bwrap", out)
        self.assertNotIn("apparmor_parser", out)

    def test_apparmor_profile_present_is_reloaded(self):
        self.packaged_bwrap("#!/bin/sh\nexit 1\n")
        self.sysfile("proc/sys/kernel/apparmor_restrict_unprivileged_userns", "1\n")
        self.sysfile("etc/apparmor.d/bwrap-userns-restrict", "profile\n")
        out = self.fix()
        self.assertIn("sudo apparmor_parser -r /etc/apparmor.d/bwrap-userns-restrict", out)
        self.assertNotIn("force-confmiss", out)

    def test_working_bwrap_gets_no_namespace_advice(self):
        self.sysfile("proc/sys/user/max_user_namespaces", "0\n")
        self.assertNotIn("max_user_namespaces", self.fix())

    def test_everything_missing_together(self):
        for name in ("git", "jq", "timeout", "bwrap"):
            self.drop(name)
        out = self.fix()
        self.assertIn("jq git coreutils bubblewrap", out)
        self.assertIn("Install at least one CLI", out)


if __name__ == "__main__":
    unittest.main()
