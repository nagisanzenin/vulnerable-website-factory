"""Tests for the end-to-end build orchestrator (select -> prompt -> verify -> register -> deploy)."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import build_challenge as bc  # noqa: E402
import factory_setup as fs  # noqa: E402

REGISTRY = json.loads((ROOT / "coverage" / "registry.json").read_text(encoding="utf-8"))


class RegisterTest(unittest.TestCase):
    def _tmp_registry(self, tmp: Path, labs=None) -> Path:
        path = tmp / "registry.json"
        items = list(REGISTRY["labs"]) if labs is None else list(labs)
        path.write_text(json.dumps({"labs": items}, indent=2) + "\n", encoding="utf-8")
        return path

    def test_register_appends_row(self) -> None:
        with TemporaryDirectory() as d:
            reg = self._tmp_registry(Path(d))
            before = len(json.loads(reg.read_text())["labs"])
            added = bc.register(reg, "education-v05-easy", "V05", "education", "easy")
            self.assertTrue(added)
            labs = json.loads(reg.read_text())["labs"]
            self.assertEqual(len(labs), before + 1)
            row = labs[-1]
            self.assertEqual(row["id"], "education-v05-easy")
            self.assertEqual(row["class"], "V05")
            self.assertEqual(row["industry"], "education")
            self.assertEqual(row["difficulty"], "easy")

    def test_register_is_idempotent(self) -> None:
        with TemporaryDirectory() as d:
            reg = self._tmp_registry(Path(d))
            self.assertTrue(bc.register(reg, "education-v05-easy", "V05", "education", "easy"))
            self.assertFalse(bc.register(reg, "education-v05-easy", "V05", "education", "easy"))

    def test_register_promotes_in_progress_to_built(self) -> None:
        with TemporaryDirectory() as d:
            reg = self._tmp_registry(
                Path(d),
                labs=[
                    {
                        "id": "banking-v01-easy",
                        "class": "V01",
                        "also_classes": [],
                        "industry": "banking",
                        "difficulty": "easy",
                        "shape": "single",
                        "status": "in_progress",
                    }
                ],
            )
            promoted = bc.register(reg, "banking-v01-easy", "V01", "banking", "easy")
            self.assertTrue(promoted)
            labs = json.loads(reg.read_text())["labs"]
            self.assertEqual(len(labs), 1)
            self.assertEqual(labs[0]["status"], "built")

    def test_unique_slug_includes_difficulty_and_avoids_collision(self) -> None:
        reg = {"labs": [{"id": "banking-v01-easy"}, {"id": "banking-v01-easy-2"}]}
        self.assertEqual(bc._unique_slug(reg, "banking", "V01", "hard"), "banking-v01-hard")
        self.assertEqual(bc._unique_slug(reg, "banking", "V01", "easy"), "banking-v01-easy-3")


class RenderAgentCmdTest(unittest.TestCase):
    def test_preserves_literal_braces_and_prevents_shell_injection(self) -> None:
        with TemporaryDirectory() as d:
            marker = Path(d) / "pwned"
            evil_dir = Path(d) / f"dir with spaces/$(touch {marker})"
            evil_dir.mkdir(parents=True)
            pf = evil_dir / "BUILD_PROMPT.txt"
            pf.write_text("hello prompt", encoding="utf-8")
            slug = "banking-v01-easy"
            lab_dir = evil_dir / slug

            templates = [
                'echo \'{"a": 1}\' >/dev/null && cat {prompt_file}',
                'printf "%s" "$(cat {prompt_file})"',
                'cat "{prompt_file}"',
                'mkdir -p "{workdir}/{slug}" && cat {prompt_file}',
            ]
            for tmpl in templates:
                rendered = bc.render_agent_cmd(
                    tmpl, prompt_file=pf, workdir=evil_dir, slug=slug, lab_dir=lab_dir
                )
                res = subprocess.run(rendered, shell=True, capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, f"{tmpl} -> {rendered}: {res.stderr}")
                self.assertEqual(res.stdout, "hello prompt", f"{tmpl} -> {rendered}")
                self.assertFalse(marker.exists(), f"injection occurred for {tmpl} -> {rendered}")
            self.assertTrue(lab_dir.is_dir())


class FindLabDirTest(unittest.TestCase):
    def test_prefers_named_subfolder(self) -> None:
        with TemporaryDirectory() as d:
            wd = Path(d)
            (wd / "education-v05-easy").mkdir()
            self.assertEqual(bc._find_lab_dir(wd, "education-v05-easy"), wd / "education-v05-easy")

    def test_falls_back_to_workdir_with_dockerfile_or_docker_compose(self) -> None:
        with TemporaryDirectory() as d:
            wd = Path(d)
            (wd / "Dockerfile").write_text("FROM scratch\n")
            self.assertEqual(bc._find_lab_dir(wd, "education-v05-easy"), wd)
        with TemporaryDirectory() as d:
            wd = Path(d)
            (wd / "docker-compose.yml").write_text("services: {}\n")
            self.assertEqual(bc._find_lab_dir(wd, "education-v05-expert"), wd)


class ComposeVerifyTest(unittest.TestCase):
    def test_verify_compose_lab_checks_dockerfile(self) -> None:
        with TemporaryDirectory() as d:
            lab = Path(d)
            (lab / "docker-compose.yml").write_text("services:\n  app:\n    build: .\n")
            ok, out = bc.verify(lab)
            self.assertFalse(ok)
            self.assertIn("missing Dockerfile", out)

            (lab / "Dockerfile").write_text("FROM node:20-alpine\n")
            ok2, out2 = bc.verify(lab)
            self.assertTrue(ok2, out2)


class PlanAndPipelineTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self._saved_env_file = fs.ENV_FILE
        fs.ENV_FILE = Path(self._tmp.name) / ".factory" / "agent.env"
        self._saved_cmd = os.environ.pop("FACTORY_AGENT_CMD", None)

    def tearDown(self) -> None:
        fs.ENV_FILE = self._saved_env_file
        self._tmp.cleanup()
        if self._saved_cmd is not None:
            os.environ["FACTORY_AGENT_CMD"] = self._saved_cmd
        else:
            os.environ.pop("FACTORY_AGENT_CMD", None)

    def test_plan_mode_writes_prompt_and_exits_zero(self) -> None:
        with TemporaryDirectory() as d:
            wd = Path(d) / "runs"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = bc.main(["--workdir", str(wd), "--difficulty", "easy"])
            self.assertEqual(rc, 0)
            self.assertTrue((wd / "BUILD_PROMPT.txt").is_file())
            self.assertIn("selected:", buf.getvalue())
            self.assertIn("--verify-only", buf.getvalue())

    def test_autoloads_agent_env_and_dry_run_skips_it(self) -> None:
        fs.write_agent_env(
            {"FACTORY_AGENT_PROVIDER": "custom", "FACTORY_AGENT_CMD": "mkdir -p {lab_dir} && touch {lab_dir}/built"}
        )
        with TemporaryDirectory() as d:
            wd_dry = Path(d) / "dry"
            rc_dry = bc.main(["--workdir", str(wd_dry), "--difficulty", "easy", "--dry-run"])
            self.assertEqual(rc_dry, 0)
            self.assertEqual(list(wd_dry.glob("*/built")), [])

            wd_real = Path(d) / "real"
            reg = Path(d) / "registry.json"
            reg.write_text(json.dumps({"labs": []}) + "\n", encoding="utf-8")
            with mock.patch.object(bc, "verify", return_value=(True, "PASS")):
                rc_real = bc.main(["--workdir", str(wd_real), "--registry", str(reg),
                                   "--class", "V01", "--industry", "banking", "--difficulty", "easy",
                                   "--register"])
            self.assertEqual(rc_real, 0)
            self.assertTrue((wd_real / "banking-v01-easy" / "built").is_file())
            labs = json.loads(reg.read_text())["labs"]
            self.assertEqual(labs[-1]["id"], "banking-v01-easy")

    def test_local_only_forces_no_tunnel_unless_override(self) -> None:
        calls: list[tuple[Path, bool, str]] = []

        def fake_deploy(lab_dir: Path, tunnel: bool, protocol: str = "auto") -> int:
            calls.append((lab_dir, tunnel, protocol))
            return 0

        with TemporaryDirectory() as d:
            wd = Path(d) / "runs"
            reg = Path(d) / "registry.json"
            reg.write_text(json.dumps({"labs": []}) + "\n", encoding="utf-8")
            with (
                mock.patch.object(bc, "verify", return_value=(True, "PASS")),
                mock.patch.object(bc, "deploy", side_effect=fake_deploy),
            ):
                rc1 = bc.main([
                    "--workdir", str(wd), "--registry", str(reg),
                    "--class", "V05", "--industry", "banking", "--difficulty", "easy",
                    "--agent-cmd", "mkdir -p {lab_dir}", "--deploy",
                ])
                rc2 = bc.main([
                    "--workdir", str(wd), "--registry", str(reg),
                    "--class", "V05", "--industry", "banking", "--difficulty", "easy",
                    "--agent-cmd", "mkdir -p {lab_dir}", "--deploy", "--allow-public-local-only",
                ])
        self.assertEqual(rc1, 0)
        self.assertEqual(rc2, 0)
        self.assertEqual([c[1] for c in calls], [False, True])

    def test_unknown_filter_exits_two(self) -> None:
        with TemporaryDirectory() as d:
            rc = bc.main(["--workdir", str(Path(d) / "runs"), "--class", "V99"])
            self.assertEqual(rc, 2)

    def test_invalid_protocol_exits_two(self) -> None:
        with self.assertRaises(SystemExit) as ctx:
            bc.main(["--protocol", "invalid"])
        self.assertEqual(ctx.exception.code, 2)


class VerifyOnlyTest(unittest.TestCase):
    def test_missing_dir_exits_two(self) -> None:
        rc = bc.main(["--verify-only", "/tmp/does-not-exist-xyz"])
        self.assertEqual(rc, 2)

    def test_register_requires_cell_fields(self) -> None:
        with mock.patch.object(bc, "verify", return_value=(True, "ok")):
            with TemporaryDirectory() as d:
                rc = bc.main(["--verify-only", d, "--register"])
                self.assertEqual(rc, 2)  # missing --class/--industry/--difficulty

    def test_register_rejects_invalid_taxonomy_cell(self) -> None:
        with mock.patch.object(bc, "verify", return_value=(True, "ok")):
            with TemporaryDirectory() as d:
                reg = Path(d) / "registry.json"
                reg.write_text(json.dumps({"labs": []}) + "\n", encoding="utf-8")
                rc = bc.main([
                    "--verify-only", d, "--registry", str(reg),
                    "--class", "V99", "--industry", "education", "--difficulty", "easy",
                    "--register",
                ])
                self.assertEqual(rc, 2)

    def test_verify_pass_then_register(self) -> None:
        with mock.patch.object(bc, "verify", return_value=(True, "ok")):
            with TemporaryDirectory() as d:
                lab = Path(d) / "education-v05-easy"
                lab.mkdir()
                reg = Path(d) / "registry.json"
                reg.write_text(json.dumps({"labs": []}, indent=2) + "\n", encoding="utf-8")
                rc = bc.main(["--verify-only", str(lab), "--registry", str(reg),
                              "--class", "V05", "--industry", "education", "--difficulty", "easy",
                              "--register"])
                self.assertEqual(rc, 0)
                labs = json.loads(reg.read_text())["labs"]
                self.assertEqual(labs[-1]["id"], "education-v05-easy")


if __name__ == "__main__":
    unittest.main()
