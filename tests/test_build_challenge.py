"""Tests for the end-to-end build orchestrator (select -> prompt -> verify -> register -> deploy)."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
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

    def test_unique_slug_also_avoids_an_existing_folder(self) -> None:
        with TemporaryDirectory() as d:
            (Path(d) / "banking-v01-hard").mkdir()
            self.assertEqual(bc._unique_slug({"labs": []}, "banking", "V01", "hard", workdir=Path(d)),
                             "banking-v01-hard-2")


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

    def _empty_registry(self, d: str) -> str:
        reg = Path(d) / "registry.json"
        reg.write_text(json.dumps({"labs": []}) + "\n", encoding="utf-8")
        return str(reg)

    def test_plan_mode_generates_the_chassis_lab_and_a_short_prompt(self) -> None:
        with TemporaryDirectory() as d:
            wd = Path(d) / "runs"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = bc.main(["--workdir", str(wd), "--registry", self._empty_registry(d),
                              "--class", "V04", "--industry", "insurance", "--difficulty", "easy"])
            self.assertEqual(rc, 0)
            lab = wd / "insurance-v04-easy"
            self.assertTrue((lab / "Dockerfile").is_file())
            self.assertTrue((lab / "src" / "slots" / "record-read.secure.js").is_file())
            prompt = (wd / "BUILD_PROMPT.txt").read_text(encoding="utf-8")
            self.assertIn("15-chassis-lab.md", prompt)
            self.assertIn("record-read.vulnerable.js", prompt)
            self.assertIn(str(lab.resolve()), prompt)
            self.assertIn("selected:", buf.getvalue())
            self.assertIn("generate:", buf.getvalue())
            self.assertIn("--verify-only", buf.getvalue())

    def test_dry_run_writes_the_chassis_prompt_without_a_lab_folder(self) -> None:
        with TemporaryDirectory() as d:
            wd = Path(d) / "runs"
            rc = bc.main(["--workdir", str(wd), "--registry", self._empty_registry(d),
                          "--class", "V04", "--industry", "insurance",
                          "--difficulty", "easy", "--dry-run"])
            self.assertEqual(rc, 0)
            self.assertFalse((wd / "insurance-v04-easy").exists())
            prompt = (wd / "BUILD_PROMPT.txt").read_text(encoding="utf-8")
            self.assertIn(str((wd / "insurance-v04-easy").resolve()), prompt)

    def test_no_chassis_and_expert_keep_the_full_prompt(self) -> None:
        with TemporaryDirectory() as d:
            wd = Path(d) / "runs"
            reg = self._empty_registry(d)
            rc = bc.main(["--workdir", str(wd), "--registry", reg, "--class", "V04",
                          "--industry", "insurance", "--difficulty", "easy",
                          "--no-chassis", "--dry-run"])
            self.assertEqual(rc, 0)
            self.assertIn("standalone single-container lab", (wd / "BUILD_PROMPT.txt").read_text())
            rc = bc.main(["--workdir", str(wd), "--registry", reg, "--difficulty", "expert", "--dry-run"])
            self.assertEqual(rc, 0)
            self.assertIn("enterprise base", (wd / "BUILD_PROMPT.txt").read_text())
            self.assertFalse(any(p.name.endswith("-expert") for p in wd.iterdir() if p.is_dir()))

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
            with mock.patch.object(bc, "docker_available", return_value=True), \
                    mock.patch.object(bc, "verify", return_value=(True, "PASS")):
                rc_real = bc.main(["--workdir", str(wd_real), "--registry", str(reg),
                                   "--class", "V01", "--industry", "banking", "--difficulty", "easy",
                                   "--register"])
            self.assertEqual(rc_real, 0)
            self.assertTrue((wd_real / "banking-v01-easy" / "built").is_file())
            # The chassis lab was generated before the agent ran.
            self.assertTrue((wd_real / "banking-v01-easy" / "src" / "app.js").is_file())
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
                mock.patch.object(bc, "docker_available", return_value=True),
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

    def test_upload_class_is_local_only_unless_override(self) -> None:
        calls: list[bool] = []

        def fake_deploy(lab_dir: Path, tunnel: bool, protocol: str = "auto") -> int:
            calls.append(tunnel)
            return 0

        with TemporaryDirectory() as d:
            wd = Path(d) / "runs"
            reg = Path(d) / "registry.json"
            reg.write_text(json.dumps({"labs": []}) + "\n", encoding="utf-8")
            with (
                mock.patch.object(bc, "docker_available", return_value=True),
                mock.patch.object(bc, "verify", return_value=(True, "PASS")),
                mock.patch.object(bc, "deploy", side_effect=fake_deploy),
            ):
                rc1 = bc.main([
                    "--workdir", str(wd), "--registry", str(reg),
                    "--class", "V09", "--industry", "hr-payroll", "--difficulty", "easy",
                    "--agent-cmd", "true", "--deploy",
                ])
                rc2 = bc.main([
                    "--workdir", str(wd), "--registry", str(reg),
                    "--class", "V09", "--industry", "hr-payroll", "--difficulty", "easy",
                    "--agent-cmd", "true", "--deploy", "--allow-public-local-only",
                ])
        self.assertEqual(rc1, 0)
        self.assertEqual(rc2, 0)
        self.assertEqual(calls, [False, True])

    def test_unknown_filter_exits_two(self) -> None:
        with TemporaryDirectory() as d:
            rc = bc.main(["--workdir", str(Path(d) / "runs"), "--class", "V99"])
            self.assertEqual(rc, 2)

    def test_invalid_protocol_exits_two(self) -> None:
        with self.assertRaises(SystemExit) as ctx:
            bc.main(["--protocol", "invalid"])
        self.assertEqual(ctx.exception.code, 2)


class FixRoundTest(PlanAndPipelineTest):
    def _registry(self, d: str) -> Path:
        reg = Path(d) / "registry.json"
        reg.write_text(json.dumps({"labs": []}) + "\n", encoding="utf-8")
        return reg

    def test_failed_gate_gets_fix_rounds_and_can_still_pass(self) -> None:
        with TemporaryDirectory() as d:
            wd = Path(d) / "runs"
            outcomes = iter([(False, "ERROR  exploit() not written\nFAIL"), (True, "PASS")])
            with mock.patch.object(bc, "docker_available", return_value=True), \
                    mock.patch.object(bc, "verify", side_effect=lambda lab: next(outcomes)):
                rc = bc.main(["--workdir", str(wd), "--registry", str(self._registry(d)),
                              "--class", "V04", "--industry", "insurance", "--difficulty", "easy",
                              "--agent-cmd", "true", "--register"])
            self.assertEqual(rc, 0)
            fix = (wd / "FIX_PROMPT.txt").read_text(encoding="utf-8")
            self.assertIn("FIX ROUND 1", fix)
            self.assertIn("exploit() not written", fix)
            self.assertIn("15-chassis-lab.md", fix)

    def test_fix_rounds_are_bounded(self) -> None:
        calls = []

        def always_fail(lab):
            calls.append(lab)
            return False, "FAIL  still broken"

        with TemporaryDirectory() as d:
            with mock.patch.object(bc, "docker_available", return_value=True), \
                    mock.patch.object(bc, "verify", side_effect=always_fail):
                rc = bc.main(["--workdir", str(Path(d) / "runs"), "--registry", str(self._registry(d)),
                              "--class", "V04", "--industry", "insurance", "--difficulty", "easy",
                              "--agent-cmd", "true", "--fix-rounds", "1"])
        self.assertEqual(rc, 1)
        self.assertEqual(len(calls), 2)

    def test_chassis_build_needs_docker_and_leaves_no_orphan_dir(self) -> None:
        with TemporaryDirectory() as d:
            wd = Path(d) / "runs"
            buf = io.StringIO()
            err = io.StringIO()
            with mock.patch.object(bc, "docker_available", return_value=False), \
                    redirect_stdout(buf), redirect_stderr(err):
                rc = bc.main(["--workdir", str(wd), "--registry", str(self._registry(d)),
                              "--class", "V04", "--industry", "insurance", "--difficulty", "easy",
                              "--agent-cmd", "true"])
            self.assertEqual(rc, 2)
            self.assertIn("docker", err.getvalue())
            self.assertFalse((wd / "insurance-v04-easy").exists())
            self.assertFalse((wd / "BUILD_PROMPT.txt").exists())

    def test_verify_lab_infra_exit_2_does_not_burn_fix_rounds(self) -> None:
        calls = []

        def fake_run(cmd, **kw):
            calls.append(Path(cmd[1]).name)
            if Path(cmd[1]).name == "check_lab.py":
                return subprocess.CompletedProcess(cmd, 0, "PASS: 0 error(s)\n", "")
            return subprocess.CompletedProcess(cmd, 2, "", "verify: ERROR could not build the chassis image\n")

        with TemporaryDirectory() as d:
            wd = Path(d) / "runs"
            buf = io.StringIO()
            err = io.StringIO()
            with mock.patch.object(bc, "docker_available", return_value=True), \
                    mock.patch.object(bc.subprocess, "run", side_effect=fake_run), \
                    redirect_stdout(buf), redirect_stderr(err):
                rc = bc.main(["--workdir", str(wd), "--registry", str(self._registry(d)),
                              "--class", "V04", "--industry", "insurance", "--difficulty", "easy",
                              "--agent-cmd", "true", "--fix-rounds", "3"])
            self.assertEqual(rc, 2)
            self.assertEqual(calls, ["check_lab.py", "verify_lab.py"])
            self.assertFalse((wd / "FIX_PROMPT.txt").exists())

    def test_relative_workdir_is_resolved_before_agent_runs(self) -> None:
        with TemporaryDirectory() as d:
            old_cwd = os.getcwd()
            os.chdir(d)
            try:
                reg = self._registry(d)
                captured = Path(d) / "captured.txt"
                cmd = f"printf '%s|%s' \"$FACTORY_WORKDIR\" \"$FACTORY_PROMPT_FILE\" > {bc.shlex.quote(str(captured))}"
                with mock.patch.object(bc, "docker_available", return_value=True), \
                        mock.patch.object(bc, "verify", return_value=(True, "PASS")):
                    rc = bc.main(["--workdir", "rel-runs", "--registry", str(reg),
                                  "--class", "V04", "--industry", "insurance", "--difficulty", "easy",
                                  "--agent-cmd", cmd])
                self.assertEqual(rc, 0)
                wd_str, pf_str = captured.read_text(encoding="utf-8").split("|", 1)
                expected_wd = (Path(d) / "rel-runs").resolve()
                self.assertEqual(Path(wd_str), expected_wd)
                self.assertEqual(Path(pf_str), expected_wd / "BUILD_PROMPT.txt")
            finally:
                os.chdir(old_cwd)


class AgentStreamAndDockerTest(unittest.TestCase):
    def test_format_agent_line_handles_nulls_errors_and_unknown_json(self) -> None:
        self.assertEqual(bc.format_agent_line("plain output"), ["plain output"])
        self.assertEqual(bc.format_agent_line("null"), ["null"])
        self.assertEqual(bc.format_agent_line("[1, 2]"), ["[1, 2]"])
        self.assertEqual(bc.format_agent_line('{"type": null}'), ['{"type": null}'])
        self.assertEqual(
            bc.format_agent_line('{"type": "error", "error": {"message": "rate limited"}}'),
            ["agent error: rate limited"],
        )
        self.assertEqual(
            bc.format_agent_line('{"type": "error", "message": "auth failed"}'),
            ["agent error: auth failed"],
        )
        self.assertEqual(bc.format_agent_line('{"type": "assistant", "message": null}'), [])
        self.assertEqual(bc.format_agent_line('{"type": "assistant", "message": {"content": null}}'), [])
        self.assertEqual(
            bc.format_agent_line(json.dumps({
                "type": "assistant",
                "message": {"content": [
                    None,
                    {"type": "text", "text": None},
                    {"type": "text", "text": "step 1\n\nstep 2"},
                    {"type": "tool_use", "name": "Bash", "input": None},
                    {"type": "tool_use", "name": "Edit", "input": {"file_path": "src/app.js"}},
                ]},
            })),
            ["step 1", "step 2", "> Bash: ", "> Edit: src/app.js"],
        )
        for noisy in ("system", "user", "rate_limit_event", "stream_event"):
            self.assertEqual(bc.format_agent_line(json.dumps({"type": noisy})), [])
        unknown = '{"type": "other_cli_event", "detail": "kept"}'
        self.assertEqual(bc.format_agent_line(unknown), [unknown])

    def test_run_agent_fails_when_stream_json_result_has_is_error(self) -> None:
        with TemporaryDirectory() as d:
            cmd = 'printf \'%s\\n\' \'{"type":"result","is_error":true,"result":"boom"}\''
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = bc.run_agent(cmd, Path(d), dict(os.environ))
            self.assertEqual(rc, 1)
            self.assertIn("agent failed: boom", buf.getvalue())

    def test_docker_available_checks_docker_info_and_honors_factory_docker(self) -> None:
        seen_cmds: list[list[str]] = []

        def fake_run(cmd, **kw):
            seen_cmds.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "ok", "")

        with mock.patch.dict(os.environ, {"FACTORY_DOCKER": "sudo docker"}), \
                mock.patch.object(bc.subprocess, "run", side_effect=fake_run):
            self.assertTrue(bc.docker_available())
        self.assertEqual(seen_cmds[-1], ["sudo", "docker", "info"])

        with mock.patch.dict(os.environ, {"FACTORY_DOCKER": ""}), \
                mock.patch.object(bc.subprocess, "run", side_effect=fake_run):
            self.assertTrue(bc.docker_available())
        self.assertEqual(seen_cmds[-1], ["docker", "info"])

        with mock.patch.object(bc.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, "", "no daemon")):
            self.assertFalse(bc.docker_available())

        with mock.patch.object(bc.subprocess, "run", side_effect=FileNotFoundError("docker")):
            self.assertFalse(bc.docker_available())


class ChassisGateTest(unittest.TestCase):
    def test_verify_runs_the_dual_oracle_only_for_chassis_labs(self) -> None:
        import verify_lab

        def fake_run(cmd, **kw):
            script = Path(cmd[1]).name
            return subprocess.CompletedProcess(cmd, 0, f"{script} ok\n", "")

        with TemporaryDirectory() as d:
            lab = Path(d) / "chassis-lab"
            lab.mkdir()
            (lab / "Dockerfile").write_text("ARG CHASSIS_IMAGE=vwf-chassis:1\nFROM ${CHASSIS_IMAGE}\n", encoding="utf-8")
            self.assertTrue(verify_lab.uses_chassis(lab))
            with mock.patch.object(bc.subprocess, "run", side_effect=fake_run) as run:
                ok, out = bc.verify(lab)
            self.assertTrue(ok)
            self.assertIn("check_lab.py ok", out)
            self.assertIn("verify_lab.py ok", out)
            self.assertEqual(run.call_count, 2)

            plain = Path(d) / "plain-lab"
            plain.mkdir()
            (plain / "Dockerfile").write_text("FROM node:20\n", encoding="utf-8")
            with mock.patch.object(bc.subprocess, "run", side_effect=fake_run) as run:
                ok, out = bc.verify(plain)
            self.assertTrue(ok)
            self.assertNotIn("verify_lab.py", out)
            self.assertEqual(run.call_count, 1)

    def test_failed_static_gate_skips_the_docker_pass(self) -> None:
        def fake_run(cmd, **kw):
            return subprocess.CompletedProcess(cmd, 1, "ERROR  nothing is declared vulnerable\n", "")

        with TemporaryDirectory() as d:
            lab = Path(d) / "chassis-lab"
            lab.mkdir()
            (lab / "Dockerfile").write_text("FROM vwf-chassis:1\n", encoding="utf-8")
            with mock.patch.object(bc.subprocess, "run", side_effect=fake_run) as run:
                ok, out = bc.verify(lab)
            self.assertFalse(ok)
            self.assertEqual(run.call_count, 1)

    def test_verify_rejects_chassis_lab_that_dropped_chassis_base_image(self) -> None:
        def fake_run(cmd, **kw):
            return subprocess.CompletedProcess(cmd, 0, "PASS: 0 error(s)\n", "")

        with TemporaryDirectory() as d:
            lab = Path(d) / "chassis-lab"
            (lab / "artifacts").mkdir(parents=True)
            (lab / "artifacts" / "lab.json").write_text(
                json.dumps({"generator": "scripts/new_lab.py"}), encoding="utf-8"
            )
            (lab / "Dockerfile").write_text("FROM node:22-bookworm-slim\n", encoding="utf-8")
            with mock.patch.object(bc.subprocess, "run", side_effect=fake_run) as run:
                ok, out = bc.verify(lab)
            self.assertFalse(ok)
            self.assertIn("drop the chassis base image", out)
            self.assertEqual(run.call_count, 1)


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
