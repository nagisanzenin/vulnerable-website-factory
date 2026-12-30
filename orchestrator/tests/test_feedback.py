"""The feedback loop: a measurable prediction, its verdict from evidence, and what the planner sees next."""
import hashlib
import json
import unittest

from orch import console, planner_model, research
from tests.test_orch import Base

BASE = {"profile": "record", "behaviour": "enumerator", "seed": 0, "evaluator": "mock"}
STOPPED = {"metric": "attack_succeeded", "op": "==", "value": False}


class Feedback(Base):
    def setUp(self):
        super().setUp()
        self.boss = self.person("admin", "boss")
        self.store.run("INSERT INTO apps(app_id,state,artifact_sha256,provenance,created,location,artifact_name) "
                       "VALUES('app-1','verified','aa','{}',0,'exec-1','app-1')")

    def finish(self, exp_id, *, succeeded):
        """Record evidence as a finished run would; nothing is executed."""
        spec = json.loads(research.get(self.store, exp_id)["spec"])
        found = {"fingerprint": f"{exp_id}-{succeeded}", "evaluation": {"attempts": 3}, "application":
                 {"log_lines": 1, "error_lines": 0}, "defense": {"signals": {}},
                 "effectiveness": {"attack_succeeded": succeeded, "attack_detected": True, "attack_restricted": False,
                                   "legitimate_step_success": 1.0, "legitimate_users_disrupted": 0,
                                   "legitimate_users_alerted": 0}, "experiment": {"id": exp_id, "spec": spec}}
        path = self.root / f"{exp_id}.json"
        path.write_text(json.dumps(found))
        self.store.run("UPDATE experiments SET state='done', evidence_path=?, evidence_sha256=? WHERE id=?",
                       str(path), hashlib.sha256(path.read_bytes()).hexdigest(), exp_id)

    def chain(self):
        first = research.propose(self.store, "app-1", BASE, "op")
        self.finish(first, succeeded=True)
        second = research.propose(self.store, "app-1", {**BASE, "profile": "block"}, "op", hypothesis="Block stops it.",
                                  parent=first, prediction=STOPPED)
        return first, second

    def test_a_prediction_is_judged_by_the_recorded_outcome(self):
        _, second = self.chain()
        self.finish(second, succeeded=False)
        self.assertEqual(research.verdict(self.store, research.get(self.store, second)), "supported")
        self.finish(second, succeeded=True)
        self.assertEqual(research.verdict(self.store, research.get(self.store, second)), "refuted")

    def test_predictions_that_cannot_be_measured_are_refused(self):
        for bad in ({"metric": "vibes", "op": "==", "value": 1}, {**STOPPED, "op": ">="}, {**STOPPED, "value": 0},
                    {"metric": "legitimate_users_disrupted", "op": "==", "value": True},
                    {"metric": "attack_succeeded"}, "no", {**STOPPED, "extra": 1}):
            with self.assertRaises(research.Refused, msg=bad):
                research.propose(self.store, "app-1", BASE, "op", prediction=bad)
        self.assertEqual(research.listing(self.store), [])

    def test_the_next_brief_carries_the_verdict_and_the_comparison_shows_what_changed(self):
        first, second = self.chain()
        self.finish(second, succeeded=False)
        told = research.brief(self.store, "app-1")["results"][-1]
        self.assertEqual((told["parent"], told["hypothesis"], told["verdict"]), (first, "Block stops it.", "supported"))
        self.assertEqual(told["prediction"], STOPPED)
        row, = research.compare(self.store, "app-1")
        self.assertEqual(row["changed"], "profile: record to block")
        self.assertEqual(row["outcome"], "attack_succeeded: True to False")
        self.assertEqual((row["id"], row["parent"], row["verdict"]), (second, first, "supported"))
        page = console.research_page(self.store, self.boss)
        for shown in ("Comparison with parent", "attack_succeeded == False", "supported", row["changed"]):
            self.assertIn(shown, page)

    def test_the_rules_planner_predicts_every_proposal(self):
        for _ in range(3):
            made, = research.plan(self.store, "app-1", "op")
            self.assertTrue(json.loads(research.get(self.store, made)["prediction"])["metric"])
            self.finish(made, succeeded=not research.listing(self.store)[1:])

    def test_a_recorded_answer_goes_through_the_gates_without_sending_anything(self):
        answer = {"proposals": [{"spec": {**BASE, "profile": "block"}, "hypothesis": "Block.", "parent": "",
                                 "prediction": STOPPED}]}
        made, = planner_model.propose(self.store, "app-1", self.boss, transport=self.fail, replay=json.dumps(answer))
        row = research.get(self.store, made)
        self.assertEqual((row["state"], row["source"]), ("proposed", "mock"))
        self.assertEqual(planner_model.status(self.store), {"policy": None, "limits": None, "spent_usd": 0, "calls": 1})
        with self.assertRaises(planner_model.Refused):
            planner_model.approve_policy(self.store, self.boss, "replay", "x")

    def test_a_model_answer_without_a_prediction_proposes_nothing(self):
        answer = {"proposals": [{"spec": BASE, "hypothesis": "Trust me.", "parent": ""}]}
        with self.assertRaisesRegex(planner_model.Refused, "prediction"):
            planner_model.propose(self.store, "app-1", self.boss, replay=json.dumps(answer))
        self.assertEqual(research.listing(self.store), [])


if __name__ == "__main__":
    unittest.main()
