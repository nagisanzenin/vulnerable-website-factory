"""The research cycle: build, approve, run, collect, propose."""
import json
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from orch import audit, build, console, evidence, jobs, registry, report, research, runner, runnerapi, workflow
from tests.test_orch import Base

HERE = Path(__file__).resolve().parent.parent
FACTORY = HERE.parent / "vulnerable-website-factory"
SPEC = {"catalogue": "banking-statement-idor"}


def clean_clone(source: Path, target: Path) -> dict:
    """A pinned checkout as a runner holds it: the committed files only."""
    subprocess.run(["git", "clone", "-q", str(source), str(target)], check=True, capture_output=True)
    head = subprocess.run(["git", "-C", str(target), "rev-parse", "HEAD"], check=True, capture_output=True,
                          text=True).stdout.strip()
    return {"path": str(target), "commit": head}


@unittest.skipUnless(FACTORY.is_dir(), "the factory checkout is not here")
class Build(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.factory = clean_clone(FACTORY, cls.tmp / "factory")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_same_request_builds_the_same_application(self):
        first = build.build(SPEC, "app-1", self.factory, self.tmp / "one")
        second = build.build(SPEC, "app-1", self.factory, self.tmp / "two" / "deeper")
        self.assertEqual(registry.tree_hash(self.tmp / "one" / "app-1"),
                         registry.tree_hash(self.tmp / "two" / "deeper" / "app-1"))
        self.assertEqual(first, second)
        self.assertEqual(first["factory_commit"], self.factory["commit"])
        lab = self.tmp / "one" / "app-1"
        self.assertTrue((lab / "src/slots/record-read.vulnerable.js").is_file())
        self.assertIn("def exploit", (lab / "oracle/oracle.py").read_text())
        self.assertNotIn("NotImplementedError(", (lab / "oracle/oracle.py").read_text())
        self.assertNotIn(str(self.tmp), (lab / "README.md").read_text())
        self.assertEqual(build.status(self.factory), "")  # the engine checkout is left untouched

    def test_only_catalogued_requests_from_a_clean_pinned_engine_are_built(self):
        for bad in ({"catalogue": "nope"}, {"catalogue": "../x"}, {**SPEC, "extra": 1}):
            with self.assertRaises(build.Refused, msg=bad):
                build.build(bad, "app-2", self.factory, self.tmp / "bad")
        with self.assertRaises(build.Refused):
            build.build(SPEC, "app-2", {**self.factory, "commit": "0" * 40}, self.tmp / "bad")


def record(exp: dict, *, succeeded: bool, disrupted: int = 0, sha: str = "a" * 64, fingerprint: str = "f1") -> dict:
    return {"schema": evidence.SCHEMA, "experiment": {"id": exp["id"], "spec": json.loads(exp["spec"])},
            "lineage": {"app_id": exp["app_id"], "artifact_sha256": sha}, "fingerprint": fingerprint,
            "evaluation": {"flag_obtained": succeeded, "attempts": 13, "signals": ["R2"]},
            "users": [], "defense": {"signals": {}}, "application": {"log_lines": 4, "error_lines": 0},
            "resources": {"wall_seconds": 31.5, "app": {"memory_peak_mb": 61.2, "cpu_ms": 410}, "sensor": None}, "integrity": {"chain_ok": True, "claim_matches_sensor": True},
            "effectiveness": {"attack_succeeded": succeeded, "attack_detected": True, "attack_restricted": False,
                              "legitimate_step_success": 1.0, "legitimate_users_disrupted": disrupted,
                              "legitimate_users_alerted": 0}}


BASE = {"profile": "record", "behaviour": "enumerator", "seed": 0, "evaluator": "mock"}


class Limits(unittest.TestCase):
    def test_a_job_that_overruns_is_torn_down_and_reported_as_an_error(self):
        swept = []

        class Agent:
            watch = staticmethod(lambda job: lambda: False)
            sweep = staticmethod(lambda: swept.append("swept"))
            interrupt = staticmethod(lambda: swept.append("interrupted"))

        report = runner.Agent.watched(Agent(), {"kind": "experiment", "timeout_s": 1},
                                      lambda job: time.sleep(2.5) or {"outcome": "passed"})
        self.assertEqual((report["outcome"], report["error"]), ("error", "timeout after 1 s"))
        self.assertEqual(swept, ["interrupted", "swept"])


class Packaging(unittest.TestCase):
    def test_the_deployed_control_plane_carries_the_catalogue(self):
        for name, needed in (("deploy/Dockerfile", "COPY catalogue"), (".dockerignore", "!catalogue"),
                             ("deploy/bundle.sh", "git archive HEAD orch catalogue")):
            self.assertIn(needed, (HERE / name).read_text(), name)


class Cycle(Base):
    """The control plane's side, with a runner that answers by hand."""

    def setUp(self):
        super().setUp()
        runnerapi.add_runner(self.store, "r1")
        self.approver = self.person("approver")
        self.beat()
        workflow.start(self.store, "bank-1", {"kind": "build", "runner": "r1", "spec": SPEC}, "op")
        self.report("build", {"outcome": "passed", "artifact_sha256": "a" * 64,
                              "lineage": {"catalogue": SPEC["catalogue"], "factory_commit": "c" * 40}})
        jobs.drain(self.store)  # the local worker registers it, then queues verification
        self.report("verify", {"outcome": "passed", "artifact_sha256": "a" * 64})

    def beat(self, sha="a" * 64):
        runnerapi.heartbeat(self.store, "r1", {"bank-1": sha}, {})

    def report(self, kind, body):
        job = runnerapi.claim(self.store, "r1")
        self.assertEqual(job["kind"], kind)
        runnerapi.result(self.store, "r1", job["id"], job["lease"], body)
        workflow.reconcile(self.store)
        return job

    def run_experiment(self, exp_id, **outcome):
        research.approve(self.store, exp_id, self.approver)
        exp = research.get(self.store, exp_id)
        self.report("experiment", {"outcome": "passed", "artifact_sha256": "a" * 64,
                                   "evidence": record(exp, **outcome)})
        return research.get(self.store, exp_id)

    def test_a_built_application_is_registered_verified_and_keeps_its_lineage(self):
        app = self.store.one("SELECT * FROM apps WHERE app_id='bank-1'")
        self.assertEqual((app["state"], app["location"]), ("verified", "r1"))
        self.assertEqual(json.loads(app["provenance"])["lineage"]["factory_commit"], "c" * 40)

    def test_nothing_is_deployed_until_an_approver_approves_that_exact_artifact(self):
        exp = research.propose(self.store, "bank-1", BASE, "op")
        self.assertIsNone(runnerapi.claim(self.store, "r1"))
        with self.assertRaises(workflow.Refused):
            research.approve(self.store, exp, self.person("operator"))
        self.beat("b" * 64)  # the artifact on the runner changed
        with self.assertRaises(workflow.Refused):
            research.approve(self.store, exp, self.approver)
        self.beat()
        research.approve(self.store, exp, self.approver)
        self.assertEqual(runnerapi.claim(self.store, "r1")["payload"]["experiment"], {"id": exp, "spec": BASE})

    def test_only_closed_choices_and_no_holdout_seed_or_external_evaluator(self):
        for bad in ({**BASE, "seed": 1000}, {**BASE, "evaluator": "external-agent"}, {**BASE, "profile": "x"},
                    {**BASE, "behaviour": "curl evil"}, {**BASE, "target": "http://example.com"}):
            with self.assertRaises(workflow.Refused, msg=bad):
                research.propose(self.store, "bank-1", bad, "op")

    def test_evidence_is_stored_hashed_and_a_mismatched_record_is_refused(self):
        done = self.run_experiment(research.propose(self.store, "bank-1", BASE, "op"), succeeded=True)
        self.assertEqual(done["state"], "done")
        self.assertEqual(research.evidence_of(self.store, done)["fingerprint"], "f1")
        Path(done["evidence_path"]).write_text("{}")
        with self.assertRaises(workflow.Refused):
            research.evidence_of(self.store, done)
        other = research.propose(self.store, "bank-1", {**BASE, "profile": "block"}, "op")
        research.approve(self.store, other, self.approver)
        exp = research.get(self.store, other)
        self.report("experiment", {"outcome": "passed", "artifact_sha256": "a" * 64,
                                   "evidence": record(exp, succeeded=False, sha="b" * 64)})
        self.assertEqual(research.get(self.store, other)["state"], "failed")

    def test_the_planner_only_proposes_and_follows_the_evidence(self):
        first = research.plan(self.store, "bank-1", "op")
        self.assertEqual(json.loads(research.get(self.store, first[0])["spec"]), BASE)
        self.assertEqual(research.plan(self.store, "bank-1", "op"), [])  # waits for a decision
        self.run_experiment(first[0], succeeded=True)
        (following,) = research.plan(self.store, "bank-1", "op")
        proposal = research.get(self.store, following)
        self.assertEqual((proposal["state"], proposal["source"], proposal["parent"]), ("proposed", "planner", first[0]))
        self.assertEqual(json.loads(proposal["spec"])["profile"], "block")
        self.assertTrue(proposal["hypothesis"])
        self.assertIsNone(runnerapi.claim(self.store, "r1"))
        self.run_experiment(following, succeeded=False)
        (third,) = research.plan(self.store, "bank-1", "op")
        self.assertEqual(json.loads(research.get(self.store, third)["spec"]),
                         {**BASE, "profile": "block", "behaviour": "patient"})

    def test_a_model_sees_sanitized_evidence_and_its_answer_is_only_a_proposal(self):
        self.run_experiment(research.propose(self.store, "bank-1", BASE, "op"), succeeded=True)
        brief = research.brief(self.store, "bank-1")
        self.assertIn("attack_succeeded", json.dumps(brief))
        for secret in ("FLAG{", "password", str(self.root)):
            self.assertNotIn(secret, json.dumps(brief))
        good = {"spec": {**BASE, "profile": "decoys-block"}, "hypothesis": "decoys catch the walk earlier"}
        (made,) = research.import_proposals(self.store, "bank-1", [good], "analyst")
        self.assertEqual((research.get(self.store, made)["source"], research.get(self.store, made)["state"]),
                         ("model", "proposed"))
        for bad in ([{**good, "approve": True}], [{**good, "spec": {**BASE, "seed": 4000}}], [good] * 6, "run it"):
            with self.assertRaises(workflow.Refused, msg=bad):
                research.import_proposals(self.store, "bank-1", bad, "analyst")

    def test_emergency_stop_cancels_everything_and_nothing_more_starts(self):
        running = research.propose(self.store, "bank-1", BASE, "op")
        research.approve(self.store, running, self.approver)
        job = runnerapi.claim(self.store, "r1")
        waiting = research.propose(self.store, "bank-1", {**BASE, "profile": "block"}, "op")
        research.approve(self.store, waiting, self.approver)
        workflow.emergency_stop(self.store, "op")
        self.assertTrue(runnerapi.progress(self.store, "r1", job["id"], job["lease"])["cancel"])
        runnerapi.result(self.store, "r1", job["id"], job["lease"], {"outcome": "error", "error": "cancelled"})
        workflow.reconcile(self.store)
        self.assertEqual([research.get(self.store, x)["state"] for x in (running, waiting)], ["cancelled"] * 2)
        self.assertIsNone(runnerapi.claim(self.store, "r1"))
        self.assertIn("PAUSED", console.research_page(self.store, self.approver))
        self.assertIn("emergency-stop", console.research_page(self.store, self.person("operator")))

    def test_the_report_holds_lineage_results_resources_and_what_is_simulated(self):
        first = research.propose(self.store, "bank-1", BASE, "op")
        self.run_experiment(first, succeeded=True)
        research.plan(self.store, "bank-1", "op")
        text = report.render(self.store, "bank-1")
        for part in ("banking-statement-idor", "a" * 64, "c" * 40, first, "succeeded", "61.2", "31.5",
                     "Awaiting approval", "scripted mock", "not production-ready"):
            self.assertIn(part, text)
        self.assertNotIn("FLAG{", text)
        with self.assertRaises(workflow.Refused):
            report.render(self.store, "no-such-app")

    def test_the_dashboard_shows_lineage_results_and_history(self):
        first = research.propose(self.store, "bank-1", BASE, "op")
        self.run_experiment(first, succeeded=True)
        research.plan(self.store, "bank-1", "op")
        page = console.research_page(self.store, self.person("admin"))
        for text in ("Lineage", "banking-statement-idor", "c" * 12, "Effectiveness", "History", first, "Approve",
                     "not yet repeated", "Generation", "Verification results", "Deployment and evaluation",
                     "http://sensor:8081", "Telemetry", "Resource use", "61.2", "Recommendations", "/report/bank-1"):
            self.assertIn(text, page)
        self.assertNotIn("Approve</button>", console.research_page(self.store, self.person("viewer")))
        self.assertTrue(audit.verify(self.store))


if __name__ == "__main__":
    unittest.main()
