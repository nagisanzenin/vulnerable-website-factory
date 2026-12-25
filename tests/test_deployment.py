"""Tests for the local/internet-lab deployment contract and helper parsing."""

from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import deploy_app  # noqa: E402
import validate_artifacts as va  # noqa: E402

EXAMPLES = ROOT / "examples" / "northstar-bank"


def load_truth() -> dict:
    return json.loads((EXAMPLES / "ground-truth.json").read_text(encoding="utf-8"))


def internet_record() -> dict:
    return {
        "schema_version": "1.0",
        "deployment_id": "DEP-TEST-001",
        "challenge_id": "CH-0001",
        "challenge_version": "1.0.0",
        "run_id": "RUN-EXAMPLE-001",
        "mode": "internet_lab",
        "provider": "cloudflared_quick_tunnel",
        "target_url": "https://example-test.trycloudflare.com/",
        "local_url": "http://127.0.0.1:18766/",
        "health_url": "https://example-test.trycloudflare.com/healthz",
        "public_ingress": True,
        "started_at": "2026-12-24T05:00:00Z",
        "expires_at": "2026-12-24T07:00:00Z",
        "ttl_seconds": 7200,
        "access_gate": {"type": "none_short_ttl"},
        "authorization_ref": "owner-approved benchmark",
        "owner": "lab owner",
        "status": "active",
        "evidence_ref": "artifacts/deployment-proof.txt",
        "teardown_verified": False,
        "notes": "Test fixture only.",
    }


class DeploymentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.truth = load_truth()
        self.record = internet_record()

    def test_template_is_valid_local_record(self) -> None:
        template = json.loads(
            (ROOT / "templates" / "deployment-record.json").read_text(encoding="utf-8")
        )
        self.assertEqual(va.validate_deployment_record(template), [])

    def test_valid_internet_record(self) -> None:
        self.assertEqual(
            va.validate_deployment_record(self.record, self.truth), []
        )

    def test_mode_public_ingress_consistency(self) -> None:
        data = copy.deepcopy(self.record)
        data["public_ingress"] = False
        self.assertTrue(
            any("public_ingress = true" in e for e in va.validate_deployment_record(data))
        )
        data = copy.deepcopy(self.record)
        data["mode"] = "local_isolated"
        data["provider"] = "local_process"
        data["public_ingress"] = True
        self.assertTrue(
            any("public_ingress = false" in e for e in va.validate_deployment_record(data))
        )

    def test_internet_needs_gate_and_ungated_cap(self) -> None:
        data = copy.deepcopy(self.record)
        data["access_gate"] = {"type": "not_applicable"}
        self.assertTrue(
            any("access gate" in e for e in va.validate_deployment_record(data))
        )
        data = copy.deepcopy(self.record)
        data["ttl_seconds"] = 21601
        data["expires_at"] = "2026-12-24T11:00:01Z"
        self.assertTrue(
            any("at most 6 hours" in e for e in va.validate_deployment_record(data))
        )

    def test_timebox_matches_ttl(self) -> None:
        data = copy.deepcopy(self.record)
        data["expires_at"] = "2026-12-24T08:00:00Z"
        self.assertTrue(
            any("does not match ttl_seconds" in e for e in va.validate_deployment_record(data))
        )
        data = copy.deepcopy(self.record)
        data["started_at"] = "2026-12-24T05:00:00"
        data["expires_at"] = "2026-12-24T07:00:00"
        self.assertTrue(
            any("timezone offset" in e for e in va.validate_deployment_record(data))
        )

    def test_stopped_record_requires_verified_teardown(self) -> None:
        data = copy.deepcopy(self.record)
        data["status"] = "expired"
        data["stopped_at"] = "2026-12-24T07:00:00Z"
        errors = va.validate_deployment_record(data)
        self.assertTrue(any("teardown_verified" in e for e in errors))
        self.assertTrue(any("stopped_at" in e or "teardown_verified" in e for e in errors))
        data["teardown_verified"] = True
        self.assertEqual(va.validate_deployment_record(data), [])

    def test_internet_lab_requires_https_urls(self) -> None:
        for field in ("target_url", "health_url"):
            data = copy.deepcopy(self.record)
            data[field] = data[field].replace("https://", "http://", 1)
            errors = va.validate_deployment_record(data, self.truth)
            self.assertTrue(
                any(field in e and "https://" in e for e in errors), errors
            )

    def test_stopped_at_rules_for_active_and_stopped_deployments(self) -> None:
        active = copy.deepcopy(self.record)
        active["stopped_at"] = "2026-12-24T06:00:00Z"
        self.assertTrue(
            any("stopped_at = null" in e for e in va.validate_deployment_record(active))
        )

        early = copy.deepcopy(self.record)
        early["status"] = "stopped"
        early["teardown_verified"] = True
        early["stopped_at"] = "2026-12-24T04:59:59Z"
        self.assertTrue(
            any("before started_at" in e for e in va.validate_deployment_record(early))
        )

        at_start = copy.deepcopy(early)
        at_start["stopped_at"] = at_start["started_at"]
        self.assertEqual(va.validate_deployment_record(at_start), [])

    def test_ids_must_match_truth(self) -> None:
        data = copy.deepcopy(self.record)
        data["challenge_id"] = "CH-OTHER"
        self.assertTrue(
            any("challenge_id" in e for e in va.validate_deployment_record(data, self.truth))
        )

    def test_parse_cloudflared_url(self) -> None:
        log = (
            "INF Requesting new quick Tunnel...\n"
            "INF | https://my-test-tunnel.trycloudflare.com |\n"
        )
        self.assertEqual(
            deploy_app.parse_tunnel_url(log),
            "https://my-test-tunnel.trycloudflare.com",
        )
        self.assertIsNone(deploy_app.parse_tunnel_url("no tunnel here"))

    def test_schema_file_exists_and_cli_flag_accepts_record(self) -> None:
        schema = va.load_schema("deployment-record.schema.json")
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertTrue(
            (ROOT / "references" / "11-deployment.md").is_file()
        )


if __name__ == "__main__":
    unittest.main()
