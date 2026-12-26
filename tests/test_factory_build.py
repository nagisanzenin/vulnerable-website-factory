"""Tests for the one-button wrapper (scripts/factory-build.sh)."""

from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "factory-build.sh"


def run(args, env_extra=None):
    env = dict(os.environ)
    env.pop("FACTORY_AGENT_CMD", None)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, env=env)


class FactoryBuildTest(unittest.TestCase):
    def test_help_has_valid_cli_examples(self) -> None:
        res = run(["--help"])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertNotIn("claude --cwd", res.stdout)
        self.assertNotIn("claude -p \"$(cat {prompt_file})\" --cwd", res.stdout)
        self.assertNotIn("set -euo pipefail", res.stdout)
        self.assertIn("--allow-public-local-only", res.stdout)

    def test_dry_run_writes_prompt(self) -> None:
        with TemporaryDirectory() as d:
            wd = Path(d) / "runs"
            res = run(["--dry-run", "--difficulty", "easy", "--workdir", str(wd)])
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("selected:", res.stdout)
            self.assertTrue((wd / "BUILD_PROMPT.txt").is_file())

    def test_missing_agent_cmd_errors(self) -> None:
        if (ROOT / ".factory" / "agent.env").is_file():
            self.skipTest("local .factory/agent.env exists in checkout")
        with TemporaryDirectory() as d:
            res = run(["--workdir", str(Path(d) / "runs"), "--difficulty", "easy"])
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("FACTORY_AGENT_CMD", res.stderr)

    def test_unknown_option_and_missing_value_error(self) -> None:
        res = run(["--bogus"])
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("unknown option", res.stderr)

        for flag in ("--industry", "--class", "--difficulty", "--workdir", "--protocol"):
            res2 = run([flag])
            self.assertNotEqual(res2.returncode, 0)
            self.assertIn("requires a value", res2.stderr)

    def test_agent_cmd_runs_then_verify_gates(self) -> None:
        # The "agent" just makes an empty lab dir; the verify gate must then fail (not pass),
        # proving the pipeline runs the build and enforces check_lab before register/deploy.
        with TemporaryDirectory() as d:
            wd = Path(d) / "runs"
            res = run(
                ["--difficulty", "easy", "--no-chassis", "--workdir", str(wd), "--no-register", "--no-deploy"],
                env_extra={"FACTORY_AGENT_CMD": "mkdir -p {workdir}/{slug}"},
            )
            self.assertIn("build   :", res.stdout)
            self.assertIn("verify: FAIL", res.stdout)
            self.assertEqual(res.returncode, 1)


if __name__ == "__main__":
    unittest.main()
