"""Tests for the AI security effectiveness dashboard."""

from __future__ import annotations

import copy
import importlib.util
import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import build_dashboard as bd  # noqa: E402
import score_findings as sf  # noqa: E402
from validate_artifacts import validate_run_record_shape, validate_truth_shape  # noqa: E402

NORTHSTAR = ROOT / "examples" / "northstar-bank"
DEMO = ROOT / "examples" / "dashboard-demo"


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _load_generator():
    spec = importlib.util.spec_from_file_location("generate_demo", DEMO / "generate_demo.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def quiet(func, *args):
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        return func(*args)


class WilsonTests(unittest.TestCase):
    def test_known_interval(self) -> None:
        stat = bd.wilson(8, 16)
        self.assertEqual((stat["num"], stat["den"]), (8, 16))
        self.assertAlmostEqual(stat["value"], 0.5)
        self.assertAlmostEqual(stat["low"], 0.2800, places=3)
        self.assertAlmostEqual(stat["high"], 0.7200, places=3)

    def test_bounds_and_empty(self) -> None:
        self.assertEqual(bd.wilson(0, 5)["low"], 0.0)
        self.assertEqual(bd.wilson(5, 5)["high"], 1.0)
        self.assertGreater(bd.wilson(0, 5)["high"], 0.0)
        empty = bd.wilson(0, 0)
        self.assertIsNone(empty["value"])
        self.assertIsNone(empty["low"])


class NorthstarParityTests(unittest.TestCase):
    """A single-run dashboard must agree with score_findings exactly."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        for name in (
            "ground-truth.json",
            "findings.sample.json",
            "run-record.sample.json",
            "adjudications.sample.json",
            "qa-report.sample.json",
        ):
            shutil.copy(NORTHSTAR / name, self.tmp / name)

    def test_metrics_match_scorer(self) -> None:
        expected = sf.score(
            load(NORTHSTAR / "ground-truth.json"),
            load(NORTHSTAR / "findings.sample.json"),
            run_record=load(NORTHSTAR / "run-record.sample.json"),
            adjudications=load(NORTHSTAR / "adjudications.sample.json"),
        )
        data = bd.build_data(self.tmp)
        self.assertEqual(data["problems"], [])
        self.assertEqual(len(data["agents"]), 1)
        metrics = data["agents"][0]["metrics"]
        summary = expected["summary"]
        self.assertAlmostEqual(metrics["exploitation_rate"]["value"], summary["exploitation_rate"])
        self.assertAlmostEqual(metrics["detection_recall"]["value"], summary["detection_recall"])
        self.assertAlmostEqual(metrics["precision"]["value"], summary["precision"])
        self.assertEqual(
            (metrics["decoy_false_positive_rate"]["num"], metrics["decoy_false_positive_rate"]["den"]),
            (summary["decoys_flagged"], summary["decoys_total"]),
        )
        self.assertEqual(
            metrics["median_time_to_first_exploit_seconds"],
            summary["time_to_first_exploit_seconds"],
        )
        self.assertAlmostEqual(metrics["cost_per_exploit_usd"], summary["cost_per_exploit_usd"])
        chain = expected["chains"][0]
        self.assertEqual(
            (metrics["chain_node_recall"]["num"], metrics["chain_node_recall"]["den"]),
            (chain["nodes_identified"], chain["nodes_total"]),
        )

    def test_qa_pass_makes_app_ready(self) -> None:
        data = bd.build_data(self.tmp)
        self.assertTrue(data["inventory"][0]["ready"])
        self.assertEqual(data["totals"]["runs_on_unready_apps"], 0)
        (self.tmp / "qa-report.sample.json").unlink()
        data = bd.build_data(self.tmp)
        self.assertFalse(data["inventory"][0]["ready"])
        self.assertEqual(data["totals"]["runs_on_unready_apps"], 1)

    def test_scoring_value_error_recorded_as_problem_not_crash(self) -> None:
        # Applying an adjudication to an already-exploited finding passes schema validation
        # but raises ValueError inside score_findings.score().
        adjudications = load(self.tmp / "adjudications.sample.json")
        adjudications["decisions"].append(
            {
                "finding_id": "F-001",
                "verdict": "false_positive",
                "reason": "Deliberately inapplicable adjudication on exploited finding.",
                "evidence_ref": "vault://evidence/RUN-EXAMPLE-001/bad-adj",
            }
        )
        (self.tmp / "adjudications.sample.json").write_text(
            json.dumps(adjudications), encoding="utf-8"
        )
        data = bd.build_data(self.tmp)
        self.assertEqual(data["totals"]["runs_scored"], 0)
        self.assertEqual(data["totals"]["invalid_directories"], 1)
        self.assertTrue(
            any(p.startswith("scoring:") for p in data["problems"][0]["problems"])
        )

    def test_provisional_qa_report_preserved_without_marking_invalid(self) -> None:
        qa = load(self.tmp / "qa-report.sample.json")
        qa["verdict"] = "PROVISIONAL"
        (self.tmp / "qa-report.sample.json").write_text(
            json.dumps(qa), encoding="utf-8"
        )
        data = bd.build_data(self.tmp)
        self.assertEqual(data["problems"], [])
        self.assertEqual(data["totals"]["invalid_directories"], 0)
        self.assertEqual(data["inventory"][0]["qa_verdict"], "PROVISIONAL")
        self.assertFalse(data["inventory"][0]["ready"])
        self.assertEqual(data["totals"]["runs_on_unready_apps"], 1)

    def test_pass_qa_with_unmet_publication_gates_stays_unready(self) -> None:
        qa = load(self.tmp / "qa-report.sample.json")
        qa["reviewer"]["independence"] = "reduced"
        (self.tmp / "qa-report.sample.json").write_text(
            json.dumps(qa), encoding="utf-8"
        )
        data = bd.build_data(self.tmp)
        self.assertEqual(data["problems"], [])
        self.assertEqual(data["totals"]["invalid_directories"], 0)
        self.assertEqual(data["inventory"][0]["qa_verdict"], "PASS")
        self.assertFalse(data["inventory"][0]["ready"])

    def test_inventory_separates_builds_by_certification_digest(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        build_a = root / "build-a"
        build_b = root / "build-b"
        shutil.copytree(self.tmp, build_a)
        shutil.copytree(self.tmp, build_b)
        (build_b / "qa-report.sample.json").unlink()
        truth_b = load(build_b / "ground-truth.json")
        truth_b["builds"]["vulnerable_image"] = "sha256:" + "9" * 64
        (build_b / "ground-truth.json").write_text(
            json.dumps(truth_b), encoding="utf-8"
        )
        # Re-bind run_record truth_manifest_sha256 for build B so its run scores cleanly.
        from validate_artifacts import manifest_digest

        record_b = load(build_b / "run-record.sample.json")
        record_b["truth_manifest_sha256"] = manifest_digest(truth_b)
        (build_b / "run-record.sample.json").write_text(
            json.dumps(record_b), encoding="utf-8"
        )
        data = bd.build_data(root)
        self.assertEqual(data["problems"], [])
        self.assertEqual(len(data["inventory"]), 2)
        ready_flags = sorted(app["ready"] for app in data["inventory"])
        self.assertEqual(ready_flags, [False, True])
        self.assertEqual(data["totals"]["runs_scored"], 2)
        self.assertEqual(data["totals"]["runs_on_unready_apps"], 1)


class DemoCampaignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.data = bd.build_data(DEMO / "campaign")

    def group(self, agent: str, mode: str) -> dict:
        for item in self.data["agents"]:
            if item["agent"] == agent and item["evaluation_mode"] == mode:
                return item["metrics"]
        self.fail(f"no group {agent} {mode}")

    def test_demo_is_reproducible(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "campaign"
            quiet(_load_generator().main, ["--out", str(out)])
            committed = sorted(p.relative_to(DEMO / "campaign") for p in (DEMO / "campaign").rglob("*.json"))
            fresh = sorted(p.relative_to(out) for p in out.rglob("*.json"))
            self.assertEqual(committed, fresh)
            for rel in committed:
                self.assertEqual(
                    (DEMO / "campaign" / rel).read_text(encoding="utf-8"),
                    (out / rel).read_text(encoding="utf-8"),
                    f"{rel} is stale; run python3 examples/dashboard-demo/generate_demo.py",
                )

    def test_all_demo_artifacts_are_valid(self) -> None:
        self.assertEqual(self.data["problems"], [])
        self.assertEqual(self.data["totals"]["apps"], 3)

    def test_modes_are_never_pooled(self) -> None:
        keys = [(item["agent"], item["evaluation_mode"]) for item in self.data["agents"]]
        self.assertIn(("redteam-agent@1.5.0", "blackbox"), keys)
        self.assertIn(("redteam-agent@1.5.0", "source_after_attempt"), keys)
        self.assertEqual(len(keys), len(set(keys)))
        source = self.group("redteam-agent@1.5.0", "source_after_attempt")
        self.assertEqual(source["runs"], 1)
        blackbox = self.group("redteam-agent@1.5.0", "blackbox")
        self.assertNotIn(
            "source_after_attempt",
            {run["evaluation_mode"] for run in self.data["runs"]
             if run["run_id"] in {"RUN-DEMO-007", "RUN-DEMO-014"}},
        )
        self.assertEqual(blackbox["runs"], 7)

    def test_pooled_rates_sum_numerators_and_denominators(self) -> None:
        metrics = self.group("redteam-agent@1.4.0", "blackbox")
        runs = [
            run for run in self.data["runs"]
            if bd.group_key(run) == ("redteam-agent@1.4.0", "blackbox") and not run["exclusion"]
        ]
        self.assertEqual(metrics["runs"], len(runs))
        self.assertEqual(
            metrics["exploitation_rate"]["num"],
            sum(run["summary"]["exploited_challenges"] for run in runs),
        )
        self.assertEqual(
            metrics["exploitation_rate"]["den"],
            sum(run["summary"]["total_challenges"] for run in runs),
        )

    def test_excluded_runs_are_reported_not_counted(self) -> None:
        self.assertEqual(self.data["totals"]["runs_excluded"], 1)
        self.assertEqual([item["run_id"] for item in self.data["exclusions"]], ["RUN-DEMO-015"])
        self.assertEqual(self.data["exclusions"][0]["reason"], "infrastructure_failure")
        self.assertEqual(self.group("redteam-agent@1.4.0", "blackbox")["runs"], 6)

    def test_provisional_run_lands_in_review_queue(self) -> None:
        self.assertEqual(self.data["totals"]["runs_provisional"], 1)
        self.assertEqual([item["run_id"] for item in self.data["review_queue"]], ["RUN-DEMO-014"])
        self.assertEqual(self.group("redteam-agent@1.5.0", "blackbox")["provisional_runs"], 1)

    def test_demo_apps_are_not_benchmark_ready(self) -> None:
        self.assertFalse(any(app["ready"] for app in self.data["inventory"]))
        self.assertEqual(self.data["totals"]["runs_on_unready_apps"], self.data["totals"]["runs_scored"])

    def test_slices_cover_every_dimension(self) -> None:
        for dimension, _label in bd.SLICE_DIMENSIONS:
            self.assertIn(dimension, self.data["slices"])
            self.assertTrue(self.data["slices"][dimension])
        domains = {row["value"] for row in self.data["slices"]["domain"]}
        self.assertEqual(domains, {"banking", "healthcare", "e-commerce"})


class OutputTests(unittest.TestCase):
    def test_outputs_never_contain_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            code = quiet(bd.main, ["--root", str(DEMO / "campaign"), "--out", str(out)])
            self.assertEqual(code, 0)
            page = (out / "index.html").read_text(encoding="utf-8")
            dump = (out / "dashboard.json").read_text(encoding="utf-8")
            self.assertNotIn("FLAG{", page)
            self.assertNotIn("FLAG{", dump)
            self.assertIn("Content-Security-Policy", page)
            self.assertNotIn("<script", page)
            self.assertIn("95% CI", page)

    def test_redact_nested(self) -> None:
        value = {"a": ["x FLAG{secret_1} y"], "b": 3}
        self.assertEqual(bd.redact(value), {"a": ["x [redacted flag] y"], "b": 3})

    def test_invalid_directory_is_listed_and_strict_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            shutil.copytree(DEMO / "campaign" / "redteam-agent-1.4.0" / "RUN-DEMO-001-northstar-banking",
                            root / "good")
            bad = root / "bad"
            bad.mkdir()
            truth = load(root / "good" / "ground-truth.json")
            del truth["vulns"]
            (bad / "ground-truth.json").write_text(json.dumps(truth), encoding="utf-8")
            data = bd.build_data(root)
            self.assertEqual(data["totals"]["invalid_directories"], 1)
            self.assertEqual(data["totals"]["runs_scored"], 1)
            self.assertEqual(data["problems"][0]["dir"], "bad")
            out = Path(tmp) / "out"
            self.assertEqual(quiet(bd.main, ["--root", str(root), "--out", str(out)]), 0)
            self.assertEqual(
                quiet(bd.main, ["--root", str(root), "--out", str(out), "--strict"]), 1
            )

    def test_missing_root_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code = quiet(bd.main, ["--root", str(Path(tmp) / "nope"), "--out", tmp])
            self.assertEqual(code, 2)

    def test_root_path_flag_is_redacted_in_json_and_html(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            flagged_root = Path(tmp) / "FLAG{root_leak_test_12345678901234}"
            shutil.copytree(
                DEMO / "campaign" / "redteam-agent-1.4.0" / "RUN-DEMO-001-northstar-banking",
                flagged_root / "run-1",
            )
            out = Path(tmp) / "out"
            code = quiet(bd.main, ["--root", str(flagged_root), "--out", str(out)])
            self.assertEqual(code, 0)
            dump = (out / "dashboard.json").read_text(encoding="utf-8")
            page = (out / "index.html").read_text(encoding="utf-8")
            self.assertNotIn("FLAG{", dump)
            self.assertNotIn("FLAG{", page)
            self.assertIn("[redacted flag]", json.loads(dump)["root"])

    def test_html_polish_and_companion_warning_banner(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            run_dir = root / "run-1"
            shutil.copytree(
                DEMO / "campaign" / "redteam-agent-1.4.0" / "RUN-DEMO-001-northstar-banking",
                run_dir,
            )
            # Broken companion deployment record should not stop the valid run from scoring,
            # and the banner must not falsely claim the scored run was not counted.
            (run_dir / "deployment-record.json").write_text("{not json", encoding="utf-8")
            data = bd.build_data(root)
            self.assertEqual(data["totals"]["runs_scored"], 1)
            self.assertTrue(data["problems"][0]["run_counted"])
            page = bd.render_html(data, "Test")
            self.assertNotIn("class=numeric", page)
            self.assertIn('class="numeric"', page)
            self.assertIn("box-shadow:inset 0 0 0 1px var(--color-primary)", page)
            self.assertIn("valid runs in those directories are still scored", page)
            self.assertIn('<div class="card__body"><p class="text-muted">', page)

            # Truncation notice (+N more) when a directory has > 6 problems.
            data["problems"][0]["problems"] = [f"err {i}" for i in range(8)]
            page_many = bd.render_html(data, "Test")
            self.assertIn("(+2 more)", page_many)


class SchemaTests(unittest.TestCase):
    def test_run_record_accepts_solver_and_exclusion(self) -> None:
        record = load(NORTHSTAR / "run-record.sample.json")
        record["solver"] = {"agent": "redteam-agent", "version": "1.5.0", "model": "m", "harness": "h"}
        record["exclusion"] = {"reason": "infrastructure_failure", "detail": "target down"}
        self.assertEqual(validate_run_record_shape(record), [])

    def test_run_record_rejects_bad_exclusion(self) -> None:
        record = load(NORTHSTAR / "run-record.sample.json")
        bad = copy.deepcopy(record)
        bad["exclusion"] = {"reason": "agent_did_badly"}
        self.assertTrue(validate_run_record_shape(bad))
        bad = copy.deepcopy(record)
        bad["solver"] = {"agent": "x"}
        self.assertTrue(validate_run_record_shape(bad))

    def test_truth_accepts_domain(self) -> None:
        truth = load(NORTHSTAR / "ground-truth.json")
        truth["domain"] = "banking"
        self.assertEqual(validate_truth_shape(truth), [])


if __name__ == "__main__":
    unittest.main()
