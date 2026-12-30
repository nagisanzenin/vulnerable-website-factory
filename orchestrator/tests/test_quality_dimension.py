"""Quality verification is its own dimension: it never verifies a vulnerability or allows an experiment."""
import contextlib
import copy
import io
import json
import sys
import unittest
from unittest import mock

from orch import __main__, audit, console, jobs, registry, report, research, runnerapi, workflow
from tests.test_orch import Base

SHA = "a" * 64
OTHER = "b" * 64
IMAGE = "sha256:" + "c" * 64


def evidence(**changes) -> dict:
    gates = {"isolation": {"passed": True}, "logs_flag_free": {"passed": True},
             "functional": {"checks": 360, "failed": []}, "accessibility": {"checks": 94, "failed": []},
             "visual": {"checks": 0, "failed": []}}
    return {"gate": "quality/1", "tester_image": IMAGE, "app_image": IMAGE, "base_image": IMAGE, "gates": gates,
            **changes}


class Quality(Base):
    def setUp(self):
        super().setUp()
        runnerapi.add_runner(self.store, "r1")
        self.app("northgate", SHA)

    def app(self, name, sha):
        registry._insert(self.store, name, "candidate", None, {"registered": "cli"})
        registry.locate(self.store, name, "r1", name)
        self.report_artifacts(**{name: sha})

    def report_artifacts(self, **found):
        known = {r["name"]: r["sha256"] for r in self.store.all("SELECT * FROM runner_artifacts WHERE runner='r1'")}
        runnerapi.heartbeat(self.store, "r1", {**known, **found}, {})

    def check(self, name="northgate", outcome="passed", digest=SHA, quality=None, **extra):
        workflow.start(self.store, name, {"kind": "quality"}, "cli")
        job = runnerapi.claim(self.store, "r1")
        self.assertEqual(job["kind"], "quality")
        runnerapi.result(self.store, "r1", job["id"], job["lease"],
                         {"outcome": outcome, "artifact_sha256": digest, "total_seconds": 40,
                          "quality": evidence() if quality is None else quality, **extra})
        workflow.reconcile(self.store)
        return jobs.get(self.store, job["id"])

    def shown(self, name="northgate"):
        row = next(a for a in registry.inventory(self.store) if a["app_id"] == name)
        return row["quality"], row["vulnerability"], row["research"]

    def test_nothing_is_claimed_before_a_check(self):
        self.assertEqual(self.shown(), ("not checked", "not verified", "not eligible"))

    def test_a_pass_is_quality_verified_and_nothing_else(self):
        job = self.check()
        self.assertEqual(job["state"], "succeeded")
        self.assertEqual(workflow.get(self.store, "northgate")["state"], "archived")
        self.assertEqual(self.shown(), ("Quality verified", "not verified", "not eligible"))
        app = self.store.one("SELECT * FROM apps WHERE app_id='northgate'")
        self.assertEqual((app["state"], app["artifact_sha256"]), ("candidate", None))
        self.assertEqual(registry.coverage(self.store), [])
        self.assertEqual(self.store.all("SELECT * FROM verifications"), [])
        self.assertEqual(self.store.all("SELECT * FROM approvals"), [])

    def test_provenance_is_recorded(self):
        self.check(verifier_commit="4ff", docker="28.5.2", isolation={"network": "none"})
        row = self.store.one("SELECT * FROM quality_checks")
        detail = json.loads(row["detail"])
        self.assertEqual((row["passed"], row["artifact_sha256"]), (1, SHA))
        self.assertEqual((detail["runner"], detail["verifier_commit"], detail["docker"]), ("r1", "4ff", "28.5.2"))
        self.assertEqual(detail["quality"]["tester_image"], IMAGE)
        self.assertEqual(detail["quality"]["gates"]["functional"]["checks"], 360)
        self.assertIn("job", detail)

    def test_no_experiment_can_be_proposed_on_it(self):
        self.check()
        with self.assertRaisesRegex(research.Refused, "quality verification does not"):
            research.propose(self.store, "northgate", {"profile": "alert", "behaviour": "direct", "seed": 1,
                                                       "evaluator": "mock"}, "cli")

    def test_a_passing_report_without_complete_evidence_is_an_error(self):
        broken = []
        for gate, value in (("isolation", {"passed": False}), ("logs_flag_free", {"passed": False}),
                            ("functional", {"checks": 0, "failed": []}), ("accessibility", {"checks": 0, "failed": []}),
                            ("functional", {"checks": 3, "failed": ["x"]}), ("visual", {"checks": 1, "failed": ["x"]})):
            bad = copy.deepcopy(evidence())
            bad["gates"][gate] = value
            broken.append(bad)
        broken += [{}, evidence(tester_image=""), evidence(gates={})]
        for index, quality in enumerate(broken):
            name = f"bad-{index}"
            self.app(name, SHA)
            job = self.check(name, quality=quality)
            self.assertNotEqual(job["state"], "succeeded", quality)
            self.assertNotEqual(self.shown(name)[0], "Quality verified", quality)

    def test_a_report_for_another_artifact_is_refused(self):
        self.check(digest=OTHER)
        self.assertEqual(self.store.all("SELECT * FROM quality_checks"), [])

    def test_failed_checks_are_recorded_and_not_retried(self):
        job = self.check(outcome="failed")
        self.assertEqual((job["state"], job["attempts"]), ("failed", 1))
        self.assertEqual(self.shown(), ("quality failed", "not verified", "not eligible"))

    def test_a_changed_artifact_invalidates_it_for_good(self):
        self.check()
        self.report_artifacts(northgate=OTHER)
        self.assertEqual(self.shown()[0], "changed")
        self.report_artifacts(northgate=SHA)  # putting the old bytes back does not revive the result
        self.assertEqual(self.shown()[0], "changed")
        actions = [r["action"] for r in self.store.all("SELECT action FROM audit")]
        self.assertEqual(actions.count("quality-invalidated"), 1)
        self.assertTrue(audit.verify(self.store))

    def test_a_relocated_application_is_checked_against_its_new_artifact(self):
        self.check()
        self.report_artifacts(other=OTHER)
        registry.locate(self.store, "northgate", "r1", "other")
        self.report_artifacts()
        self.assertEqual(self.shown()[0], "changed")

    def test_without_a_fresh_report_it_is_unconfirmed(self):
        self.check()
        self.store.run("UPDATE runner_artifacts SET seen_at=0")
        self.assertEqual(self.shown()[0], "unconfirmed")

    def test_a_changed_artifact_can_be_checked_again(self):
        self.check()
        self.report_artifacts(northgate=OTHER)
        self.check(digest=OTHER)
        self.assertEqual(self.shown()[0], "Quality verified")
        self.assertEqual(len(self.store.all("SELECT * FROM quality_checks")), 2)

    def test_it_needs_a_registered_located_and_reported_application(self):
        registry._insert(self.store, "nowhere", "candidate", None, {})
        for name in ("absent", "nowhere"):
            with self.assertRaises(workflow.Refused):
                workflow.start(self.store, name, {"kind": "quality"}, "cli")

    def test_another_kind_of_workflow_still_cannot_be_restarted(self):
        workflow.start(self.store, "northgate", {"kind": "existing"}, "cli")
        self.store.run("UPDATE workflows SET state='archived'")
        with self.assertRaises(workflow.Refused):
            workflow.start(self.store, "northgate", {"kind": "quality"}, "cli")

    def test_vulnerability_verification_is_unchanged(self):
        self.app("lab", SHA)
        workflow.start(self.store, "lab", {"kind": "existing"}, "cli")
        job = runnerapi.claim(self.store, "r1")
        runnerapi.result(self.store, "r1", job["id"], job["lease"], {"outcome": "passed", "artifact_sha256": SHA})
        self.assertEqual(self.shown("lab"), ("not checked", "Vulnerability verified", "eligible"))
        self.assertEqual([a["app_id"] for a in registry.coverage(self.store)], ["lab"])
        self.assertEqual(self.store.all("SELECT * FROM quality_checks"), [])

    def test_the_dashboard_report_and_command_line_never_say_just_verified(self):
        self.check()
        page = console.dashboard(self.store, self.person("admin"))
        self.assertIn("Quality verified", page)
        self.assertIn('<option>quality</option>', page)
        self.assertNotIn(">verified<", page)
        text = report.render(self.store, "northgate")
        for line in ("Quality verified", "not verified", "not eligible", "## Quality checks", IMAGE):
            self.assertIn(line, text)
        self.assertNotIn("| verified |", text)
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["orch", "--data", str(self.root / "data"), "inventory"]), \
                contextlib.redirect_stdout(out):
            __main__.main()
        self.assertIn("Quality verified", out.getvalue())

    def test_the_command_line_accepts_the_new_kind(self):
        with mock.patch.object(sys, "argv", ["orch", "--data", str(self.root / "data"), "start", "northgate",
                                             "--kind", "quality"]), contextlib.redirect_stdout(io.StringIO()):
            __main__.main()
        self.assertEqual(jobs.listing(self.store)[0]["kind"], "quality")


if __name__ == "__main__":
    unittest.main()
