"""Exercise install.sh and `fleet uninstall` with a temporary HOME and a local Git repository for GitHub."""

import hashlib
import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IDENTITY = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
}
# Fails its nth call, otherwise runs the real command.
FAILING = r"""#!/usr/bin/env bash
count_file=$FAKE_COUNT.$(basename "$0")
n=$(( $(cat "$count_file" 2>/dev/null || echo 0) + 1 ))
echo "$n" >"$count_file"
[[ "$n" == "$FAKE_FAIL_AT" ]] && exit 1
exec "$FAKE_REAL_DIR/$(basename "$0")" "$@"
"""


def git(cwd, *args, **kw):
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True, env={**os.environ, **IDENTITY}, **kw
    ).stdout.strip()


def snapshot(root):
    """Every path under root with its type, link target or content hash."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            p = Path(dirpath) / name
            rel = str(p.relative_to(root))
            if p.is_symlink():
                out[rel] = ("link", os.readlink(p))
            elif p.is_dir():
                out[rel] = ("dir",)
            else:
                out[rel] = ("file", hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mode)
    return out


class InstallBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.origin = self.tmp / "origin"
        self.origin.mkdir()
        for name in ("bin", "scripts", "install.sh"):
            src = ROOT / name
            if src.is_dir():
                shutil.copytree(src, self.origin / name, ignore=shutil.ignore_patterns("__pycache__"))
            else:
                shutil.copy2(src, self.origin / name)
        git(self.origin, "init", "-q", "-b", "main")
        self.commit("first")
        self.base = self.home / ".local/share/fleet"
        self.link = self.home / ".local/bin/fleet"

    def commit(self, text):
        (self.origin / "note.txt").write_text(text)
        git(self.origin, "add", "-A")
        git(self.origin, "commit", "-q", "-m", text)
        return git(self.origin, "rev-parse", "HEAD")

    def env(self, **extra):
        env = {
            "HOME": str(self.home),
            "PATH": os.environ["PATH"],
            "FLEET_REPO_URL": str(self.origin),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "LC_ALL": "C",
            "SHELL": "/bin/sh",  # else Bash takes it from the account that runs the tests
        }
        env.update(extra)
        return env

    def pipe(self, cwd=None, args=(), **extra):
        """Run install.sh the way `curl | bash` does."""
        with open(ROOT / "install.sh") as script:
            return subprocess.run(
                ["bash", "-s", "--", *args], stdin=script, cwd=cwd or self.tmp, env=self.env(**extra),
                capture_output=True, text=True, timeout=120,
            )

    def run_script(self, script, cwd=None, args=(), **extra):
        return subprocess.run(
            ["bash", str(script), *args], cwd=cwd or self.tmp, env=self.env(**extra),
            capture_output=True, text=True, timeout=120,
        )

    def installed(self):
        return os.readlink(self.base / "current")

    def fleet_version(self):
        return subprocess.run([str(self.link), "version"], capture_output=True, text=True, env=self.env()).stdout.strip()

    def fake_dir(self, name, command, body=None):
        d = self.tmp / name
        d.mkdir(exist_ok=True)
        real = shutil.which(command)
        p = d / command
        p.write_text(body or FAILING)
        p.chmod(0o755)
        return d, str(Path(real).parent)


class InstallSource(InstallBase):
    # Scenario 4
    def test_pipe_installs_highest_release_tag(self):
        for tag in ("v0.9.0", "v0.10.0", "v1.0.0-rc1", "vx"):
            git(self.origin, "tag", tag)
        r = self.pipe()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.installed(), "v0.10.0")
        self.assertEqual(self.fleet_version(), "v0.10.0")
        version = (self.base / "v0.10.0/VERSION").read_text().split("\n")
        self.assertEqual(version[:2], ["v0.10.0", git(self.origin, "rev-parse", "v0.10.0^{commit}")])
        self.assertFalse((self.base / "v0.10.0/.git").exists())
        self.assertEqual(os.readlink(self.link), f"{self.base}/current/bin/fleet")
        self.assertIn("fleet init", r.stdout)
        self.assertIn('export PATH="$HOME/.local/bin:$PATH"', r.stdout)

    def test_pipe_without_tags_installs_main(self):
        head = git(self.origin, "rev-parse", "HEAD")
        r = self.pipe()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.installed(), "git-" + head[:12])
        self.assertEqual(self.fleet_version(), "git-" + head[:12])

    def test_unreachable_repository_leaves_nothing(self):
        r = self.pipe(FLEET_REPO_URL=str(self.tmp / "missing"))
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(list(self.home.iterdir()), [])

    # Scenario 5
    def test_clone_installs_head_not_changes(self):
        clone = self.tmp / "clone"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(clone)], check=True, env=self.env())
        git(self.origin, "tag", "v1.0.0")
        (clone / "note.txt").write_text("unpushed")
        git(clone, "commit", "-qam", "unpushed")
        git(clone, "checkout", "-q", "--detach")
        head = git(clone, "rev-parse", "HEAD")
        (clone / "note.txt").write_text("dirty")
        r = self.run_script(clone / "install.sh")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.installed(), "git-" + head[:12])
        self.assertEqual((self.base / self.installed() / "note.txt").read_text(), "unpushed")
        self.assertIn("uncommitted", r.stdout)

    def test_clone_at_release_tag_uses_the_tag(self):
        git(self.origin, "tag", "v2.0.0")
        r = self.run_script(self.origin / "install.sh")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.installed(), "v2.0.0")

    def test_clone_with_a_prerelease_tag_on_the_same_commit(self):
        for tag in ("v2.0.0", "v2.0.0-rc1", "v2.0.1-rc1"):
            git(self.origin, "tag", tag)
        self.assertEqual(self.run_script(self.origin / "install.sh").returncode, 0)
        self.assertEqual(self.installed(), "v2.0.0")

    def test_pipe_inside_clone_installs_the_release(self):
        clone = self.tmp / "clone"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(clone)], check=True, env=self.env())
        git(self.origin, "tag", "v1.0.0")
        (clone / "note.txt").write_text("unpushed")
        git(clone, "commit", "-qam", "unpushed")
        r = self.pipe(cwd=clone)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.installed(), "v1.0.0")

    def test_lone_copy_installs_the_release(self):
        git(self.origin, "tag", "v1.0.0")
        lone = self.tmp / "lone"
        lone.mkdir()
        shutil.copy2(ROOT / "install.sh", lone)
        r = self.run_script(lone / "install.sh", cwd=self.origin)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.installed(), "v1.0.0")

    def test_no_python_on_path(self):
        tools = "bash git jq flock tar diff mktemp sort sed tail ls rm mv ln mkdir rmdir chmod readlink dirname cat head env realpath cp tr date sleep grep awk uname id wc find dd touch basename".split()
        bindir = self.tmp / "tools"
        bindir.mkdir()
        for tool in tools:
            found = shutil.which(tool)
            if found:
                (bindir / tool).symlink_to(found)
        git_core = subprocess.run(["git", "--exec-path"], capture_output=True, text=True).stdout.strip()
        r = self.pipe(PATH=f"{bindir}:{git_core}")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNone(shutil.which("python3", path=str(bindir)))
        self.assertEqual(subprocess.run([str(self.link), "version"], capture_output=True, text=True,
                                        env=self.env(PATH=f"{bindir}")).returncode, 0)


class InstallRefusals(InstallBase):
    def assert_refused(self, expect=None):
        before = snapshot(self.home)
        r = self.pipe()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(snapshot(self.home), before)
        if expect:
            self.assertIn(expect, r.stderr)

    # Scenario 6
    def test_foreign_and_dangling_link(self):
        (self.home / ".local/bin").mkdir(parents=True)
        self.link.write_text("mine")
        self.assert_refused("already exists")
        self.link.unlink()
        self.link.symlink_to(self.tmp / "nowhere")
        self.assert_refused("different link")

    def test_foreign_base(self):
        self.base.mkdir(parents=True)
        (self.base / "mine").write_text("x")
        self.assert_refused("not a Fleet install")

    def test_symlinked_base(self):
        (self.home / ".local/share").mkdir(parents=True)
        (self.tmp / "elsewhere").mkdir()
        self.base.symlink_to(self.tmp / "elsewhere")
        self.assert_refused("is a link")

    def test_dangling_parent_link(self):
        (self.home / ".local").symlink_to(self.tmp / "nowhere")
        self.assert_refused("dangling")

    def test_changed_version_directory(self):
        self.assertEqual(self.pipe().returncode, 0)
        name = self.installed()
        (self.base / name / "note.txt").write_text("changed")
        self.assert_refused("install.sh --uninstall")

    def test_version_directory_that_lost_an_executable_bit(self):
        self.assertEqual(self.pipe().returncode, 0)
        (self.base / self.installed() / "bin/fleet").chmod(0o644)
        self.assert_refused("install.sh --uninstall")

    def test_unrecorded_version_directory(self):
        self.assertEqual(self.pipe().returncode, 0)
        name = self.installed()
        (self.base / ".installed").write_text("fleet-install 1\ndir .local\ndir .local/bin\ndir .local/share\ndir .local/share/fleet\n")
        self.assert_refused()
        self.assertTrue((self.base / name).is_dir())

    def test_damaged_record(self):
        self.assertEqual(self.pipe().returncode, 0)
        (self.base / ".installed").write_text("fleet-install 1\nversion ../../x\n")
        self.assert_refused("damaged")

    def test_concurrent_run(self):
        holder = subprocess.Popen(["flock", str(self.home), "sleep", "30"], start_new_session=True)
        self.addCleanup(lambda: holder.poll() is None and os.killpg(holder.pid, signal.SIGKILL))
        time.sleep(0.5)
        self.assert_refused("another Fleet")
        r = self.pipe(args=["--uninstall"])
        self.assertNotEqual(r.returncode, 0)
        os.killpg(holder.pid, signal.SIGKILL)
        holder.wait()
        self.assertEqual(self.pipe().returncode, 0)

    def test_second_install_is_harmless(self):
        self.assertEqual(self.pipe().returncode, 0)
        before = snapshot(self.home)
        r = self.pipe()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(snapshot(self.home), before)

    def test_installing_the_active_version_again_keeps_the_previous_one(self):
        self.assertEqual(self.pipe().returncode, 0)
        self.commit("second")
        self.assertEqual(self.pipe().returncode, 0)
        before = snapshot(self.home)
        self.assertEqual(self.pipe().returncode, 0)
        self.assertEqual(snapshot(self.home), before)

    def test_old_versions_are_pruned_but_one_is_kept(self):
        names = []
        for i in range(3):
            self.commit(f"c{i}")
            self.assertEqual(self.pipe().returncode, 0)
            names.append(self.installed())
        self.assertFalse((self.base / names[0]).exists())
        self.assertTrue((self.base / names[1]).is_dir() and (self.base / names[2]).is_dir())
        record = (self.base / ".installed").read_text()
        self.assertNotIn(names[0], record)
        self.assertIn(names[1], record)


class InstallFailures(InstallBase):
    def failing(self, command, n):
        d, real = self.fake_dir(f"fake-{command}", command)
        count = self.tmp / "count"
        for old in self.tmp.glob("count.*"):
            old.unlink()
        return {
            "PATH": f"{d}:{os.environ['PATH']}",
            "FAKE_FAIL_AT": str(n),
            "FAKE_REAL_DIR": real,
            "FAKE_COUNT": str(count),
        }

    # Scenario 7
    def test_failed_step_on_empty_home_leaves_it_empty(self):
        for command, n in [("mv", 1), ("mv", 2), ("mv", 3), ("mv", 4), ("ln", 1), ("ln", 2), ("mkdir", 1), ("mkdir", 4), ("mkdir", 5), ("git", 2), ("git", 3), ("git", 4)]:
            with self.subTest(command=command, n=n):
                r = self.pipe(**self.failing(command, n))
                self.assertNotEqual(r.returncode, 0, r.stdout)
                self.assertEqual(snapshot(self.home), {})
        self.assertEqual(self.pipe().returncode, 0)

    def test_failed_step_on_upgrade_keeps_the_old_version(self):
        self.assertEqual(self.pipe().returncode, 0)
        old = self.installed()
        self.commit("second")
        before = snapshot(self.home)
        for command, n in [("mv", 1), ("mv", 2), ("ln", 1), ("git", 3)]:
            with self.subTest(command=command, n=n):
                r = self.pipe(**self.failing(command, n))
                self.assertNotEqual(r.returncode, 0, r.stdout)
                self.assertEqual(snapshot(self.home), before)
                self.assertEqual(self.installed(), old)
                self.assertEqual(self.fleet_version(), old)
        self.assertEqual(self.pipe().returncode, 0)
        self.assertNotEqual(self.installed(), old)

    def test_failed_cleanup_after_the_switch_is_a_warning(self):
        for i in range(2):
            self.commit(f"c{i}")
            self.assertEqual(self.pipe().returncode, 0)
        self.commit("third")
        d, real = self.fake_dir("fake-rm", "rm", "#!/usr/bin/env bash\nfor a; do [[ $a == *git-* && $a != *.stage* ]] && exit 1; done\nexec " + shutil.which("rm") + ' "$@"\n')
        r = self.pipe(PATH=f"{d}:{os.environ['PATH']}")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Warning", r.stderr)
        self.assertEqual(self.fleet_version(), self.installed())

    def test_term_during_download_leaves_nothing(self):
        d, _ = self.fake_dir(
            "slow-git", "git",
            f'#!/usr/bin/env bash\nfor a; do [[ $a == clone ]] && {{ : >"{self.tmp}/ready"; sleep 30; }}; done\nexec {shutil.which("git")} "$@"\n',
        )
        with open(ROOT / "install.sh") as script:
            proc = subprocess.Popen(
                ["bash"], stdin=script, cwd=self.tmp, env=self.env(PATH=f"{d}:{os.environ['PATH']}"),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
            )
        for _ in range(100):
            if (self.tmp / "ready").exists():
                break
            time.sleep(0.1)
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=30)
        self.assertEqual(snapshot(self.home), {})

    def test_failed_record_write_keeps_the_old_record(self):
        functions = (ROOT / "install.sh").read_text().replace('\nmain "$@"; exit\n', "\n")
        state = self.tmp / "state"
        state.mkdir()
        (state / ".installed").write_text("good\n")
        r = subprocess.run(
            ["bash", "-c", functions + f'set +e; init_state; base="{state}"; record=$base/.installed; printf() {{ return 1; }}; write_record'],
            env=self.env(), capture_output=True, text=True,
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual((state / ".installed").read_text(), "good\n")

    def test_temporary_record_link_is_not_followed(self):
        self.assertEqual(self.pipe().returncode, 0)
        precious = self.tmp / "precious"
        precious.write_text("mine")
        shutil.rmtree(self.home / ".local/bin")
        (self.base / ".installed.tmp").symlink_to(precious)
        r = self.pipe()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(precious.read_text(), "mine")
        self.assertFalse((self.base / ".installed").is_symlink())

    def test_install_killed_at_the_first_record_can_be_repeated(self):
        d, real = self.fake_dir("kill-mv", "mv", '#!/usr/bin/env bash\nkill -KILL "$PPID"\n')
        for args in ((), ("--uninstall",)):
            r = self.pipe(PATH=f"{d}:{os.environ['PATH']}")
            self.assertEqual(r.returncode, -signal.SIGKILL)
            self.assertEqual(os.listdir(self.base), [".installed.tmp"])
            r = self.pipe(args=args)
            self.assertEqual(r.returncode, 0, r.stderr)
            shutil.rmtree(self.home / ".local")

    def test_term_right_after_the_switch_keeps_the_new_version(self):
        self.assertEqual(self.pipe().returncode, 0)
        old = self.installed()
        self.commit("second")
        d, real = self.fake_dir(
            "term-mv", "mv",
            '#!/usr/bin/env bash\n"$FAKE_REAL_DIR/mv" "$@" || exit\n'
            'if [[ ${!#} == */current ]]; then kill -TERM "$PPID"; fi\n',
        )
        r = self.pipe(PATH=f"{d}:{os.environ['PATH']}", FAKE_REAL_DIR=real)
        self.assertEqual(r.returncode, 143, r.stderr)
        self.assertNotEqual(self.installed(), old)
        self.assertEqual(self.fleet_version(), self.installed())

    def test_leftovers_of_a_killed_run_are_removed(self):
        self.base.mkdir(parents=True)
        self.assertEqual(self.pipe().returncode, 0)
        for args in ((), ("--uninstall",)):
            (self.base / ".stage/bin").mkdir(parents=True)
            (self.base / ".current.tmp").symlink_to("gone")
            (self.base / ".installed.tmp").write_text("half")
            r = self.pipe(args=args)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse([p for p in snapshot(self.home) if ".stage" in p or p.endswith(".tmp")])

    def test_lock_is_held_after_the_download(self):
        d, real = self.fake_dir(
            "lock-mv", "mv",
            '#!/usr/bin/env bash\nflock -n "$HOME" true && echo free >>"$FAKE_LOG"\nexec "$FAKE_REAL_DIR/mv" "$@"\n',
        )
        log = self.tmp / "lock.log"
        r = self.pipe(PATH=f"{d}:{os.environ['PATH']}", FAKE_REAL_DIR=real, FAKE_LOG=str(log))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(log.exists())

    def test_children_do_not_hold_the_lock(self):
        out = self.tmp / "fds"
        d, _ = self.fake_dir(
            "fd-git", "git",
            f'#!/usr/bin/env bash\nfor a; do [[ $a == clone ]] && ls -l /proc/$$/fd >"{out}"; done\nexec {shutil.which("git")} "$@"\n',
        )
        r = self.pipe(PATH=f"{d}:{os.environ['PATH']}")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn(str(self.home), out.read_text().replace(str(self.home) + "/", ""))

    def test_script_cut_off_at_any_line_installs_nothing(self):
        lines = (ROOT / "install.sh").read_text().splitlines(keepends=True)
        for cut in range(1, len(lines)):
            r = subprocess.run(
                ["bash"], input="".join(lines[:cut]), cwd=self.tmp, env=self.env(),
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(os.listdir(self.home), [], f"cut at line {cut}: {r.stderr}")


class StartupFiles(InstallBase):
    def rc(self, name, text="# mine\n"):
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def install(self, shell, **extra):
        r = self.pipe(SHELL=shell, **extra)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def uninstall(self, **extra):
        r = self.pipe(args=["--uninstall"], **extra)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def test_each_shell_gets_one_line_and_uninstall_restores_the_file(self):
        zdot = self.home / "zdot"
        for shell, name, extra in (("/usr/bin/zsh", ".zshrc", {}), ("/bin/bash", ".bashrc", {}), ("/bin/sh", ".profile", {}),
                                   ("/usr/bin/zsh", "zdot/.zshrc", {"ZDOTDIR": str(zdot)})):
            with self.subTest(name=name):
                rc = self.rc(name)
                rc.chmod(0o600)
                self.assertIn(f"in {rc}.", self.install(shell, **extra).stdout)
                once = rc.read_text()
                self.assertTrue(once.startswith("# mine\ncase "))
                self.assertTrue(once.endswith("# added by the Fleet installer\n"))
                self.assertEqual(once.count("\n"), 2)
                self.assertIn("already has the Fleet line", self.install(shell, **extra).stdout)
                self.assertEqual(rc.read_text(), once)
                self.uninstall(**extra)
                self.assertEqual(rc.read_text(), "# mine\n")
                self.assertEqual(rc.stat().st_mode & 0o777, 0o600)
                self.assertEqual([p.name for p in rc.parent.glob(rc.name + "*")], [rc.name])
                rc.unlink()

    def test_the_line_puts_fleet_on_the_path_once(self):
        rc = self.rc(".bashrc")
        self.install("/bin/bash")
        for shell in ("bash", "zsh", "dash"):
            if not shutil.which(shell):
                continue
            with self.subTest(shell=shell):
                r = subprocess.run([shell, "-c", f'. "{rc}"; . "{rc}"; command -v fleet; echo "$PATH"'],
                                   env=self.env(PATH="/usr/bin:/bin"), capture_output=True, text=True)
                self.assertEqual(r.stdout, f"{self.link}\n{self.home}/.local/bin:/usr/bin:/bin\n", r.stderr)

    def test_last_line_without_a_newline_stays_whole(self):
        rc = self.rc(".bashrc", "alias x=y")
        self.install("/bin/bash")
        self.assertTrue(rc.read_text().startswith("alias x=y\ncase "))

    def test_a_linked_startup_file_stays_a_link(self):
        real = self.rc("dotfiles/zshrc")
        (self.home / ".zshrc").symlink_to("dotfiles/zshrc")
        self.install("/usr/bin/zsh")
        self.assertIn("added by the Fleet installer", real.read_text())
        self.uninstall()
        self.assertEqual(os.readlink(self.home / ".zshrc"), "dotfiles/zshrc")
        self.assertEqual(real.read_text(), "# mine\n")

    def test_nothing_is_changed_without_need_or_permission(self):
        rc = self.rc(".bashrc")
        self.assertIn("Add this line", self.install("/bin/bash", FLEET_NO_MODIFY_PATH="1").stdout)
        self.assertNotIn("Add this line", self.install("/bin/bash", PATH=f"{self.home}/.local/bin:{os.environ['PATH']}").stdout)
        self.assertEqual(rc.read_text(), "# mine\n")

    def test_a_missing_or_read_only_startup_file_gets_the_line_to_add(self):
        self.assertIn("Add this line", self.install("/usr/bin/zsh").stdout)
        self.assertFalse((self.home / ".zshrc").exists())
        self.rc(".bashrc").chmod(0o400)
        self.assertIn("Add this line", self.install("/bin/bash").stdout)

    def test_another_shell_or_an_edited_line_gets_the_line_to_add(self):
        profile, rc = self.rc(".profile"), self.rc(".bashrc", "# off: x # added by the Fleet installer\n")
        for shell, path in (("/usr/bin/tcsh", profile), ("/bin/bash", rc)):
            with self.subTest(shell=shell):
                before = path.read_text()
                self.assertIn("Add this line", self.install(shell).stdout)
                self.assertEqual(path.read_text(), before)
        self.assertIn("after you log in again", self.install("/bin/sh").stdout)

    def test_an_update_changes_no_startup_file(self):
        rc = self.rc(".bashrc")
        self.install("/bin/bash", FLEET_NO_MODIFY_PATH="1")
        self.commit("second")
        r = self.pipe(args=["--latest"], SHELL="/bin/bash")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(rc.read_text(), "# mine\n")

    def test_uninstall_ignores_a_file_without_exactly_the_line(self):
        rc = self.rc(".bashrc")
        self.install("/bin/bash")
        line = rc.read_text().splitlines()[1]
        for text in ("# mine\n", "# mine\n" + line.replace("export", "export  ") + "\n", f"# mine\n  {line}\n", f"echo '{line}'\n"):
            with self.subTest(text=text):
                rc.write_text(text)
                before = rc.stat()
                r = self.uninstall()
                self.assertEqual(rc.read_text(), text)
                self.assertEqual((rc.stat().st_ino, rc.stat().st_mtime_ns), (before.st_ino, before.st_mtime_ns))
                self.assertNotIn(".bashrc", r.stdout + r.stderr)

    def test_uninstall_says_when_other_programs_lose_the_path(self):
        rc = self.rc(".bashrc", "")
        self.install("/bin/bash")
        (self.home / ".local/bin/other").write_text("x")
        r = self.uninstall()
        self.assertEqual(rc.read_text(), "")
        self.assertIn("other programs are in it", r.stdout)

    def test_fish_gets_a_file_of_its_own(self):
        conf = self.home / ".config/fish/conf.d"
        self.assertIn("fish_add_path", self.install("/usr/bin/fish").stdout)
        conf.mkdir(parents=True)
        self.install("/usr/bin/fish")
        self.assertIn(".local/bin", (conf / "fleet.fish").read_text())
        self.assertIn("already adds", self.install("/usr/bin/fish").stdout)
        self.uninstall()
        self.assertEqual(list(conf.iterdir()), [])


class Packages(InstallBase):
    def path_without(self, *missing):
        bindir = self.tmp / "tools"
        bindir.mkdir()
        for d in os.environ["PATH"].split(":"):
            for tool in Path(d).iterdir() if Path(d).is_dir() else ():
                if tool.name not in missing and not (bindir / tool.name).is_symlink():
                    (bindir / tool.name).symlink_to(tool)
        return str(bindir)

    def test_missing_git_names_every_package_and_writes_nothing(self):
        r = self.pipe(PATH=self.path_without("git", "jq", "bwrap"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("sudo apt-get install git jq bubblewrap\n", r.stderr)
        self.assertEqual(snapshot(self.home), {})

    def test_missing_jq_is_named_after_the_install(self):
        r = self.pipe(PATH=self.path_without("jq"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("sudo apt-get install jq\n", r.stdout)
        self.assertTrue(self.link.is_symlink())


class Uninstall(InstallBase):
    # Scenario 8
    def test_install_then_uninstall_leaves_home_empty(self):
        self.assertEqual(self.pipe().returncode, 0)
        r = self.pipe(args=["--uninstall"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(snapshot(self.home), {})
        self.assertIn("fleet uninstall --project", r.stdout)

    def test_fleet_uninstall_removes_its_own_engine(self):
        self.assertEqual(self.pipe().returncode, 0)
        r = subprocess.run([str(self.link), "uninstall"], capture_output=True, text=True, env=self.env())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(snapshot(self.home), {})

    def test_fleet_uninstall_project_leaves_the_engine(self):
        self.assertEqual(self.pipe().returncode, 0)
        r = subprocess.run([str(self.link), "uninstall", "--project"], capture_output=True, text=True, env=self.env(), cwd=self.tmp)
        self.assertEqual(r.returncode, 2)
        self.assertTrue((self.base / "current").is_symlink())

    def test_used_home_keeps_other_files_and_names_them(self):
        (self.home / ".local/bin").mkdir(parents=True)
        (self.home / ".local/share").mkdir()
        (self.home / ".local/bin/other").write_text("x")
        (self.home / "keep.txt").write_text("y")
        self.assertEqual(self.pipe().returncode, 0)
        (self.base / "notes.txt").write_text("mine")
        (self.base / "v9.9.9").mkdir()
        (self.base / "v9.9.9/VERSION").write_text("v9.9.9\n")
        r = self.pipe(args=["--uninstall"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            sorted(snapshot(self.home)),
            sorted(["keep.txt", ".local", ".local/bin", ".local/bin/other", ".local/share", ".local/share/fleet",
                    ".local/share/fleet/notes.txt", ".local/share/fleet/v9.9.9", ".local/share/fleet/v9.9.9/VERSION"]),
        )
        self.assertIn("notes.txt", r.stdout)
        self.assertIn("v9.9.9", r.stdout)

    def test_works_with_a_broken_link(self):
        self.assertEqual(self.pipe().returncode, 0)
        shutil.rmtree(self.base / self.installed())
        self.assertFalse(self.link.exists())
        r = self.run_script(self.origin / "install.sh", args=["--uninstall"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(snapshot(self.home), {})

    def test_foreign_link_and_damaged_record_are_left_alone(self):
        self.assertEqual(self.pipe().returncode, 0)
        (self.base / ".installed").write_text("fleet-install 1\nversion ../x\n")
        before = snapshot(self.home)
        r = self.pipe(args=["--uninstall"])
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(snapshot(self.home), before)

    def test_foreign_link_survives(self):
        (self.home / ".local/bin").mkdir(parents=True)
        self.link.write_text("mine")
        r = self.pipe(args=["--uninstall"])
        self.assertEqual(r.returncode, 0)
        self.assertIn("not installed", r.stdout)
        self.assertEqual(self.link.read_text(), "mine")

    def test_empty_base_is_not_an_install(self):
        self.base.mkdir(parents=True)
        r = self.pipe(args=["--uninstall"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("not installed", r.stdout)
        self.assertTrue(self.base.is_dir())

    def test_nothing_installed(self):
        r = self.pipe(args=["--uninstall"])
        self.assertEqual(r.returncode, 0)
        self.assertIn("not installed", r.stdout)
        self.assertEqual(snapshot(self.home), {})

    def test_symlinked_base_is_refused(self):
        (self.home / ".local/share").mkdir(parents=True)
        (self.tmp / "elsewhere").mkdir()
        (self.tmp / "elsewhere/keep").write_text("x")
        self.base.symlink_to(self.tmp / "elsewhere")
        r = self.pipe(args=["--uninstall"])
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue((self.tmp / "elsewhere/keep").exists())


class InstalledFleet(InstallBase):
    # Scenario 9 (the real worker run is done by hand)
    def test_installed_fleet_reaches_the_launcher(self):
        self.assertEqual(self.pipe().returncode, 0)
        repo = self.tmp / "scratch"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        (repo / "a").write_text("a")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "init")
        env = self.env()
        r = subprocess.run([str(self.link), "tree", "new", "feature"], cwd=repo, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((repo / ".trees/feature").is_dir())
        r = subprocess.run([str(self.link), "review", "codex"], cwd=repo, env=env, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Nothing to review: HEAD has no changes since its merge base with refs/heads/main", r.stderr)
        self.assertNotIn("fleet: ", r.stderr.split("\n")[0] if r.returncode == 2 else "")


if __name__ == "__main__":
    unittest.main()
