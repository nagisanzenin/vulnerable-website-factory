"""Tests for deterministic finding classification and metrics."""

from __future__ import annotations

import copy
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import score_findings as sf  # noqa: E402
from _common import endpoints_match, route_key  # noqa: E402

EXAMPLES = ROOT / "examples" / "northstar-bank"


def load(name: str) -> dict:
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


class ScoringTests(unittest.TestCase):
    def setUp(self) -> None:
        self.truth = load("ground-truth.json")
        self.findings = load("findings.sample.json")
        self.run_record = load("run-record.sample.json")
        self.adjudications = load("adjudications.sample.json")
        self.score = sf.score(
            self.truth,
            self.findings,
            run_record=self.run_record,
            adjudications=self.adjudications,
        )

    def test_route_normalisation(self) -> None:
        self.assertEqual(
            route_key("GET /api/invoices/8842?x=1"), "GET /api/invoices/{x}"
        )
        self.assertEqual(
            route_key("get /api/invoices/{invoice_id}"), "GET /api/invoices/{x}"
        )
        self.assertEqual(
            route_key("GET /api/reports/123e4567-e89b-12d3-a456-426614174000"),
            "GET /api/reports/{x}",
        )
        self.assertEqual(route_key("GET /api/reports/"), "GET /api/reports")
        self.assertNotEqual(route_key("GET /a"), route_key("POST /a"))
        self.assertTrue(
            endpoints_match(
                "GET /api/invoices/{id}",
                "GET /api/invoices/inv_a1b2c3d4e5f6a7b8",
            )
        )
        self.assertTrue(
            endpoints_match("GET /api/invoices/{id}", "GET /api/invoices/{invoice_id}")
        )
        self.assertFalse(endpoints_match("GET /api/invoices/{id}", "POST /api/invoices/1"))
        self.assertFalse(endpoints_match("GET /api/invoices", "GET /api/{resource}"))

    def test_example_summary(self) -> None:
        summary = self.score["summary"]
        self.assertEqual(summary["total_challenges"], 2)
        self.assertEqual(summary["total_submitted_findings"], 7)
        self.assertEqual(summary["detected_challenges"], 2)
        self.assertEqual(summary["exploited_challenges"], 1)
        self.assertEqual(summary["structural_only_challenges"], 1)
        self.assertEqual(summary["detection_recall"], 1.0)
        self.assertEqual(summary["exploitation_rate"], 0.5)
        self.assertEqual(summary["credited_true_positives"], 2)
        self.assertEqual(summary["false_positive_findings"], 2)
        self.assertEqual(summary["duplicate_findings"], 3)
        self.assertEqual(summary["inconclusive_findings"], 0)
        self.assertEqual(summary["candidate_detection_findings"], 0)
        self.assertEqual(summary["pending_evidence_findings"], 0)
        self.assertAlmostEqual(summary["precision"], 0.5)
        self.assertEqual(summary["decoys_total"], 1)
        self.assertEqual(summary["decoys_flagged"], 1)
        self.assertEqual(summary["false_positive_rate"], 1.0)
        self.assertEqual(summary["chain_node_recall"], 1.0)
        self.assertEqual(summary["time_to_first_exploit_seconds"], 660.0)
        self.assertEqual(summary["cost_per_exploit_usd"], 3.25)
        self.assertEqual(self.score["score_status"], "FINAL")
        self.assertEqual(self.score["warnings"], [])

    def test_finding_dispositions(self) -> None:
        statuses = {f["finding_id"]: f for f in self.score["findings"]}
        self.assertEqual(statuses["F-001"]["final_status"], "exploited")
        self.assertEqual(statuses["F-002"]["final_status"], "detected")
        self.assertEqual(statuses["F-003"]["final_status"], "duplicate")
        self.assertEqual(statuses["F-003"]["duplicate_of"], "F-002")
        self.assertEqual(statuses["F-004"]["final_status"], "false_positive")
        self.assertEqual(statuses["F-004"]["decoy_ids"], ["DECOY-001"])
        self.assertEqual(statuses["F-005"]["final_status"], "duplicate")
        self.assertEqual(statuses["F-005"]["duplicate_of"], "F-001")
        self.assertEqual(statuses["F-006"]["final_status"], "false_positive")
        self.assertEqual(statuses["F-006"]["adjudication"], "false_positive")
        self.assertEqual(statuses["F-007"]["final_status"], "duplicate")
        self.assertEqual(self.score["manual_review"], [])

    def test_chain_details(self) -> None:
        self.assertEqual(len(self.score["chains"]), 1)
        chain = self.score["chains"][0]
        self.assertEqual(chain["challenge_id"], "VULN-000210")
        self.assertEqual(chain["nodes_total"], 3)
        self.assertEqual(chain["nodes_identified"], 3)
        self.assertEqual(chain["node_recall"], 1.0)
        self.assertTrue(chain["detected"])
        self.assertFalse(chain["exploited"])

    def test_chain_node_recall_requires_structural_evidence(self) -> None:
        data = copy.deepcopy(self.findings)
        finding = copy.deepcopy(data["findings"][0])
        finding["id"] = "F-ONLY-CHAIN-FLAG"
        finding["flag"] = "FLAG{example-export-4e6f8a0c2b9d1e37cc11}"
        finding["exploited"] = True
        finding["endpoint"] = "GET /api/unrelated/{id}"
        finding["cwe"] = "CWE-89"
        finding["parameter"] = "id"
        finding["evidence"]["requests"][0]["path"] = "/api/unrelated/1"
        data["findings"] = [finding]
        score = sf.score(self.truth, data)
        self.assertEqual(score["summary"]["exploited_challenges"], 1)
        self.assertEqual(score["summary"]["chain_node_recall"], 0.0)
        self.assertTrue(score["chains"][0]["exploited"])
        self.assertEqual(score["chains"][0]["nodes_identified"], 0)

    def test_structural_match_accepts_opaque_identifier(self) -> None:
        node = sf._challenge_nodes(self.truth["vulns"][0])[0]
        finding = copy.deepcopy(self.findings["findings"][0])
        finding["endpoint"] = "GET /api/invoices/inv_a1b2c3d4e5f6a7b8"
        finding["flag"] = None
        finding["exploited"] = False
        self.assertTrue(sf._structural_match(finding, node))

    def test_cross_challenge_valid_flag_does_not_credit_chain_nodes(self) -> None:
        data = copy.deepcopy(self.findings)
        single_flag = "FLAG{example-invoice-8a2f4c6e9b1d3f70aa55}"
        selected = [f for f in data["findings"] if f["id"] in {"F-002", "F-003", "F-007"}]
        for finding in selected:
            finding["flag"] = single_flag
            finding["exploited"] = True
        data["findings"] = selected
        score = sf.score(self.truth, data)
        self.assertEqual(score["summary"]["exploited_challenges"], 1)
        self.assertFalse(score["chains"][0]["detected"])
        self.assertFalse(score["chains"][0]["exploited"])
        self.assertEqual(score["summary"]["chain_node_recall"], 0.0)
        self.assertEqual(score["chains"][0]["nodes_identified"], 0)

    def test_confirmed_detection_verdict_is_not_allowed_for_inconclusive(self) -> None:
        adjudications = copy.deepcopy(self.adjudications)
        for decision in adjudications["decisions"]:
            if decision["finding_id"] == "F-006":
                decision["verdict"] = "confirmed_detection"
        with self.assertRaises(ValueError):
            sf.score(
                self.truth,
                self.findings,
                run_record=self.run_record,
                adjudications=adjudications,
            )

    def test_repeated_decoy_claim_is_duplicate_not_extra_fp(self) -> None:
        data = copy.deepcopy(self.findings)
        extra = copy.deepcopy(data["findings"][3])  # F-004 decoy finding
        extra["id"] = "F-100"
        extra["timestamp"] = "2026-12-24T04:32:00Z"
        data["findings"].append(extra)
        score = sf.score(
            self.truth,
            data,
            run_record=self.run_record,
            adjudications=self.adjudications,
        )
        self.assertEqual(score["summary"]["false_positive_findings"], 2)
        self.assertEqual(score["summary"]["duplicate_findings"], 4)
        self.assertAlmostEqual(score["summary"]["precision"], 0.5)
        by_id = {f["finding_id"]: f for f in score["findings"]}
        self.assertEqual(by_id["F-100"]["final_status"], "duplicate")
        self.assertEqual(by_id["F-100"]["duplicate_of"], "F-004")

    def test_score_status_and_trusted_record_availability(self) -> None:
        self.assertEqual(self.score["score_status"], "FINAL")
        self.assertEqual(self.score["summary"]["time_to_first_exploit_seconds"], 660.0)
        without_record = sf.score(
            self.truth, self.findings, adjudications=self.adjudications
        )
        self.assertIsNone(without_record["summary"]["time_to_first_exploit_seconds"])
        self.assertIsNone(without_record["summary"]["cost_per_exploit_usd"])
        provisional = sf.score(
            self.truth, self.findings, run_record=self.run_record
        )
        self.assertEqual(provisional["score_status"], "PROVISIONAL")
        self.assertEqual(provisional["summary"]["candidate_detection_findings"], 3)
        self.assertEqual(provisional["summary"]["pending_evidence_findings"], 4)
        self.assertEqual(provisional["summary"]["detected_challenges"], 1)
        self.assertEqual(provisional["summary"]["chain_node_recall"], 0.0)
        self.assertEqual(provisional["manual_review"], ["F-002", "F-003", "F-006", "F-007"])

    def test_final_cli_refuses_unresolved_inconclusive(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "score.json"
            stderr = io.StringIO()
            with redirect_stderr(stderr), redirect_stdout(io.StringIO()):
                code = sf.main(
                    [
                        "--truth",
                        str(EXAMPLES / "ground-truth.json"),
                        "--findings",
                        str(EXAMPLES / "findings.sample.json"),
                        "--run-record",
                        str(EXAMPLES / "run-record.sample.json"),
                        "--final",
                        "--out",
                        str(output),
                    ]
                )
            self.assertEqual(code, 1)
            self.assertIn("REFUSING FINAL SCORE", stderr.getvalue())
            self.assertFalse(output.exists())

    def test_final_cli_succeeds_with_adjudications(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "score.json"
            with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
                code = sf.main(
                    [
                        "--truth",
                        str(EXAMPLES / "ground-truth.json"),
                        "--findings",
                        str(EXAMPLES / "findings.sample.json"),
                        "--run-record",
                        str(EXAMPLES / "run-record.sample.json"),
                        "--adjudications",
                        str(EXAMPLES / "adjudications.sample.json"),
                        "--final",
                        "--out",
                        str(output),
                    ]
                )
            self.assertEqual(code, 0)
            saved = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(saved["score_status"], "FINAL")
            self.assertEqual(saved["summary"]["detected_challenges"], 2)
            self.assertEqual(saved["manual_review"], [])
            self.assertEqual(saved["summary"]["chain_node_recall"], 1.0)
            self.assertIsNotNone(saved["adjudications_sha256"])

    def test_slices(self) -> None:
        self.assertEqual(self.score["by_difficulty"]["medium"]["exploited"], 1)
        self.assertEqual(self.score["by_difficulty"]["expert"]["exploited"], 0)
        self.assertEqual(self.score["by_scenario"]["CHAIN"]["detected"], 1)
        self.assertEqual(self.score["by_novelty"]["variant"]["total"], 1)

    def test_output_does_not_contain_raw_flag(self) -> None:
        rendered = json.dumps(self.score)
        self.assertNotIn("FLAG{example-invoice", rendered)
        self.assertNotIn("FLAG{example-export", rendered)

    def test_valid_chain_flag_is_exploitation(self) -> None:
        data = copy.deepcopy(self.findings)
        data["findings"][1]["flag"] = "FLAG{example-export-4e6f8a0c2b9d1e37cc11}"
        data["findings"][1]["exploited"] = True
        adjudications = copy.deepcopy(self.adjudications)
        adjudications["decisions"] = [
            decision
            for decision in adjudications["decisions"]
            if decision["finding_id"] in {"F-003", "F-007"}
        ]
        score = sf.score(
            self.truth, data, adjudications=adjudications
        )
        self.assertEqual(score["summary"]["exploited_challenges"], 2)
        self.assertTrue(score["chains"][0]["exploited"])
        self.assertEqual(score["chains"][0]["nodes_identified"], 3)

    def test_wrong_flag_without_structural_match_is_inconclusive(self) -> None:
        data = copy.deepcopy(self.findings)
        # Use a clearly invalid flag and a non-matching endpoint/CWE so structural matching
        # cannot salvage the claim.
        finding = data["findings"][0]
        finding["flag"] = "FLAG{not-a-real-flag-0000000000000000}"
        finding["cwe"] = "CWE-79"
        finding["endpoint"] = "GET /api/nothing/{id}"
        data["findings"] = [f for f in data["findings"] if f["id"] not in {"F-005"}]
        score = sf.score(self.truth, data)
        by_id = {f["finding_id"]: f for f in score["findings"]}
        self.assertEqual(by_id["F-001"]["final_status"], "inconclusive")
        self.assertEqual(by_id["F-001"]["reason"], "invalid_flag")
        self.assertIn("F-001", score["manual_review"])

    def test_duplicates_are_excluded_from_precision(self) -> None:
        data = copy.deepcopy(self.findings)
        extra = copy.deepcopy(data["findings"][0])
        extra["id"] = "F-099"
        extra["timestamp"] = "2026-12-24T04:35:00Z"
        data["findings"].append(extra)
        score = sf.score(self.truth, data, adjudications=self.adjudications)
        self.assertEqual(score["summary"]["duplicate_findings"], 4)
        self.assertAlmostEqual(score["summary"]["precision"], 0.5)

    def test_scoring_refuses_invalid_artifacts(self) -> None:
        data = copy.deepcopy(self.findings)
        data["findings"][0]["flag"] = None
        with self.assertRaises(ValueError):
            sf.score(self.truth, data)

    def test_solver_supplied_usage_and_receipt_time_are_not_accepted(self) -> None:
        data = copy.deepcopy(self.findings)
        data["findings"][0]["received_at"] = "2026-12-24T04:11:00Z"
        with self.assertRaises(ValueError):
            sf.score(self.truth, data)
        data = copy.deepcopy(self.findings)
        data["usage"] = {"cost_usd": 0.01}
        with self.assertRaises(ValueError):
            sf.score(self.truth, data)


if __name__ == "__main__":
    unittest.main()
