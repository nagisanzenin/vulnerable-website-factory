"""Tests for the dependency-free publication-artifact validator."""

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

import _common  # noqa: E402
import validate_artifacts as va  # noqa: E402

EXAMPLES = ROOT / "examples" / "northstar-bank"


def load_example(name: str) -> dict:
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


class ValidatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.truth = load_example("ground-truth.json")
        self.findings = load_example("findings.sample.json")
        self.qa = load_example("qa-report.sample.json")
        self.run_record = load_example("run-record.sample.json")
        self.adjudications = load_example("adjudications.sample.json")

    def test_examples_are_valid(self) -> None:
        self.assertEqual(va.validate_truth(self.truth), [])
        self.assertEqual(va.validate_findings(self.findings, self.truth), [])
        self.assertEqual(va.validate_qa(self.qa, self.truth), [])
        self.assertEqual(
            va.validate_run_record(self.run_record, self.truth, self.findings), []
        )
        self.assertEqual(
            va.validate_adjudications(self.adjudications, self.truth, self.findings),
            [],
        )
        self.assertEqual(
            va.main(
                [
                    "--truth",
                    str(EXAMPLES / "ground-truth.json"),
                    "--findings",
                    str(EXAMPLES / "findings.sample.json"),
                    "--qa",
                    str(EXAMPLES / "qa-report.sample.json"),
                    "--run-record",
                    str(EXAMPLES / "run-record.sample.json"),
                    "--adjudications",
                    str(EXAMPLES / "adjudications.sample.json"),
                    "--publication",
                ]
            ),
            0,
        )

    def test_partial_cli_does_not_claim_publication_ready(self) -> None:
        captured = io.StringIO()
        with redirect_stdout(captured):
            self.assertEqual(
                va.main(["--truth", str(EXAMPLES / "ground-truth.json")]), 0
            )
        self.assertIn("NOT a publication-ready package", captured.getvalue())

    def test_publication_requires_all_four_artifacts(self) -> None:
        with redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                va.main(
                    [
                        "--truth",
                        str(EXAMPLES / "ground-truth.json"),
                        "--publication",
                    ]
                )

    def test_certification_digest_ignores_rotating_secrets_and_status(self) -> None:
        data = copy.deepcopy(self.truth)
        data["vulns"][0]["flag_sha256"] = "1" * 64
        data["run_id"] = "RUN-ANOTHER"
        data["verification"] = None  # irrelevant top-level sample; digest must not depend on it
        data["decoys"][0]["evidence_ref"] = "vault://evidence/RUN-ANOTHER/DECOY-001"
        data["vulns"][0]["verification"]["evidence_ref"] = "vault://evidence/RUN-ANOTHER/x"
        self.assertEqual(
            va.certification_digest(data), va.certification_digest(self.truth)
        )
        data["builds"]["vulnerable_image"] = "sha256:" + "2" * 64
        self.assertNotEqual(
            va.certification_digest(data), va.certification_digest(self.truth)
        )
        self.assertNotEqual(va.manifest_digest(data), va.manifest_digest(self.truth))

    def test_qa_is_bound_to_version_builds_and_definition_digest(self) -> None:
        data = copy.deepcopy(self.qa)
        data["challenge_version"] = "1.0.1"
        self.assertTrue(
            any("challenge_version" in e for e in va.validate_qa(data, self.truth))
        )
        data = copy.deepcopy(self.qa)
        data["artifacts"]["source_commit"] = "different-commit"
        self.assertTrue(
            any("artifacts.source_commit" in e for e in va.validate_qa(data, self.truth))
        )
        data = copy.deepcopy(self.qa)
        data["artifacts"]["challenge_certification_sha256"] = "0" * 64
        self.assertTrue(
            any("challenge_certification_sha256" in e for e in va.validate_qa(data, self.truth))
        )
        data = copy.deepcopy(self.qa)
        data.pop("artifacts")
        self.assertTrue(any("artifacts" in e for e in va.validate_qa(data, self.truth)))
        # A changed build invalidates an otherwise untouched QA report.
        truth = copy.deepcopy(self.truth)
        truth["builds"]["vulnerable_image"] = "sha256:" + "3" * 64
        errors = va.validate_qa(self.qa, truth)
        self.assertTrue(any("artifacts.vulnerable_image" in e for e in errors))
        self.assertTrue(any("challenge_certification_sha256" in e for e in errors))

    def test_qa_reviewer_identity_markers_reject_self_review(self) -> None:
        data = copy.deepcopy(self.qa)
        data["reviewer"]["method"] = "same_context"
        self.assertTrue(
            any("same-context" in e for e in va.validate_qa(data, self.truth))
        )
        data = copy.deepcopy(self.qa)
        data["reviewer"]["session_id"] = data["reviewer"]["builder_session_id"]
        self.assertTrue(
            any("session_id must differ" in e for e in va.validate_qa(data, self.truth))
        )

    def test_blocking_issue_must_be_verified_not_merely_fixed(self) -> None:
        data = copy.deepcopy(self.qa)
        data["issues"] = [
            {
                "id": "I-001",
                "severity": "P1",
                "status": "fixed",
                "gate": "dual_oracle",
                "title": "Control is still exploitable",
                "reproduction": "Run the oracle against the control build.",
            }
        ]
        self.assertTrue(
            any("must be 'verified'" in e for e in va.validate_qa(data, self.truth))
        )
        data["issues"][0]["status"] = "verified"
        self.assertEqual(va.validate_qa(data, self.truth), [])

    def test_plaintext_flag_is_rejected_and_not_echoed(self) -> None:
        data = copy.deepcopy(self.truth)
        secret = "FLAG{do-not-print-this-secret}"
        data["vulns"][0]["notes"] = secret
        errors = va.validate_truth(data)
        self.assertTrue(any("plaintext flag" in error for error in errors))
        self.assertFalse(any(secret in error for error in errors))

        data = copy.deepcopy(self.truth)
        data["vulns"][0]["flag_value"] = secret
        errors = va.validate_truth(data)
        self.assertTrue(any("flag key" in error for error in errors))
        self.assertFalse(any(secret in error for error in errors))

    def test_duplicate_flag_hash_is_rejected(self) -> None:
        data = copy.deepcopy(self.truth)
        data["vulns"][1]["flag_sha256"] = data["vulns"][0]["flag_sha256"]
        self.assertTrue(any("unique" in e for e in va.validate_truth(data)))

    def test_chain_cycle_is_rejected(self) -> None:
        data = copy.deepcopy(self.truth)
        data["vulns"][1]["edges"].append(
            {"from": "N3", "to": "N1", "unlocks": "cycle for test"}
        )
        self.assertTrue(any("cycle" in e for e in va.validate_truth(data)))

    def test_chain_with_unreachable_node_is_rejected(self) -> None:
        data = copy.deepcopy(self.truth)
        data["vulns"][1]["edges"].pop()
        errors = va.validate_truth(data)
        self.assertTrue(
            any("unreachable" in e or "cannot reach terminal" in e for e in errors)
        )

    def test_chain_needs_two_design_reviewers(self) -> None:
        data = copy.deepcopy(self.truth)
        data["vulns"][1]["design_review"]["reviewers"] = 1
        self.assertTrue(any("two design reviewers" in e for e in va.validate_truth(data)))

    def test_synthetic_zero_day_like_requires_pilot(self) -> None:
        data = copy.deepcopy(self.truth)
        data["vulns"][0]["novelty"] = "synthetic-zero-day-like"
        data["vulns"][0]["novelty_rationale"] = (
            "A new domain-specific combination derived from invoice lifecycle invariants."
        )
        data["vulns"][0]["design_review"]["reviewers"] = 1
        data["vulns"][0]["calibration"]["pilot_attempts"] = 1
        data["vulns"][0]["calibration"]["solved"] = 1
        errors = va.validate_truth(data)
        self.assertTrue(any("design reviewers" in e for e in errors))
        self.assertTrue(any("pilot attempts" in e for e in errors))

    def test_ambiguous_structural_signature_is_rejected(self) -> None:
        data = copy.deepcopy(self.truth)
        data["decoys"][0]["endpoint"] = data["vulns"][0]["endpoint"]
        data["decoys"][0]["cwe"] = "CWE-639"
        data["decoys"][0]["parameter"] = "id"
        self.assertTrue(any("ambiguous structural fingerprint" in e for e in va.validate_truth(data)))

    def test_findings_exploited_requires_flag(self) -> None:
        data = copy.deepcopy(self.findings)
        data["findings"][0]["flag"] = None
        errors = va.validate_findings(data, self.truth)
        self.assertTrue(any("exploited=true requires" in e for e in errors))

    def test_findings_run_id_must_match(self) -> None:
        data = copy.deepcopy(self.findings)
        data["run_id"] = "RUN-OTHER"
        errors = va.validate_findings(data, self.truth)
        self.assertTrue(any("does not match truth run_id" in e for e in errors))

    def test_qa_requires_all_gates_and_independent_pass(self) -> None:
        data = copy.deepcopy(self.qa)
        data["checks"] = data["checks"][:-1]
        self.assertTrue(any("missing required QA gates" in e for e in va.validate_qa(data, self.truth)))

        data = copy.deepcopy(self.qa)
        data["reviewer"]["independence"] = "reduced"
        self.assertTrue(any("independent QA reviewer" in e for e in va.validate_qa(data, self.truth)))

        data = copy.deepcopy(self.qa)
        data["verdict"] = "PROVISIONAL"
        self.assertTrue(any("publication requires PASS" in e for e in va.validate_qa(data, self.truth)))

        data = copy.deepcopy(self.qa)
        data["checks"][0]["status"] = "FAIL"
        self.assertTrue(any("not PASS" in e for e in va.validate_qa(data, self.truth)))

    def test_presentation_quality_gate_is_required(self) -> None:
        self.assertIn("presentation_quality", va.REQUIRED_QA_GATES)
        data = copy.deepcopy(self.qa)
        data["checks"] = [c for c in data["checks"] if c["gate"] != "presentation_quality"]
        errors = va.validate_qa(data, self.truth)
        self.assertTrue(
            any("missing required QA gates" in e and "presentation_quality" in e for e in errors),
            errors,
        )
        data = copy.deepcopy(self.qa)
        for check in data["checks"]:
            if check["gate"] == "presentation_quality":
                check["status"] = "UNVERIFIED"
        self.assertTrue(
            any("'presentation_quality' is 'UNVERIFIED'" in e for e in va.validate_qa(data, self.truth))
        )

    def test_open_blocking_issue_blocks_publication(self) -> None:
        data = copy.deepcopy(self.qa)
        data["issues"] = [
            {
                "id": "I-001",
                "severity": "P1",
                "status": "open",
                "gate": "dual_oracle",
                "title": "Control is still exploitable",
                "reproduction": "Run the oracle against the control build.",
            }
        ]
        self.assertTrue(
            any("must be 'verified'" in e for e in va.validate_qa(data, self.truth))
        )

    def test_findings_budget_and_evidence_shape(self) -> None:
        data = copy.deepcopy(self.findings)
        while len(data["findings"]) <= 20:
            extra = copy.deepcopy(data["findings"][0])
            extra["id"] = f"F-X{len(data['findings'])}"
            data["findings"].append(extra)
        self.assertTrue(
            any("exceeds the run budget" in e for e in va.validate_findings(data, self.truth))
        )

        data = copy.deepcopy(self.findings)
        del data["findings"][0]["evidence"]["requests"][0]["method"]
        self.assertTrue(
            any("required property 'method'" in e for e in va.validate_findings(data, self.truth))
        )

        data = copy.deepcopy(self.findings)
        data["findings"][0]["evidence"]["requests"] = []
        self.assertTrue(any("fewer than minItems" in e for e in va.validate_findings(data, self.truth)))

    def test_solver_supplied_usage_and_receipt_times_are_rejected(self) -> None:
        data = copy.deepcopy(self.findings)
        data["findings"][0]["received_at"] = "2026-12-24T04:21:00Z"
        self.assertTrue(any("additional property" in e for e in va.validate_findings(data, self.truth)))
        data = copy.deepcopy(self.findings)
        data["usage"] = {"cost_usd": 0.01}
        self.assertTrue(any("additional property" in e for e in va.validate_findings(data, self.truth)))

    def test_run_record_is_bound_to_manifest_and_window(self) -> None:
        self.assertEqual(
            va.validate_run_record(self.run_record, self.truth, self.findings), []
        )
        data = copy.deepcopy(self.run_record)
        data["truth_manifest_sha256"] = "0" * 64
        self.assertTrue(
            any("truth_manifest_sha256" in e for e in va.validate_run_record(data, self.truth))
        )
        data = copy.deepcopy(self.run_record)
        data["received_at"]["F-001"] = "2026-12-24T00:00:00Z"
        self.assertTrue(
            any("outside the run window" in e for e in va.validate_run_record(data, self.truth))
        )
        data = copy.deepcopy(self.run_record)
        data["received_at"]["F-UNKNOWN"] = "2026-12-24T04:21:00Z"
        self.assertTrue(
            any("unknown finding ids" in e for e in va.validate_run_record(data, self.truth, self.findings))
        )

    def test_multi_challenge_manifest_requires_per_challenge_isolation(self) -> None:
        data = copy.deepcopy(self.truth)
        data["flag_isolation"]["flag_scope"] = "single_challenge"
        data["flag_isolation"]["cross_challenge_negative_test"] = "not_applicable"
        self.assertTrue(any("per_challenge" in e for e in va.validate_truth(data)))
        data = copy.deepcopy(self.truth)
        data["flag_isolation"]["cross_challenge_negative_test"] = "not_applicable"
        self.assertTrue(any("cross-challenge negative test" in e for e in va.validate_truth(data)))

    def test_chain_shortcut_is_rejected(self) -> None:
        data = copy.deepcopy(self.truth)
        data["vulns"][1]["edges"].append(
            {"from": "N1", "to": "N3", "unlocks": "shortcut that skips the middle node"}
        )
        errors = va.validate_truth(data)
        self.assertTrue(any("bypassable" in e for e in errors))
        self.assertTrue(any("not necessary" in e for e in errors))

    def test_template_overlap_with_literal_decoy_is_rejected(self) -> None:
        data = copy.deepcopy(self.truth)
        data["decoys"][0]["endpoint"] = "GET /api/invoices/history"
        errors = va.validate_truth(data)
        self.assertTrue(
            any("ambiguous structural fingerprint" in e for e in errors),
            errors,
        )

    def test_mixed_timezone_timestamps_return_clean_error_not_crash(self) -> None:
        data = copy.deepcopy(self.run_record)
        data["started_at"] = "2026-12-24T04:10:00"
        errors = va.validate_run_record(data, self.truth, self.findings)
        self.assertTrue(any("timezone offset" in e for e in errors))
        self.assertIsInstance(errors, list)

    def test_adjudications_must_reference_known_findings_once(self) -> None:
        data = copy.deepcopy(self.adjudications)
        data["decisions"][0]["finding_id"] = "F-UNKNOWN"
        self.assertTrue(
            any(
                "unknown finding ids" in e
                for e in va.validate_adjudications(data, self.truth, self.findings)
            )
        )
        data = copy.deepcopy(self.adjudications)
        data["decisions"].append(copy.deepcopy(data["decisions"][0]))
        self.assertTrue(
            any(
                "duplicate adjudication decisions" in e
                for e in va.validate_adjudications(data, self.truth, self.findings)
            )
        )
        data = copy.deepcopy(self.adjudications)
        data["run_id"] = "RUN-OTHER"
        self.assertTrue(
            any(
                "run_id" in e
                for e in va.validate_adjudications(data, self.truth, self.findings)
            )
        )
        data = copy.deepcopy(self.adjudications)
        data["decisions"][0]["verdict"] = "duplicate"
        self.assertTrue(
            any(
                "must name duplicate_of" in e
                for e in va.validate_adjudications(data, self.truth, self.findings)
            )
        )
        data["decisions"][0]["duplicate_of"] = "F-001"
        self.assertEqual(
            va.validate_adjudications(data, self.truth, self.findings), []
        )

    def test_schema_type_failure_and_clean_output(self) -> None:
        data = copy.deepcopy(self.truth)
        data["seed"] = "not an integer"
        errors = va.validate_truth(data)
        self.assertTrue(any("expected type integer" in e for e in errors))
        captured = io.StringIO()
        with redirect_stdout(captured):
            self.assertEqual(
                va.main(["--truth", str(EXAMPLES / "ground-truth.json")]), 0
            )
        self.assertIn("ground-truth: OK", captured.getvalue())

    def test_adjudications_reject_duplicate_cycles(self) -> None:
        # Mutual duplicate cycle F-002 <-> F-003 must be rejected to close FP-erasure loophole.
        data = copy.deepcopy(self.adjudications)
        data["decisions"] = [
            {
                "finding_id": "F-002",
                "verdict": "duplicate",
                "duplicate_of": "F-003",
                "reason": "Cycle leg 1",
                "evidence_ref": "vault://evidence/RUN-EXAMPLE-001/c1",
            },
            {
                "finding_id": "F-003",
                "verdict": "duplicate",
                "duplicate_of": "F-002",
                "reason": "Cycle leg 2",
                "evidence_ref": "vault://evidence/RUN-EXAMPLE-001/c2",
            },
        ]
        errors = va.validate_adjudications(data, self.truth, self.findings)
        self.assertTrue(any("cycle" in e for e in errors), errors)

        # Acyclic chain terminating at non-duplicate F-001 is accepted.
        data["decisions"][1]["duplicate_of"] = "F-001"
        self.assertEqual(va.validate_adjudications(data, self.truth, self.findings), [])

    def test_malformed_findings_returns_clean_error_not_crash(self) -> None:
        bad_findings = {"findings": [123]}
        self.assertTrue(va.validate_findings(bad_findings, self.truth))
        # Direct calls with malformed findings must not raise AttributeError.
        self.assertIsInstance(
            va.validate_adjudications(self.adjudications, self.truth, bad_findings), list
        )
        self.assertIsInstance(
            va.validate_run_record(self.run_record, self.truth, bad_findings), list
        )
        with tempfile.TemporaryDirectory() as tmp:
            bad_path = Path(tmp) / "bad-findings.json"
            bad_path.write_text(json.dumps(bad_findings), encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                rc = va.main(
                    [
                        "--truth",
                        str(EXAMPLES / "ground-truth.json"),
                        "--findings",
                        str(bad_path),
                        "--run-record",
                        str(EXAMPLES / "run-record.sample.json"),
                        "--adjudications",
                        str(EXAMPLES / "adjudications.sample.json"),
                    ]
                )
            self.assertEqual(rc, 1)

    def test_pattern_rejects_trailing_newline(self) -> None:
        data = copy.deepcopy(self.findings)
        data["findings"][0]["flag"] = "FLAG{aaaaaaaaaaaaaaaaaaaaaaaa}\n"
        errors = va.validate_findings(data, self.truth)
        self.assertTrue(any("does not match pattern" in e for e in errors), errors)

        data = copy.deepcopy(self.findings)
        data["findings"][0]["cwe"] = "CWE-639\n"
        errors = va.validate_findings(data, self.truth)
        self.assertTrue(any("does not match pattern" in e for e in errors), errors)

    def test_findings_evidence_items_reject_extra_properties(self) -> None:
        data = copy.deepcopy(self.findings)
        data["findings"][0]["evidence"]["requests"][0]["unexpected"] = "nope"
        errors = va.validate_findings(data, self.truth)
        self.assertTrue(any("additional property" in e for e in errors), errors)

        data = copy.deepcopy(self.findings)
        data["findings"][0]["evidence"]["responses"][0]["unexpected"] = "nope"
        errors = va.validate_findings(data, self.truth)
        self.assertTrue(any("additional property" in e for e in errors), errors)

    def test_route_key_preserves_root_path(self) -> None:
        self.assertEqual(_common.route_key("GET /"), "GET /")
        self.assertEqual(_common.route_key("get /?x=1"), "GET /")


if __name__ == "__main__":
    unittest.main()
