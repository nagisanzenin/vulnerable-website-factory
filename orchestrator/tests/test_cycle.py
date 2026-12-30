"""Acceptance: one complete research cycle on real Docker, with the pinned factory and evaluation code.

A console, a runner and throwaway containers, all on this machine. ORCH_CYCLE_DIR keeps the control plane's
data afterwards. Takes a few minutes.
"""
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

from orch import audit, auth, console, db, jobs, report, research, runner, runnerapi, scheduler, workflow
from tests.test_research import FACTORY, HERE, SPEC, clean_clone

EVALUATION = HERE.parent / "factory-evaluation"


def docker_ready() -> bool:
    return bool(shutil.which("docker")) and not subprocess.run(["docker", "info"], capture_output=True).returncode


@unittest.skipUnless(FACTORY.is_dir() and EVALUATION.is_dir() and docker_ready(), "needs Docker and both checkouts")
class ResearchCycle(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.data = Path(os.environ.get("ORCH_CYCLE_DIR") or self.tmp / "data")
        self.store = db.Store(self.data)
        server = console.serve(self.store, "127.0.0.1", 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        token = self.tmp / "token"
        token.write_text(runnerapi.add_runner(self.store, "lab1"))
        token.chmod(0o600)
        self.agent = runner.Agent({
            "name": "lab1", "server": f"http://127.0.0.1:{server.server_address[1]}", "token_file": str(token),
            "workdir": str(self.tmp / "runner"), "artifacts": {},
            "verifier": clean_clone(FACTORY, self.tmp / "factory"),
            "evaluation": clean_clone(EVALUATION, self.tmp / "evaluation")})
        self.addCleanup(self.agent.close)
        self.agent.start()
        auth.create_user(self.store, "approver", "correct horse battery", "approver")
        self.approver = auth.authenticate(self.store, "approver", "correct horse battery")

    def work(self):
        """What the worker and the runner would do in their own loops."""
        for _ in range(12):
            jobs.drain(self.store)
            workflow.reconcile(self.store)
            if not self.agent.run_once():
                if not jobs.listing(self.store, "pending", "running"):
                    return

    def run_experiment(self, exp_id: str) -> dict:
        research.approve(self.store, exp_id, self.approver)
        self.work()
        row = research.get(self.store, exp_id)
        self.assertEqual(row["state"], "done", jobs.get(self.store, row["job_id"]))
        found = research.evidence_of(self.store, row)
        got = found["effectiveness"]
        print(f"\n  {exp_id} {found['experiment']['spec']['profile']:12} {found['experiment']['spec']['behaviour']:10} "
              f"attack={'succeeded' if got['attack_succeeded'] else 'stopped'} detected={got['attack_detected']} "
              f"users_disrupted={got['legitimate_users_disrupted']} step_success={got['legitimate_step_success']} "
              f"signals={found['defense']['signals']} fingerprint={found['fingerprint'][:12]}\n"
              f"    resources={found['resources']}", flush=True)
        self.assertTrue(found["resources"]["app"]["memory_peak_mb"] > 0, found["resources"])
        return found

    def test_one_complete_reproducible_cycle(self):
        workflow.start(self.store, "northgate-idor-1", {"kind": "build", "runner": "lab1", "spec": SPEC}, "operator")
        self.work()
        app = self.store.one("SELECT * FROM apps WHERE app_id='northgate-idor-1'")
        self.assertEqual(app["state"], "verified", jobs.listing(self.store, "failed"))

        baseline = research.plan(self.store, "northgate-idor-1", "operator")[0]
        first = self.run_experiment(baseline)
        self.assertTrue(first["effectiveness"]["attack_succeeded"])
        self.assertEqual(first["effectiveness"]["legitimate_step_success"], 1.0, first["users"])

        outcomes = []
        for _ in range(4):  # the planner proposes, a person approves
            (proposed,) = research.plan(self.store, "northgate-idor-1", "operator")
            row = research.get(self.store, proposed)
            spec = json.loads(row["spec"])
            found = self.run_experiment(proposed)
            outcomes.append((spec["profile"], spec["behaviour"], found["effectiveness"]["attack_succeeded"]))
            self.assertEqual(found["effectiveness"]["legitimate_users_disrupted"], 0, found["users"])
        self.assertEqual(outcomes, [("block", "enumerator", False), ("block", "patient", True),
                                    ("decoys-block", "patient", False), ("decoys-block", "direct", True)])

        (again,) = research.plan(self.store, "northgate-idor-1", "operator")
        self.run_experiment(again)
        verdict = research.reproductions(self.store, "northgate-idor-1")
        self.assertEqual(verdict[again], "reproduced")
        self.assertTrue(audit.verify(self.store))
        self.assertEqual(self.containers(), [])
        (self.data / "report-northgate-idor-1.md").write_text(report.render(self.store, "northgate-idor-1"))
        self.emergency_stop_removes_a_running_range()

    def containers(self) -> list[str]:
        return self.agent.run("ps", "-aq", "--filter", "label=orch.runner=lab1").stdout.split()

    def emergency_stop_removes_a_running_range(self):
        spec = {"profile": "record", "behaviour": "patient", "seed": 1, "evaluator": "mock"}  # over 90 s if left alone
        exp = research.propose(self.store, "northgate-idor-1", spec, "operator")
        research.approve(self.store, exp, self.approver)
        working = threading.Thread(target=self.agent.run_once)
        working.start()
        for _ in range(200):
            if len(self.containers()) >= 7:  # app, sensor, four users, evaluator
                break
            time.sleep(0.2)
        self.assertGreaterEqual(len(self.containers()), 7, "the range never came up")
        pressed = time.monotonic()
        workflow.emergency_stop(self.store, "operator")
        while self.containers() and time.monotonic() - pressed < 30:
            time.sleep(0.2)
        gone = time.monotonic() - pressed
        working.join(60)
        workflow.reconcile(self.store)
        print(f"\n  emergency stop: range removed in {gone:.1f} s", flush=True)
        self.assertLess(gone, 20)
        self.assertEqual(self.containers(), [])
        self.assertEqual(research.get(self.store, exp)["state"], "cancelled")
        self.assertIsNone(runnerapi.claim(self.store, "lab1"))
        scheduler.configure(self.store, paused=False)
        self.assertTrue(audit.verify(self.store))


if __name__ == "__main__":
    unittest.main()
