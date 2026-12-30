"""A script that is run by path must be committed executable, or a clean clone cannot run it."""
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class Modes(unittest.TestCase):
    def test_every_script_with_a_shebang_is_committed_executable(self):
        listed = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-s"], capture_output=True, text=True)
        if listed.returncode or not listed.stdout:
            self.skipTest("not a git checkout")
        wrong = [path for line in listed.stdout.splitlines() for mode, path in [(line[:6], line.split("\t", 1)[1])]
                 if mode == "100644" and (ROOT / path).is_file() and (ROOT / path).read_bytes()[:2] == b"#!"]
        self.assertEqual(wrong, [])


if __name__ == "__main__":
    unittest.main()
