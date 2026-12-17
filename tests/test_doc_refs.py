"""Check the portable documentation skill against independent Git projects."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CHECKER = Path(__file__).resolve().parents[1] / ".agents/skills/doc-update/check_refs.py"


class DocReferences(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="doc-update-")
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name)
        self.git("init", "-q")

    def git(self, *args):
        subprocess.run(["git", "-C", self.repo, *args], check=True, capture_output=True)

    def write(self, path, body):
        file = self.repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(body, encoding="utf-8")
        self.git("add", "--", path)

    def check(self, root=None):
        return subprocess.run(
            [sys.executable, CHECKER, root or self.repo],
            check=False,
            capture_output=True,
            text=True,
        )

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
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("BROKEN (0)", result.stdout)
        self.assertIn("MAYBE OLD (1)", result.stdout)

    def test_missing_targets_and_headings_fail(self):
        self.write("guide.md", "# Known heading\n")
        (self.repo / "local.md").write_text("# Untracked\n", encoding="utf-8")
        self.write(
            "README.md",
            "[Missing file](absent.md)\n"
            "[Missing heading](guide.md#gone)\n"
            "[Untracked file](local.md)\n",
        )
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("BROKEN (3)", result.stdout)
        self.assertIn("missing heading guide.md#gone", result.stdout)
        self.assertIn("missing link destination local.md", result.stdout)

    def test_nested_project_uses_its_own_root(self):
        self.write("subfolder/README.md", "[Guide](/docs/guide.md#start)\n")
        self.write("subfolder/docs/guide.md", "# Start\n")
        self.write("README.md", "[Missing file outside the project](missing.md)\n")
        result = self.check(self.repo / "subfolder")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("BROKEN (0)", result.stdout)


if __name__ == "__main__":
    unittest.main()
