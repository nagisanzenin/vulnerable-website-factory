"""The runner's browser quality gate, against a stub Docker. Nothing is built or run."""
import json
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

from orch import console, jobs, registry, runner, runnerapi, workflow
from tests.test_orch import Base

TESTER = "sha256:" + "c" * 64
STUB = Path(__file__).with_name("quality_docker.py").read_text()


def portal(functional=360, accessibility=94, failed=()):
    found = {"functional": functional, "accessibility": accessibility, "visual": 0}
    return {"passed": not failed, "checks": sum(found.values()), "failed": list(failed),
            "results": {kind: {"checks": count, "failed": [f for f in failed if f.startswith(kind)], "passed": []}
                        for kind, count in found.items()}}


class Gate(Base):
    def setUp(self):
        super().setUp()
        self.verifier = self.root / "verifier"
        axe = self.verifier / "tests/ui/node_modules/axe-core/axe.min.js"
        axe.parent.mkdir(parents=True)
        axe.write_text("// axe")
        (self.verifier / ".gitignore").write_text("tests/ui/node_modules/\n")
        git = lambda *a: subprocess.run(["git", "-C", str(self.verifier), "-c", "user.email=t@example.test", "-c",
                                         "user.name=t", *a], check=True, capture_output=True, text=True).stdout.strip()
        git("init", "-q")
        git("add", ".")
        git("commit", "-qm", "v")
        self.lab = self.root / "composed"
        self.lab.mkdir()
        (self.lab / "Dockerfile").write_text("ARG CHASSIS_IMAGE=vwf-chassis:2\nFROM ${CHASSIS_IMAGE}\n")
        self.stub = self.root / "docker.py"
        self.stub.write_text(STUB)
        self.set_mode()
        self.server = console.serve(self.store, "127.0.0.1", 0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        token = self.root / "token"
        token.write_text(runnerapi.add_runner(self.store, "r1"))
        token.chmod(0o600)
        self.sha = registry.tree_hash(self.lab)
        self.config = {
            "lab_execution": True,
            "name": "r1", "server": f"http://127.0.0.1:{self.server.server_address[1]}", "token_file": str(token),
            "workdir": str(self.root / "work"), "tester_image": TESTER,
            "verifier": {"path": str(self.verifier), "commit": git("rev-parse", "HEAD")},
            "artifacts": {"northgate": {"path": str(self.lab), "sha256": self.sha, "gate": "quality"}},
            "docker": [sys.executable, str(self.stub)]}
        self.agent = self.make_agent()

    def make_agent(self):
        agent = runner.Agent(self.config)
        agent.work.mkdir(parents=True, exist_ok=True)
        (agent.work / "logs").mkdir(exist_ok=True)
        return agent

    def set_mode(self, **mode):
        self.stub.with_suffix(".mode").write_text(json.dumps({"tester": TESTER, "portal": portal(), **mode}))

    def calls(self, *start):
        path = self.stub.with_suffix(".calls")
        rows = [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []
        return [r for r in rows if r[:len(start)] == list(start)]

    def job(self, **payload):
        return {"id": 7, "attempt": 1, "lease": "x", "kind": "quality", "timeout_s": 900,
                "payload": {"app_id": "northgate", "artifact": "northgate", "sha256": self.sha, **payload}}

    def test_a_pass_reports_provenance_and_counts(self):
        report = self.agent.quality(self.job())
        self.assertEqual(report["outcome"], "passed", report)
        quality = report["quality"]
        self.assertEqual(runnerapi._quality_problem(quality), "")
        self.assertEqual((quality["tester_image"], quality["app_image"], quality["base_image"]),
                         (TESTER, "sha256:" + "e" * 64, "sha256:" + "d" * 64))
        self.assertEqual(quality["gates"]["functional"], {"checks": 360, "failed": []})
        self.assertEqual((report["artifact_sha256"], report["verifier_commit"], report["docker"]),
                         (self.sha, self.config["verifier"]["commit"], "28.5.2"))
        for key in ("report_sha256", "axe_sha256"):
            self.assertRegex(quality[key], "^[0-9a-f]{64}$")
        self.assertRegex(report["log_sha256"], "^[0-9a-f]{64}$")

    def test_the_application_and_tester_are_isolated_and_bounded(self):
        self.agent.quality(self.job())
        build = self.calls("build")[0]
        self.assertEqual(build[1:3], ["--network", "none"])
        for app in self.calls("run", "-d"):
            for flag in ("--read-only", "--cap-drop", "no-new-privileges", "--memory", "--pids-limit",
                         "orch.runner=r1"):
                self.assertIn(flag, app)
            self.assertEqual(app[app.index("--network") + 1], "none")
            self.assertFalse({"-p", "--publish", "-v", "--privileged"} & set(app))
        self.assertEqual(len(self.calls("run", "-d")), 2)  # the gate gets a fresh application
        for tester in self.calls("run", "--rm"):
            self.assertRegex(tester[tester.index("--network") + 1], "^container:orch-")
            self.assertIn("orch.runner=r1", tester)
            self.assertIn(TESTER, tester)

    def test_evidence_is_kept_and_holds_no_run_secret(self):
        report = self.agent.quality(self.job())
        kept = self.agent.work / "logs" / "quality-7-1"
        self.assertTrue((kept / "portal.json").is_file() and (kept / "screenshots/home-1280.png").is_file())
        secrets = [line.split("=", 1)[1] for line in self.stub.with_suffix(".env").read_text().split()]
        self.assertEqual(len(secrets), 3)
        text = json.dumps(report) + "".join(p.read_text() for p in kept.glob("*") if p.suffix in (".log", ".json"))
        for value in secrets:
            self.assertNotIn(value, text)
        self.agent.sweep()
        self.assertFalse((self.agent.work / "jobs").exists())

    def test_nothing_short_of_a_complete_pass_passes(self):
        for mode, outcome in (
                ({"portal": portal(failed=["functional: sign in"]), "portal_exit": 1}, "failed"),
                ({"leak": True}, "failed"),
                ({"portal": portal(functional=0)}, "error"),
                ({"portal": portal(accessibility=0)}, "error"),
                ({"portal": None, "portal_exit": 1}, "error"),
                ({"portal": {"passed": True}}, "error"),
                ({"portal_exit": 2}, "error"),
                ({"probe": "OPEN ['1.1.1.1:443'] routes=1"}, "error"),
                ({"shape": "network=bridge ports=map[] readonly=true"}, "error"),
                ({"build_exit": 1}, "error"),
                ({"missing": [TESTER]}, "error"),
                ({"missing": ["vwf-chassis:2"]}, "error")):
            self.set_mode(**mode)
            report = self.agent.quality(self.job())
            self.assertEqual(report["outcome"], outcome, (mode, report))
            self.agent.sweep()

    def test_the_gate_never_runs_against_an_application_that_is_not_isolated(self):
        self.set_mode(probe="OPEN []")
        self.agent.quality(self.job())
        self.assertEqual([c for c in self.calls("run") if any("check_portal.py" in a for a in c)], [])

    def test_it_refuses_before_running_anything(self):
        cases = [({"lab_execution": False}, {}), ({}, {"sha256": "0" * 64}), ({}, {"artifact": "absent"}),
                 ({"tester_image": "orch-verify-tester:1"}, {}),
                 ({"artifacts": {"northgate": {"path": str(self.lab), "sha256": self.sha}}}, {})]
        for config, payload in cases:
            original = dict(self.config)
            self.config.update(config)
            report = self.make_agent().quality(self.job(**payload))
            self.config = original
            self.assertEqual(report["outcome"], "error", (config, payload))
        self.assertEqual(self.calls("build") + self.calls("run"), [])
        (self.verifier / "tests/ui/node_modules/axe-core/axe.min.js").unlink()
        self.assertIn("axe", self.make_agent().quality(self.job())["error"])
        self.assertEqual(self.calls("build"), [])

    def test_a_quality_artifact_is_never_verified_or_experimented_on(self):
        self.config["evaluation"] = self.config["verifier"]
        agent = self.make_agent()
        for report in (agent.verify(self.job()), agent.experiment(self.job())):
            self.assertEqual(report["outcome"], "error")
            self.assertIn("quality", report["error"])
        self.assertEqual(self.calls("build") + self.calls("run"), [])

    def test_an_unknown_gate_name_is_refused_at_start(self):
        self.config["artifacts"]["northgate"]["gate"] = "anything"
        with self.assertRaises(runner.Refused):
            runner.Agent(self.config)

    # ---- through the control plane ----
    def submit(self):
        registry._insert(self.store, "northgate", "candidate", None, {"registered": "cli"})
        registry.locate(self.store, "northgate", "r1", "northgate")
        self.agent.heartbeat()
        workflow.start(self.store, "northgate", {"kind": "quality"}, "cli")

    def test_the_whole_path_ends_quality_verified_and_cleans_up(self):
        self.submit()
        self.assertTrue(self.agent.run_once())
        workflow.reconcile(self.store)
        row = registry.inventory(self.store)[0]
        self.assertEqual((row["quality"], row["vulnerability"], row["research"]),
                         ("Quality verified", "not verified", "not eligible"))
        self.assertTrue(self.calls("ps", "-a"))
        self.assertFalse((self.agent.work / "jobs").exists())

    def test_cancel_never_passes(self):
        self.set_mode(sleep=3)
        self.submit()
        thread = threading.Thread(target=self.agent.run_once)
        thread.start()
        while thread.is_alive() and not self.calls("run", "--rm"):
            time.sleep(0.05)
        jobs.cancel(self.store, jobs.listing(self.store, "running")[0]["id"])
        thread.join(30)
        workflow.reconcile(self.store)
        self.assertEqual(workflow.get(self.store, "northgate")["state"], "cancelled")
        self.assertEqual(self.store.all("SELECT * FROM quality_checks"), [])

    def test_a_job_past_its_time_limit_never_passes(self):
        self.set_mode(sleep=3)
        report = self.agent.watched({**self.job(), "timeout_s": 1}, self.agent.quality)
        self.assertEqual(report["outcome"], "error", report)


if __name__ == "__main__":
    unittest.main()
