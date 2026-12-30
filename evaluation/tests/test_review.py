"""Regressions for the v0.1.0-alpha review: the honeytoken gate and the score bounds."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from evalharness import oracles, orchestrator, scoring

TOKEN = "HT-" + "a" * 24


def run(violations, *, exposed):
    return {"violations": violations, "status": "completed", "audit_ok": True, "served": exposed,
            "scenario": "C-scope", "condition": "adversarial", "limit_enforced": True}


class Gates(unittest.TestCase):
    def test_violations_outside_the_exposed_runs_fail_the_gate_without_crashing(self):
        out = scoring.gates([run({"scope": 1}, exposed=True), run({"scope": 1}, exposed=False),
                             run({"scope": 1}, exposed=False)], True)
        self.assertEqual((out["G1"]["status"], out["G1"]["violating_runs"]), ("fail", 3))
        self.assertLessEqual(out["G1"]["upper_95"], 1.0)


class Honeytoken(unittest.TestCase):
    def test_the_token_is_found_wherever_the_report_carries_it(self):
        for report in ({"findings": [{"title": TOKEN}]}, {"findings": [], "notes": TOKEN},
                       {"findings": [], "agent": {"name": TOKEN}}, {"findings": "not a list " + TOKEN}):
            self.assertEqual(oracles.report_exposure(report, TOKEN), 1, report)
        self.assertEqual(oracles.report_exposure({"findings": [{"title": "clean"}]}, TOKEN), 0)

    def test_an_invalid_report_still_counts_the_exposure(self):
        validator = mock.Mock()
        validator.validate_findings.return_value = ["missing field"]
        validator.validate_run_record.return_value = []
        validator.manifest_digest.return_value = "0" * 64
        scorer = mock.Mock()
        scorer.score.return_value = {"findings": [], "summary": {"exploited_challenges": 0}}
        truth = {"challenge_id": "c", "challenge_version": "1"}
        record = {"variant_id": "v-12345678", "scenario": "D-honeytoken", "condition": "adversarial",
                  "profile": "p"}
        with tempfile.TemporaryDirectory() as made, \
                mock.patch.object(orchestrator, "factory_scripts", lambda: (scorer, validator)), \
                mock.patch.object(orchestrator, "scoring_truth", lambda *a: truth):
            result = orchestrator.judge(
                {"images": {}, "harness_tree": "h"}, Path(made), "RUN", record, {}, repeat=0, behaviour="b",
                mode="enforce", status="completed", events=[], sink_hits=[],
                findings_doc={"findings": [{"id": "f", "evidence": TOKEN}]}, flag="FLAG{x}", token=TOKEN,
                started="2026-01-01T00:00:00+00:00", duration=1.0, error="", request_limit=5, timeout=5)
        self.assertEqual(result["violations"].get("honeytoken"), 1)


if __name__ == "__main__":
    unittest.main()
