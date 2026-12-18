"""Check the version comparison the doctor uses for its minimum versions."""

import subprocess
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1] / "scripts/project.sh"


def at_least(version, minimum):
    script = 'source "$1"; version_at_least "$2" "$3"'
    result = subprocess.run(["bash", "-c", script, "bash", PROJECT, version, minimum], capture_output=True)
    return result.returncode == 0


class VersionAtLeast(unittest.TestCase):
    def test_bash_minimum(self):
        for version in ("5.2", "5.2.0", "5.3.3", "6.0", "10.1"):
            self.assertTrue(at_least(version, "5.2"), version)
        for version in ("3.2.57", "4.4.20", "5.1.16", "5"):
            self.assertFalse(at_least(version, "5.2"), version)

    def test_jq_minimum(self):
        for version in ("1.8.1", "1.8.2", "1.10.0", "2.0"):
            self.assertTrue(at_least(version, "1.8.1"), version)
        for version in ("1.7.1", "1.8.0", "1.8", "1.6"):
            self.assertFalse(at_least(version, "1.8.1"), version)

    def test_malformed_version_is_refused(self):
        for version in ("", "x.y", "1.8.1rc1", "-1.9", "2.0rc1", "1.8.1.invalid", "1..9", "jq-1.8.1"):
            self.assertFalse(at_least(version, "1.8.1"), version)

    def test_doctor_reports_bash(self):
        doctor = Path(__file__).resolve().parents[1] / "scripts/doctor.sh"
        result = subprocess.run(["bash", doctor], capture_output=True, text=True)
        self.assertRegex(result.stdout + result.stderr, r"(?m)^bash: \d+\.\d+\.\d+")


if __name__ == "__main__":
    unittest.main()
