"""Tests for the agent-connection wizard (scripts/factory_setup.py)."""

from __future__ import annotations

import io
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import factory_setup as fs  # noqa: E402


class ProviderTableTest(unittest.TestCase):
    def test_script_is_executable(self) -> None:
        script = SCRIPTS / "factory_setup.py"
        self.assertTrue(os.access(script, os.X_OK), f"{script} must be executable")

    def test_order_matches_providers(self) -> None:
        self.assertEqual(set(fs.ORDER), set(fs.PROVIDERS))

    def test_every_provider_has_required_fields(self) -> None:
        for pid, p in fs.PROVIDERS.items():
            for key in ("label", "bin", "install", "login", "login_note", "template", "docs"):
                self.assertIn(key, p, f"{pid} missing {key}")
            self.assertTrue(p["label"])

    def test_known_providers_have_a_default_command(self) -> None:
        for pid in ("claude", "codex", "cursor", "gemini"):
            cmd = fs.render_command(pid)
            self.assertIn("{prompt_file}", cmd, f"{pid} template should use the prompt file")

    def test_custom_has_no_default_command(self) -> None:
        self.assertEqual(fs.render_command("custom"), "")

    def test_unknown_provider_raises(self) -> None:
        with self.assertRaises(ValueError):
            fs.render_command("nope")
        with self.assertRaises(ValueError):
            fs.compose_env("nope", "x")

    def test_install_provider_custom_is_noop(self) -> None:
        self.assertFalse(fs.install_provider("custom"))

    def test_install_provider_returns_false_on_nonzero_exit(self) -> None:
        with mock.patch.object(fs.subprocess, "run", return_value=mock.Mock(returncode=1)):
            self.assertFalse(fs.install_provider("codex"))


class EnvFileTest(unittest.TestCase):
    def test_write_then_read_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / ".factory" / "agent.env"
            cmd = 'codex exec --full-auto "$(cat {prompt_file})"'
            fs.write_agent_env(fs.compose_env("codex", cmd), path)
            got = fs.read_agent_env(path)
            self.assertEqual(got["FACTORY_AGENT_PROVIDER"], "codex")
            self.assertEqual(got["FACTORY_AGENT_CMD"], cmd)
            # Check strict permissions: 0600 file, 0700 .factory dir
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)

    def test_single_quotes_and_metacharacters_roundtrip_and_shell_safe(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / ".factory" / "agent.env"
            cmd = "my-agent --note 'it'\"'\"'s $HOME $(id) `uname`; rm -rf /' -p \"$(cat {prompt_file})\""
            fs.write_agent_env({"FACTORY_AGENT_PROVIDER": "custom", "FACTORY_AGENT_CMD": cmd}, path)
            got = fs.read_agent_env(path)
            self.assertEqual(got["FACTORY_AGENT_CMD"], cmd)

            # Sourcing in bash must reproduce the exact string without expanding $() or backticks
            res = subprocess.run(
                ["bash", "-c", 'source "$1" && printf "%s" "$FACTORY_AGENT_CMD"', "_", str(path)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(res.stdout, cmd)

    def test_write_rejects_newlines_and_nul(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "agent.env"
            for bad_val in ("cmd\necho pwned", "cmd\recho", "cmd\x00x"):
                with self.assertRaises(ValueError):
                    fs.write_agent_env({"FACTORY_AGENT_CMD": bad_val}, path)
            with self.assertRaises(ValueError):
                fs.write_agent_env({"BAD\nKEY": "ok"}, path)

    def test_read_missing_file_is_empty(self) -> None:
        self.assertEqual(fs.read_agent_env(Path("/no/such/agent.env")), {})

    def test_load_does_not_override_existing(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "agent.env"
            fs.write_agent_env({"FACTORY_AGENT_CMD": "saved-cmd"}, path)
            env = {"FACTORY_AGENT_CMD": "explicit-cmd"}
            applied = fs.load_agent_env(path, env)
            self.assertEqual(env["FACTORY_AGENT_CMD"], "explicit-cmd")
            self.assertNotIn("FACTORY_AGENT_CMD", applied)

    def test_load_applies_when_absent(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "agent.env"
            fs.write_agent_env({"FACTORY_AGENT_CMD": "saved-cmd"}, path)
            env: dict[str, str] = {}
            applied = fs.load_agent_env(path, env)
            self.assertEqual(env["FACTORY_AGENT_CMD"], "saved-cmd")
            self.assertEqual(applied["FACTORY_AGENT_CMD"], "saved-cmd")


class MainTest(unittest.TestCase):
    def _redirect(self, d: str) -> Path:
        path = Path(d) / ".factory" / "agent.env"
        fs.ENV_FILE = path
        return path

    def test_provider_no_login_writes_env(self) -> None:
        saved = fs.ENV_FILE
        try:
            with tempfile.TemporaryDirectory() as d:
                path = self._redirect(d)
                rc = fs.main(["--provider", "codex", "--no-login"])
                self.assertEqual(rc, 0)
                got = fs.read_agent_env(path)
                self.assertEqual(got["FACTORY_AGENT_PROVIDER"], "codex")
                self.assertEqual(got["FACTORY_AGENT_CMD"], fs.render_command("codex"))
        finally:
            fs.ENV_FILE = saved

    def test_custom_command_override(self) -> None:
        saved = fs.ENV_FILE
        try:
            with tempfile.TemporaryDirectory() as d:
                path = self._redirect(d)
                rc = fs.main(["--provider", "custom", "--no-login", "--command", "my-agent {slug}"])
                self.assertEqual(rc, 0)
                self.assertEqual(fs.read_agent_env(path)["FACTORY_AGENT_CMD"], "my-agent {slug}")
        finally:
            fs.ENV_FILE = saved

    def test_print_uses_posix_shlex_quote(self) -> None:
        saved_file = fs.ENV_FILE
        saved_cmd = os.environ.pop("FACTORY_AGENT_CMD", None)
        try:
            with tempfile.TemporaryDirectory() as d:
                path = self._redirect(d)
                cmd = "my-agent --msg 'can'\"'\"'t $(id)' -p \"$(cat {prompt_file})\""
                fs.write_agent_env({"FACTORY_AGENT_PROVIDER": "custom", "FACTORY_AGENT_CMD": cmd}, path)
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = fs.main(["--print"])
                self.assertEqual(rc, 0)
                export_line = buf.getvalue().strip()
                res = subprocess.run(
                    ["bash", "-c", f'{export_line}; printf "%s" "$FACTORY_AGENT_CMD"'],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertEqual(res.stdout, cmd)
        finally:
            fs.ENV_FILE = saved_file
            if saved_cmd is not None:
                os.environ["FACTORY_AGENT_CMD"] = saved_cmd

    def test_failed_install_exits_nonzero_without_writing_env(self) -> None:
        saved = fs.ENV_FILE
        try:
            with tempfile.TemporaryDirectory() as d:
                path = self._redirect(d)
                with (
                    mock.patch.object(fs, "is_installed", return_value=False),
                    mock.patch.object(fs, "install_provider", return_value=False),
                ):
                    rc = fs.main(["--provider", "codex", "--install", "--no-login"])
                self.assertNotEqual(rc, 0)
                self.assertFalse(path.exists())
        finally:
            fs.ENV_FILE = saved

    def test_status_runs(self) -> None:
        saved = fs.ENV_FILE
        try:
            with tempfile.TemporaryDirectory() as d:
                self._redirect(d)
                self.assertEqual(fs.main(["--status"]), 0)
        finally:
            fs.ENV_FILE = saved


if __name__ == "__main__":
    unittest.main()
