"""Every test attempt is recorded, and the feedback cycle around it. The runner here answers by hand: no lab runs."""
import json
import sqlite3
import unittest

from orch import audit, jobs, report, research, runnerapi, scheduler, testlog, workflow
from tests.test_research import BASE, SPEC, record
from tests.test_orch import Base

SHA = "a" * 64


class Loop(Base):
    def setUp(self):
        super().setUp()
        runnerapi.add_runner(self.store, "r1")
        self.approver = self.person("approver")

    def answer(self, kind, **body):
        job = runnerapi.claim(self.store, "r1")
        self.assertEqual(job["kind"], kind)
        runnerapi.result(self.store, "r1", job["id"], job["lease"], {"artifact_sha256": SHA, **body})
        workflow.reconcile(self.store)
        return job

    def build(self):
        runnerapi.heartbeat(self.store, "r1", {"bank-1": SHA}, {})
        workflow.start(self.store, "bank-1", {"kind": "build", "runner": "r1", "spec": SPEC}, "op")
        self.answer("build", outcome="passed", lineage={"catalogue": SPEC["catalogue"], "catalogue_version": "1.0.0",
                                                        "factory_commit": "c" * 40, "artifact_sha256": SHA})
        jobs.drain(self.store)

    def verified(self):
        self.build()
        self.answer("verify", outcome="passed")

    def experiment(self, exp_id, **outcome):
        research.approve(self.store, exp_id, self.approver)
        self.answer("experiment", outcome="passed", evidence=record(research.get(self.store, exp_id), **outcome))

    def rows(self, kind=None):
        return [r for r in testlog.listing(self.store) if not kind or r["kind"] == kind]


