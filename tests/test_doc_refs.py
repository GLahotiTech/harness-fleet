"""Check the portable documentation skill against independent Git projects."""

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

CHECKER = Path(__file__).resolve().parents[1] / ".agents/skills/doc-update/check_refs.sh"


class DocReferences(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="doc-update-")
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.git("init", "-q")

    def git(self, *args):
        subprocess.run(["git", "-C", self.repo, *args], check=True, capture_output=True)

    def write(self, path, body):
        file = self.repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(body, encoding="utf-8")
        self.git("add", "--", path)

    def link(self, path, target):
        file = self.repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.symlink_to(target)
        self.git("add", "--", path)

    def check(self, root=None, path=None):
        env = dict(os.environ)
        if path:
            env["PATH"] = f"{path}:{env['PATH']}"
        return subprocess.run(
            ["bash", CHECKER, root or self.repo],
            check=False,
            capture_output=True,
            text=True,
            env=env,
        )

    def fake(self, name, body):
        folder = self.tmp / "bin"
        folder.mkdir(exist_ok=True)
        tool = folder / name
        tool.write_text(f"#!/usr/bin/env bash\n{body}\n", encoding="utf-8")
        tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
        return folder

    def passes(self, expected_maybe=0):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("BROKEN (0)", result.stdout)
        self.assertIn(f"MAYBE OLD ({expected_maybe})", result.stdout)
        return result

    def broken(self, *entries):
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"BROKEN ({len(entries)})", result.stdout)
        for entry in entries:
            self.assertIn(entry, result.stdout.splitlines())
        return result

    def test_this_repository_passes(self):
        root = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            ["bash", CHECKER, root], check=False, capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("BROKEN (0)", result.stdout)

    def test_links_anchors_and_review_only_warnings(self):
        self.write("docs/user guide.md", "# Start Here\n\n# Start Here\n")
        self.write(
            "README.md",
            "# Guide\n"
            "[Go][start]\n"
            "[Duplicate heading](docs/user%20guide.md#start-here-1)\n"
            "[External](https://example.org/example)\n"
            "[start]: <docs/user guide.md#start-here>\n"
            "`[Quoted example](missing.md)`\n"
            "```markdown\n[Example](also-missing.md)\n```\n"
            "As of 2025-01-01, the workflow has 1,000 samples.\n",
        )
        result = self.passes(1)
        self.assertIn("README.md:10: As of 2025-01-01, the workflow has 1,000 samples.", result.stdout)

    def test_broken_links_are_reported_with_file_and_line(self):
        self.write("guide.md", "# Known heading\n")
        (self.repo / "local.md").write_text("# Untracked\n", encoding="utf-8")
        self.write(
            "README.md",
            "[Missing file](absent.md)\n"
            "[Missing heading](guide.md#gone)\n"
            "[Untracked file](local.md)\n"
            "[Spaces](<no such file.md>)\n"
            "[Out](../outside.md)\n"
            "[Out too](/../outside.md)\n"
            "[ref]: missing-ref.md\n"
            "[Own heading](#nothing)\n",
        )
        self.broken(
            "README.md:1: missing link destination absent.md",
            "README.md:2: missing heading guide.md#gone",
            "README.md:3: missing link destination local.md",
            "README.md:4: missing link destination no such file.md",
            "README.md:5: link escapes the project: ../outside.md",
            "README.md:6: link escapes the project: /../outside.md",
            "README.md:7: missing link destination missing-ref.md",
            "README.md:8: missing heading #nothing",
        )

    def test_link_through_a_symlink_that_leaves_the_project_is_broken(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "page.md").write_text("# Page\n", encoding="utf-8")
        self.link("out", "../outside")
        self.link("page.md", "../outside/page.md")
        self.write(
            "README.md",
            "[Through directory](out/page.md)\n[Direct](page.md)\n[Inside](README.md)\n",
        )
        self.broken(
            "README.md:1: link escapes the project: out/page.md",
            "README.md:2: link escapes the project: page.md",
        )

    def test_symlink_inside_the_project_is_valid_and_its_headings_are_not_checked(self):
        self.write("real.md", "# Real\n")
        self.link("alias.md", "real.md")
        self.write("README.md", "[Alias](alias.md#anything)\n")
        self.passes()

    def test_documents_behind_a_symlinked_directory_are_not_read(self):
        self.write("docs/guide.md", "# Guide\n")
        (self.repo / "docs").rename(self.tmp / "old")
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "guide.md").write_text("[x](missing.md)\nAs of 2026-01-01 outside text\n")
        (self.repo / "docs").symlink_to(outside)
        self.assertNotIn("outside text", self.passes().stdout)

    def test_valid_links_pass(self):
        self.write("docs/a b.md", "# Ünïcode Ärger\n\n# Über\n\n## `code` and [link](a%20b.md) ##\n")
        self.write("docs/ü.md", "# Ü\n")
        self.write("docs/new\nline.md", "# Line\n")
        self.write("docs/100%zz.md", "# Odd\n")
        self.write("docs/dup.md", "# A\n\n# A-1\n\n# A\n\n# A\n\n# 100% done!\n")
        self.write("sub/other.md", "# Other\n")
        self.write(
            "docs/index.md",
            "[Rel](a%20b.md) [Query](a%20b.md?x=1#%C3%BCber)\n"
            "[Unicode](a%20b.md#ünïcode-ärger) [Encoded](%C3%BC.md#%C3%BC)\n"
            "[Newline](new%0Aline.md#line)\n"
            "[Dup](dup.md#a) [Dup1](dup.md#a-1) [Dup2](dup.md#a-2) [Dup3](dup.md#a-3)\n"
            "[Code](a%20b.md#code-and-link)\n"
            "[Symbols](dup.md#100-done)\n"
            "[Rooted](/sub/other.md#other) [Dir](../sub/) [Root](/) [Here](.)\n"
            "[Malformed escape](100%zz.md)\n"
            "[Angle](<a b.md#über>)\n",
        )
        self.passes()

    def test_anchor_suffix_collisions_and_bad_fragments_fail(self):
        self.write("dup.md", "# A\n\n# A-1\n\n# A\n")
        self.write("README.md", "[ok](dup.md#a-2)\n[no](dup.md#a-3)\n[bad](dup.md#%zz)\n")
        self.broken(
            "README.md:2: missing heading dup.md#a-3",
            "README.md:3: missing heading dup.md#%zz",
        )

    def test_unclosed_fence_hides_the_rest_of_the_file(self):
        self.write(
            "README.md",
            "[Seen](gone.md)\n"
            "````\n[Hidden](a.md)\n```\n[Still hidden](b.md)\n"
            "~~~\n[Not closed by a different fence](c.md)\n"
            "````\n"
            "~~~ info\n[Hidden](d.md)\n~~~\n"
            "   ~~~~\n[Hidden](e.md)\n~~~\n[Hidden](f.md)\n",
        )
        self.broken("README.md:1: missing link destination gone.md")

    def test_fenced_blocks_and_inline_code_are_ignored(self):
        self.write(
            "README.md",
            "```\n[a](x.md)\n```\n"
            "~~~~\n[b](y.md)\n~~~~~\n"
            "``a `[c](z.md)` b``\n"
            "Text [ok](README.md) and `[d](w.md)`\n",
        )
        self.passes()

    def test_external_links_are_skipped(self):
        self.write(
            "README.md",
            "[a](https://example.org/x) [b](mailto:me@example.org) [c](//example.org/x)\n"
            "[d](HTTP://EXAMPLE.ORG)\n",
        )
        self.passes()

    def test_nested_project_uses_its_own_root(self):
        self.write("subfolder/README.md", "[Guide](/docs/guide.md#start)\n[Up](../top.md)\n")
        self.write("subfolder/docs/guide.md", "# Start\n")
        self.write("README.md", "[Missing file outside the project](missing.md)\n")
        self.write("top.md", "# Top\n")
        result = self.check(self.repo / "subfolder")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(
            result.stdout.splitlines()[:2],
            ["BROKEN (1)", "README.md:2: link escapes the project: ../top.md"],
        )
        self.assertNotIn("missing.md", result.stdout)

    def test_missing_tracked_markdown_file_is_reported(self):
        self.write("gone.md", "# Gone\n")
        self.write("README.md", "# Readme\n")
        (self.repo / "gone.md").unlink()
        self.broken("gone.md: missing tracked Markdown file")

    def test_errors_exit_two_with_a_reason(self):
        result = self.check(self.tmp / "absent")
        self.assertEqual(result.returncode, 2)
        self.assertIn("not a directory", result.stderr)
        plain = self.tmp / "plain"
        plain.mkdir()
        result = self.check(plain)
        self.assertEqual(result.returncode, 2)
        self.assertIn("not a git repository", result.stderr.lower())
        self.assertEqual(result.stdout, "")

    def test_missing_jq_exits_two(self):
        self.write("README.md", "# Readme\n")
        empty = self.tmp / "nothing"
        empty.mkdir()
        for name in ("git", "bash", "mktemp", "sort", "rm", "env", "dirname"):
            found = subprocess.run(
                ["bash", "-c", f"command -v {name}"], capture_output=True, text=True
            ).stdout.strip()
            if found:
                (empty / name).symlink_to(found)
        result = subprocess.run(
            [empty / "bash", CHECKER, self.repo],
            check=False,
            capture_output=True,
            text=True,
            env={"PATH": str(empty)},
        )
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("jq is required", result.stderr)

    def test_failed_git_after_output_exits_two(self):
        self.write("README.md", "[x](missing.md)\n")
        folder = self.fake("git", "printf 'README.md\\0'; echo 'boom' >&2; exit 5")
        result = self.check(path=folder)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("boom", result.stderr)
        self.assertNotIn("BROKEN", result.stdout)

    def test_failed_jq_after_output_exits_two(self):
        self.write("README.md", "[x](missing.md)\n")
        folder = self.fake("jq", "printf 'A\\0README.md\\0\\0x\\0\\0\\0'; echo 'jq boom' >&2; exit 3")
        result = self.check(path=folder)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("jq boom", result.stderr)
        self.assertNotIn("BROKEN", result.stdout)


if __name__ == "__main__":
    unittest.main()
