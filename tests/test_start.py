"""Tests for the one-script bootstrap (start.sh)."""

from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "start.sh"


def run(args, env_extra=None):
    env = dict(os.environ)
    env.pop("FACTORY_AGENT_CMD", None)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, env=env)


class StartScriptTest(unittest.TestCase):
    def test_help_exits_zero(self) -> None:
        res = run(["--help"])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("One script", res.stdout)

    def test_unknown_option_errors(self) -> None:
        res = run(["--bogus"])
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("unknown option", res.stderr)

    def test_missing_option_value_errors(self) -> None:
        for flag in ("--host", "--port"):
            res = run([flag])
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("requires a value", res.stderr)

    def test_rejects_old_python_version(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            fake_py = Path(d) / "python3"
            fake_py.write_text(
                "#!/usr/bin/env bash\n"
                'if [[ "$*" == *"python_version"* ]]; then echo "3.9.18"; exit 0; fi\n'
                "exit 1\n",
                encoding="utf-8",
            )
            fake_py.chmod(stat.S_IRWXU)
            res = run(["--no-build", "--skip-setup", "--no-console"], env_extra={"PYTHON": str(fake_py)})
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("Python 3.10+", res.stderr)

    def test_preflight_only_completes(self) -> None:
        res = run(["--no-build", "--skip-setup", "--no-console"])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("python3", res.stdout)
        self.assertIn("Setup complete", res.stdout)

    def test_connected_env_skips_wizard(self) -> None:
        res = run(
            ["--no-build", "--no-console"],
            env_extra={"FACTORY_AGENT_CMD": "my-agent {prompt_file}"},
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Your AI is already connected", res.stdout)


if __name__ == "__main__":
    unittest.main()
