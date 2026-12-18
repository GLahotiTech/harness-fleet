"""Exercise task_fingerprint: what it must notice, what it must refuse, and what it must never open."""

import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_setup  # noqa: E402  (imported as a module so that its tests are not collected twice)

SETUP = Path(__file__).resolve().parents[1]
SYSTEM_PATH = "/usr/bin:/bin"

# Callers of the functions run without set -e, so the driver does too.
DRIVER = r"""
worker_script=$FP_SETUP/scripts/agy.sh
source "$FP_SETUP/scripts/worker_box.sh"
worktree=$1
run=$(mktemp -d)
if [[ -n "${FP_NEW-}" ]]; then
    : >"$run/changed"; : >"$run/uncommitted.patch"; cp -- "$FP_NEW" "$run/new"
    task_fingerprint "$(git -C "$worktree" rev-parse HEAD)"
else
    current_fingerprint "${@:2}"
fi
code=$?
rm -rf -- "$run"
exit $code
"""


def real(name):
    return shutil.which(name, path=SYSTEM_PATH)


class FingerprintCase(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="fingerprint-")
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)
        self.repo = self.scratch / "repo"
        self.repo.mkdir()
        self.wrappers = self.scratch / "wrappers"
        self.wrappers.mkdir()
        self.state = self.scratch / "state"
        self.state.mkdir()
        self.elsewhere = self.scratch / "elsewhere"
        self.elsewhere.mkdir()
        self.env = {
            "PATH": f"{self.wrappers}:{SYSTEM_PATH}",
            "HOME": str(self.scratch),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
            "GIT_AUTHOR_NAME": "Fixture",
            "GIT_AUTHOR_EMAIL": "fixture@example.com",
            "GIT_COMMITTER_NAME": "Fixture",
            "GIT_COMMITTER_EMAIL": "fixture@example.com",
            "FP_SETUP": str(SETUP),
            "FP_STATE": str(self.state),
        }
        self.git("init", "-qb", "trunk")
        (self.repo / "tracked.txt").write_text("base\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Initial")

    def git(self, *args):
        result = subprocess.run(["git", *args], cwd=self.repo, env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def fingerprint(self, *args, cwd=None, new=None, limit=None, timeout=60):
        env = dict(self.env)
        if new is not None:
            path = self.scratch / "new-list"
            path.write_bytes(new)
            env["FP_NEW"] = str(path)
        if limit:
            env["WORKER_FINGERPRINT_SECONDS"] = str(limit)
        started = time.monotonic()
        result = subprocess.run(
            ["bash", "-c", DRIVER, "driver", str(self.repo), *args],
            cwd=cwd or self.elsewhere,
            env=env,
            capture_output=True,
            timeout=timeout,
        )
        result.seconds = time.monotonic() - started
        return result

    def good(self, *args, **kwargs):
        result = self.fingerprint(*args, **kwargs)
        self.assertEqual(result.returncode, 0, result.stderr)
        digest = result.stdout.decode()
        self.assertRegex(digest, r"^[0-9a-f]{64}\n$")
        return digest

    def refused(self, *args, text=None, **kwargs):
        result = self.fingerprint(*args, **kwargs)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(result.stdout, b"", "a refused fingerprint printed a digest")
        if text is not None:
            self.assertIn(text, result.stderr.decode(errors="replace"))
        return result

    def put(self, name, data="x\n", mode=None):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            data = data.encode()
        path.write_bytes(data)
        if mode is not None:
            path.chmod(mode)
        return path

    def wrap(self, name, body, only=None):
        """Put a command first on PATH. Its body runs before the real one, which "$real" names."""
        gate = f'[[ " $* " == *" {only} "* ]] || exec "$real" "$@"\n' if only else ""
        path = self.wrappers / name
        path.write_text(
            f'#!/bin/bash\nreal={real(name)}\n{gate}'
            f'n=$(( $(cat "$FP_STATE/{name}" 2>/dev/null || echo 0) + 1 ))\necho $n >"$FP_STATE/{name}"\n'
            f'{body}\nexec "$real" "$@"\n'
        )
        path.chmod(0o755)

    def calls(self, name):
        path = self.state / name
        return int(path.read_text()) if path.exists() else 0

    def big_tree(self, count=2500):
        """More paths than fit on one command line."""
        for number in range(count):
            self.put(f"big/{number:0200d}", f"{number}\n")


class Unchanged(FingerprintCase):
    def test_same_state_gives_the_same_digest_for_awkward_names(self):
        for name in ("with space", "-leading", "-", "new\nline", "tab\tname", "quote'\"name", "dir/-sub"):
            self.put(name)
        self.put(os.fsdecode(b"bad-\xff-name"), "bytes\n")
        self.put(os.fsdecode(b"dir/\xfe\xfd"), "bytes\n")
        (self.repo / "link").symlink_to("-leading")
        (self.repo / os.fsdecode(b"link-\xff")).symlink_to(os.fsdecode(b"target-\xfe"))
        self.assertEqual(self.good(), self.good())

    def test_more_paths_than_fit_on_one_command_line(self):
        self.big_tree()
        self.wrap("stat", "")
        first = self.good()
        self.assertEqual(first, self.good())
        self.assertGreater(self.calls("stat"), 2, "the paths fit on one command line")
        self.put("big/" + f"{7:0200d}", "7!\n")
        self.assertNotEqual(first, self.good())

    def test_no_untracked_files(self):
        self.assertEqual(self.good(), self.good())

    def test_only_symlinks(self):
        (self.repo / "one").symlink_to("tracked.txt")
        (self.repo / "two").symlink_to("nowhere")
        digest = self.good()
        self.assertEqual(digest, self.good())
        (self.repo / "two").unlink()
        (self.repo / "two").symlink_to("elsewhere")
        self.assertNotEqual(digest, self.good())

    def test_only_regular_files(self):
        self.put("a")
        self.put("b/c")
        self.assertEqual(self.good(), self.good())

    def test_started_from_another_directory(self):
        self.put("a")
        self.assertEqual(self.good(cwd=self.elsewhere), self.good(cwd=self.repo))
        (self.repo / "sub").mkdir()
        self.assertEqual(self.good(cwd=self.elsewhere), self.good(cwd=self.repo / "sub"))

    def test_outside_scope_works(self):
        self.put("a")
        self.assertRegex(self.good("outside"), r"^[0-9a-f]{64}\n$")

    def test_nested_repository_is_listed_not_opened(self):
        nested = self.repo / "nested"
        nested.mkdir()
        subprocess.run(["git", "init", "-q", str(nested)], env=self.env, check=True)
        (nested / "f").write_text("one\n")
        digest = self.good()
        (nested / "f").write_text("two\n")
        self.assertEqual(digest, self.good())


class Changes(FingerprintCase):
    def setUp(self):
        super().setUp()
        self.put("file", "aaaa\n")
        self.put("other", "other\n")
        (self.repo / "link").symlink_to("target-one")
        self.before = self.good()

    def assert_noticed(self):
        result = self.fingerprint()
        if result.returncode == 0:
            self.assertNotEqual(result.stdout.decode(), self.before)
        else:
            self.assertEqual(result.stdout, b"")

    def test_content_edit_of_the_same_size(self):
        self.put("file", "bbbb\n")
        self.assert_noticed()

    def test_chmod(self):
        (self.repo / "file").chmod(0o755)
        self.assert_noticed()

    def test_file_replaced_by_a_symlink(self):
        (self.repo / "file").unlink()
        (self.repo / "file").symlink_to("other")
        self.assert_noticed()

    def test_file_replaced_by_a_directory(self):
        (self.repo / "file").unlink()
        (self.repo / "file").mkdir()
        self.assert_noticed()
        self.put("file/inside")
        self.assert_noticed()

    def test_symlink_retargeted(self):
        (self.repo / "link").unlink()
        (self.repo / "link").symlink_to("target-two")
        self.assert_noticed()

    def test_file_added(self):
        self.put("added")
        self.assert_noticed()

    def test_file_removed(self):
        (self.repo / "other").unlink()
        self.assert_noticed()

    def test_head_change(self):
        self.git("commit", "-q", "--allow-empty", "-m", "Next")
        self.assert_noticed()

    def test_branch_change(self):
        self.git("switch", "-qc", "other-branch")
        self.assert_noticed()
        self.git("switch", "-q", "--detach", "HEAD")
        self.assert_noticed()

    def test_tracked_edit(self):
        self.put("tracked.txt", "edited\n")
        self.assert_noticed()

    def test_file_that_became_a_directory_is_refused(self):
        (self.repo / "dir").mkdir()
        self.refused(new=b"dir\0", text="unexpected file type: dir")

    def test_nested_entry_that_is_not_a_directory_is_refused(self):
        self.refused(new=b"file/\0", text="not a directory: file/")

    def test_nested_entry_that_is_a_symlink_is_refused(self):
        self.refused(new=b"link/\0", text="not a directory: link/")


class SecretLike(FingerprintCase):
    def test_secret_like_content_is_not_opened_but_name_and_mode_count(self):
        secret = self.put(".env", "secret-1\n", 0o600)
        digest = self.good()
        self.put(".env", "secret-2\n")
        self.assertEqual(digest, self.good())
        secret.chmod(0o644)
        changed = self.good()
        self.assertNotEqual(digest, changed)
        secret.rename(self.repo / "id_rsa")
        self.assertNotEqual(changed, self.good())

    def test_unreadable_secret_like_file_is_fine(self):
        if os.geteuid() == 0:
            self.skipTest("root can read everything")
        self.put("server.key", "k\n", 0)
        self.good()

    def test_secret_like_fifo_does_not_hang(self):
        # Git does not list FIFOs itself, so give the list by hand.
        os.mkfifo(self.repo / ".env.local")
        (self.repo / "deploy").mkdir()
        os.mkfifo(self.repo / "deploy/credentials")
        names = b".env.local\0deploy/credentials\0"
        digest = self.good(new=names, timeout=20)
        self.assertEqual(digest, self.good(new=names, timeout=20))
        (self.repo / ".env.local").unlink()
        os.mkfifo(self.repo / ".env.other")
        self.assertNotEqual(digest, self.good(new=b".env.other\0deploy/credentials\0", timeout=20))

    def test_secret_like_symlink_is_not_followed(self):
        (self.repo / "x.pem").symlink_to("/dev/zero")
        self.good(timeout=20)


class Specials(FingerprintCase):
    def test_untracked_fifo_is_refused_with_its_name(self):
        os.mkfifo(self.repo / "pipe name")
        result = self.refused(new=b"pipe name\0", text="pipe name", timeout=20)
        self.assertLess(result.seconds, 10)

    def test_untracked_socket_is_refused(self):
        import socket

        server = socket.socket(socket.AF_UNIX)
        self.addCleanup(server.close)
        server.bind(str(self.repo / "sock"))
        self.refused(new=b"sock\0", text="sock")

    def test_symlinks_to_a_fifo_or_an_outside_file_are_not_followed(self):
        outside = self.scratch / "outside.txt"
        outside.write_text("one\n")
        os.mkfifo(self.scratch / "outside-fifo")
        (self.repo / "to-file").symlink_to(outside)
        (self.repo / "to-fifo").symlink_to(self.scratch / "outside-fifo")
        (self.repo / "to-zero").symlink_to("/dev/zero")
        digest = self.good(timeout=20)
        outside.write_text("two\n")
        self.assertEqual(digest, self.good(timeout=20))


class Failures(FingerprintCase):
    def setUp(self):
        super().setUp()
        self.put("a")
        self.put("b")
        (self.repo / "link").symlink_to("target")

    def test_unreadable_file(self):
        if os.geteuid() == 0:
            self.skipTest("root can read everything")
        self.put("b", "x\n", 0)
        self.refused()

    def test_file_that_disappears_before_the_hash(self):
        self.wrap("sha256sum", f'rm -f -- "{self.repo}/b"', only="-z")
        self.refused()

    def test_file_that_disappears_before_stat(self):
        self.wrap("stat", f'rm -f -- "{self.repo}/b"')
        self.refused()

    def test_symlink_that_disappears_before_readlink(self):
        self.wrap("readlink", f'rm -f -- "{self.repo}/link"')
        self.refused()

    def test_failing_tools(self):
        for tool, only in (("stat", None), ("sha256sum", "-z"), ("readlink", None)):
            with self.subTest(tool=tool, how="fails"):
                self.wrap(tool, "exit 1", only=only)
                self.refused()
            with self.subTest(tool=tool, how="fails after running"):
                self.wrap(tool, '"$real" "$@"; exit 1', only=only)
                self.refused()
            with self.subTest(tool=tool, how="short count"):
                self.wrap(tool, "exit 0", only=only)
                self.refused()
            with self.subTest(tool=tool, how="one result too few"):
                self.wrap(tool, '"$real" "$@" | head -c -3; exit 0', only=only)
                self.refused()
            with self.subTest(tool=tool, how="extra result"):
                self.wrap(tool, '"$real" "$@"; printf "x\\0"; exit 0', only=only)
                self.refused()
            (self.wrappers / tool).unlink()
            self.good()

    def test_failure_in_a_later_batch_after_earlier_ones_succeeded(self):
        self.big_tree()
        for tool, only in (("stat", None), ("sha256sum", "-z")):
            with self.subTest(tool=tool):
                (self.state / tool).unlink(missing_ok=True)
                self.wrap(tool, '[[ $n -lt 2 ]] || exit 1', only=only)
                self.refused()
                self.assertGreaterEqual(self.calls(tool), 2)
                (self.wrappers / tool).unlink()
        (self.state / "readlink").unlink(missing_ok=True)
        for number in range(2500):
            (self.repo / f"big/link{number:0195d}").symlink_to("t")
        self.wrap("readlink", '[[ $n -lt 2 ]] || exit 1')
        self.refused()
        self.assertGreaterEqual(self.calls("readlink"), 2)

    def test_hash_that_blocks_is_stopped(self):
        self.wrap("sha256sum", "exec sleep 60", only="-z")
        result = self.refused(limit=1, timeout=30)
        self.assertLess(result.seconds, 20)

    def test_file_swapped_for_a_fifo_after_stat_does_not_hang(self):
        self.wrap("sha256sum", f'rm -f -- "{self.repo}/b"; mkfifo "{self.repo}/b"', only="-z")
        result = self.refused(limit=1, timeout=30)
        self.assertLess(result.seconds, 20)

    def test_invalid_time_limit_is_refused(self):
        self.refused(limit="abc")

    def test_git_failure_is_refused(self):
        self.wrap("git", "exit 128", only="symbolic-ref")
        self.refused()


class Timing(FingerprintCase):
    @unittest.skipUnless(os.environ.get("FLEET_BENCH"), "set FLEET_BENCH=1 to time 5000 small files")
    def test_five_thousand_small_files(self):
        for number in range(5000):
            self.put(f"many/{number // 100}/f{number}", f"{number}\n")
        times = []
        for _ in range(5):
            result = self.fingerprint()
            self.assertEqual(result.returncode, 0, result.stderr)
            times.append(round(result.seconds, 3))
        print(f"\n5000 files, seconds per fingerprint: {times}", file=sys.stderr)


class Launcher(unittest.TestCase):
    """Through agy.sh with the fakes of test_setup."""

    setUp = test_setup.PortableSetup.setUp
    run_command = test_setup.PortableSetup.run_command
    git = test_setup.PortableSetup.git
    script = test_setup.PortableSetup.script
    create_worktree = test_setup.PortableSetup.create_worktree
    fake_workers = test_setup.PortableSetup.fake_workers
    prepare_worker = test_setup.PortableSetup.prepare_worker
    fake_git = test_setup.PortableSetup.fake_git
    apply_run = test_setup.PortableSetup.apply_run
    object_format = "sha1"

    def kept(self):
        return list((self.home / "kept").glob("*.patch"))

    def test_change_while_the_worktree_is_copied_stops_before_the_worker(self):
        self.prepare_worker()
        started = self.home / "worker started"
        edit = self.home / "edit"
        edit.write_text(f'#!/bin/bash\n[[ " $* " != *" --parents "* || -e "{self.home}/edited" ]] || {{ echo changed >"{self.tree}/tracked.txt"; : >"{self.home}/edited"; }}\nexec /usr/bin/cp "$@"\n')
        edit.chmod(0o755)
        (self.bin / "cp").symlink_to(edit)
        self.env["FAKE_WORKER"] = f"touch {shlex.quote(str(started))}"
        result = self.script("agy.sh", "task", self.tree, self.brief, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Worktree changed while it was copied", result.stderr)
        self.assertFalse(started.exists(), "the worker started")
        self.assertFalse((self.tree / "greeting.txt").exists())

    def test_change_while_the_worker_runs_keeps_the_patch(self):
        self.prepare_worker()
        self.env["TMPDIR"] = str(self.home)
        changed = self.tree / "new.txt"
        self.env["FAKE_HOST_CHANGE"] = str(changed)
        result = self.script("agy.sh", "task", self.tree, self.brief, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("worktree changed", result.stderr)
        self.assertEqual(changed.read_text(), "changed during run\n")
        self.assertFalse((self.tree / "greeting.txt").exists())
        self.assertEqual(len(list(self.home.glob("agy-*.patch"))), 1)

    def test_failing_fingerprint_after_the_apply_reports_it_could_not_verify(self):
        self.prepare_worker()
        wrapper = self.bin / "sha256sum"
        wrapper.write_text(
            f'#!/bin/bash\n[[ ! -e "{self.home}/git state/applied" ]] || exit 1\nexec /usr/bin/sha256sum "$@"\n'
        )
        wrapper.chmod(0o755)
        result, patches = self.apply_run()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("could not verify the worktree after the apply", result.stderr)
        self.assertEqual(len(patches), 1)
        self.assertEqual((self.tree / "greeting.txt").read_text(), "hello\n")


if __name__ == "__main__":
    unittest.main()
