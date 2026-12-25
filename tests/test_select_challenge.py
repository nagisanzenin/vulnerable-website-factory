"""Tests for the deterministic challenge selector and its prompt generator."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import select_challenge as sc  # noqa: E402

TAXONOMY = json.loads((ROOT / "coverage" / "taxonomy.json").read_text(encoding="utf-8"))
REGISTRY = json.loads((ROOT / "coverage" / "registry.json").read_text(encoding="utf-8"))


class SelectTest(unittest.TestCase):
    def setUp(self) -> None:
        self.class_ids = {c["id"] for c in TAXONOMY["classes"]}
        self.industry_ids = {i["id"] for i in TAXONOMY["industries"]}
        self.difficulty_ids = {d["id"] for d in TAXONOMY["difficulties"]}

    def test_returns_valid_cell(self) -> None:
        s = sc.select(TAXONOMY, REGISTRY)
        self.assertIn(s["class"], self.class_ids)
        self.assertIn(s["industry"], self.industry_ids)
        self.assertIn(s["difficulty"], self.difficulty_ids)

    def test_deterministic(self) -> None:
        a = sc.select(TAXONOMY, REGISTRY, seed="abc")
        b = sc.select(TAXONOMY, REGISTRY, seed="abc")
        self.assertEqual((a["class"], a["industry"], a["difficulty"]),
                         (b["class"], b["industry"], b["difficulty"]))

    def test_industry_filter_respected(self) -> None:
        s = sc.select(TAXONOMY, REGISTRY, industry="banking")
        self.assertEqual(s["industry"], "banking")

    def test_class_filter_respected(self) -> None:
        s = sc.select(TAXONOMY, REGISTRY, vuln_class="V07")
        self.assertEqual(s["class"], "V07")

    def test_unknown_filter_raises(self) -> None:
        with self.assertRaises(ValueError):
            sc.select(TAXONOMY, REGISTRY, industry="atlantis")

    def test_prefers_uncovered_cell(self) -> None:
        saturated = {"labs": [
            {"id": f"x{i}", "class": "V01", "industry": "logistics", "difficulty": "easy",
             "shape": "single", "status": "built"}
            for i in range(5)
        ]}
        s = sc.select(TAXONOMY, saturated)
        self.assertNotEqual((s["class"], s["industry"], s["difficulty"]),
                            ("V01", "logistics", "easy"))
        self.assertEqual(s["coverage"]["cell_count"], 0)

    def test_in_progress_counts_unless_excluded(self) -> None:
        reg = {"labs": [{"id": "wip", "class": "V03", "industry": "education",
                         "difficulty": "hard", "shape": "single", "status": "in_progress"}]}
        counted = sc.select(TAXONOMY, reg, include_in_progress=True)["counted_labs"]
        excluded = sc.select(TAXONOMY, reg, include_in_progress=False)["counted_labs"]
        self.assertEqual(counted, 1)
        self.assertEqual(excluded, 0)

    def test_also_classes_count_toward_coverage(self) -> None:
        reg = {"labs": [{"id": "c", "class": "V04", "also_classes": ["V08"],
                         "industry": "procurement", "difficulty": "expert",
                         "shape": "chain", "status": "built"}]}
        s = sc.select(TAXONOMY, reg, vuln_class="V08", industry="procurement", difficulty="expert")
        self.assertEqual(s["coverage"]["cell_count"], 1)

    def test_also_classes_null_does_not_crash(self) -> None:
        reg = {"labs": [{"id": "c", "class": "V04", "also_classes": None,
                         "industry": "procurement", "difficulty": "easy",
                         "shape": "single", "status": "built"}]}
        s = sc.select(TAXONOMY, reg, vuln_class="V04", industry="procurement", difficulty="easy")
        self.assertEqual(s["coverage"]["cell_count"], 1)


class PromptTest(unittest.TestCase):
    def test_prompt_has_key_fields_and_valid_paths(self) -> None:
        s = sc.select(TAXONOMY, REGISTRY, vuln_class="V01", industry="banking", difficulty="easy")
        p = sc.build_prompt(s, TAXONOMY, repo_root=ROOT, output_dir=Path("/tmp/runs/banking-v01-easy"))
        self.assertIn("SQL injection", p)
        self.assertIn("CWE-89", p)
        self.assertIn("Banking", p)
        self.assertIn("FLAG{[A-Za-z0-9_-]{24,}}", p)
        self.assertIn("SECURE baseline FIRST", p)
        self.assertNotIn("northline-xss", p)
        self.assertIn(str(ROOT / "examples" / "ledgerly-idor"), p)
        self.assertIn("/tmp/runs/banking-v01-easy", p)
        self.assertIn(str(ROOT / "SKILL.md"), p)
        self.assertIn(str(ROOT / "coverage" / "registry.json"), p)

    def test_managed_registry_omits_registry_edit_instruction(self) -> None:
        s = sc.select(TAXONOMY, REGISTRY, vuln_class="V01", industry="banking", difficulty="easy")
        p = sc.build_prompt(s, TAXONOMY, managed_registry=True)
        self.assertNotIn("coverage/registry.json", p)

    def test_expert_uses_chain_profile(self) -> None:
        s = sc.select(TAXONOMY, REGISTRY, vuln_class="V04", industry="banking", difficulty="expert")
        p = sc.build_prompt(s, TAXONOMY)
        self.assertIn("enterprise base", p.lower())
        self.assertIn("2-node chain", p)
        self.assertIn(str(ROOT / "assets" / "enterprise-base"), p)

    def test_easy_uses_standalone_profile(self) -> None:
        s = sc.select(TAXONOMY, REGISTRY, vuln_class="V01", industry="banking", difficulty="easy")
        p = sc.build_prompt(s, TAXONOMY)
        self.assertIn("single-container", p)
        self.assertIn("better-sqlite3", p)

    def test_local_only_class_warned(self) -> None:
        s = sc.select(TAXONOMY, REGISTRY, vuln_class="V05", industry="banking", difficulty="hard")
        p = sc.build_prompt(s, TAXONOMY)
        self.assertIn("strictly local", p)

    def test_emit_prompt_creates_nested_parent_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "nested" / "deep" / "prompt.txt"
            rc = sc.main(["--difficulty", "easy", "--emit-prompt", str(out), "--json"])
            self.assertEqual(rc, 0)
            self.assertTrue(out.is_file())
            self.assertGreater(len(out.read_text(encoding="utf-8")), 100)


if __name__ == "__main__":
    unittest.main()