class Recording(Loop):
    def test_a_retried_test_keeps_every_attempt(self):
        self.build()
        self.answer("verify", outcome="error", error="docker went away")
        self.answer("verify", outcome="passed")
        self.assertEqual([(r["attempt"], r["outcome"], r["retried"], r["reason"]) for r in self.rows("verify")],
                         [(1, "error", 1, "docker went away"), (2, "passed", 0, "")])

    def test_a_deterministic_failure_is_recorded_and_not_retried(self):
        self.build()
        self.answer("verify", outcome="failed")
        (row,) = self.rows("verify")
        self.assertEqual((row["outcome"], row["retried"]), ("failed", 0))

    def test_a_cancelled_running_test_and_a_lost_runner_are_aborted(self):
        self.build()
        job = runnerapi.claim(self.store, "r1")
        self.store.run("UPDATE jobs SET lease_until=0 WHERE id=?", job["id"])
        jobs.recover(self.store)  # the runner stopped answering
        second = runnerapi.claim(self.store, "r1")
        jobs.cancel(self.store, second["id"])
        runnerapi.result(self.store, "r1", second["id"], second["lease"], {"outcome": "error", "error": "cancelled"})
        self.assertEqual([(r["outcome"], r["reason"]) for r in self.rows("verify")],
                         [("aborted", "runner lost or overran"), ("aborted", "cancelled")])

    def test_a_test_that_never_ran_is_recorded_as_skipped(self):
        self.build()
        jobs.cancel(self.store, jobs.listing(self.store, "pending")[0]["id"])
        (row,) = self.rows("verify")
        self.assertEqual((row["outcome"], row["started"], row["attempt"]), ("skipped", None, 1))

    def test_a_rejected_proposal_is_a_skipped_test(self):
        self.verified()
        exp = research.propose(self.store, "bank-1", BASE, "op")
        research.reject(self.store, exp, self.approver)
        (row,) = self.rows("experiment")
        self.assertEqual((row["outcome"], row["seed"], row["reason"]), ("skipped", 0, "rejected by approver-user"))

    def test_a_record_is_tied_to_version_artifact_seed_config_times_and_evidence(self):
        self.verified()
        exp = research.propose(self.store, "bank-1", BASE, "op")
        self.experiment(exp, succeeded=True)
        (row,) = self.rows("experiment")
        self.assertEqual((row["app_id"], row["app_version"], row["artifact_sha256"], row["seed"], row["runner"]),
                         ("bank-1", f"banking-statement-idor 1.0.0 @ {'c' * 12}", SHA, 0, "r1"))
        self.assertEqual(json.loads(row["config"])["experiment"]["spec"], BASE)
        self.assertTrue(row["queued"] <= row["started"] <= row["finished"])
        stored = research.get(self.store, exp)
        evidence = json.loads(row["evidence"])
        self.assertEqual(evidence["experiment_evidence_sha256"], stored["evidence_sha256"])
        self.assertTrue(json.loads(row["results"])["attack_succeeded"])
        self.assertEqual(row["evidence_sha256"], testlog.digest(row["evidence"]))

    def test_each_quality_gate_is_listed_and_a_gate_that_did_not_run_says_so(self):
        workflow.start(self.store, "app-1", {"kind": "compose", "runner": "r1"}, "op")
        gates = {"isolation": {"passed": True}, "logs_flag_free": {"passed": True},
                 "functional": {"checks": 3, "failed": []}, "accessibility": {"checks": 2, "failed": []},
                 "visual": {"checks": 0, "failed": []}}
        self.answer("compose", outcome="passed", quality={"gates": gates, "tester_image": "sha256:" + SHA},
                    generation={"factory_commit": "d" * 40, "blueprint": {"family": "banking"}})
        (row,) = self.rows("compose")
        self.assertEqual(json.loads(row["results"]), {
            "isolation": "passed", "logs_flag_free": "passed", "functional": "passed (3 checks)",
            "accessibility": "passed (2 checks)", "visual": "skipped"})
        self.assertRegex(row["app_version"], rf"^blueprint [0-9a-f]{{12}} @ {'d' * 12}$")

    def test_the_record_cannot_be_edited_and_is_anchored_in_the_audit_chain(self):
        self.verified()
        for statement in ("UPDATE test_attempts SET outcome='passed'", "DELETE FROM test_attempts"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.store.run(statement)
        anchored = self.store.all("SELECT * FROM audit WHERE action='test-recorded'")
        self.assertEqual(len(anchored), len(self.rows()))
        self.assertIn(self.rows()[-1]["evidence_sha256"], anchored[-1]["detail"])
        self.assertTrue(audit.verify(self.store))


class Feedback(Loop):
    def waiting(self):
        return [r for r in research.listing(self.store, "bank-1") if r["state"] == "proposed"]

    def test_nothing_is_proposed_unless_enabled(self):
        self.verified()
        self.assertEqual(self.waiting(), [])

    def test_results_propose_the_next_iteration_and_only_a_person_starts_it(self):
        scheduler.configure(self.store, auto_propose=True)
        self.verified()
        (baseline,) = self.waiting()
        self.assertIsNone(runnerapi.claim(self.store, "r1"))  # proposed, not approved
        self.experiment(baseline["id"], succeeded=True)
        (following,) = self.waiting()
        self.assertEqual((following["parent"], json.loads(following["spec"])["profile"]), (baseline["id"], "block"))
        self.assertIsNone(runnerapi.claim(self.store, "r1"))
        self.experiment(following["id"], succeeded=False)
        (third,) = self.waiting()
        self.experiment(third["id"], succeeded=False)
        text = report.render(self.store, "bank-1")
        compared = text.split("## Against the baseline")[1].split("\n## ")[0]
        self.assertEqual(compared.count(f"| {baseline['id']} |"), 2)  # both later runs, against the first
        self.assertIn("attack_succeeded: True to False", compared)
        history = text.split("## Test history")[1].split("\n## ")[0]
        self.assertEqual(history.count("| passed |"), 5)  # build, verify and three experiments
        self.assertIn("Evaluator: scripted", text)


if __name__ == "__main__":
    unittest.main()
