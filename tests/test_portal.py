#!/usr/bin/env python3
"""Standard tier: generation, manifest and component registry. Runtime behaviour is checked by
scripts/check_portal.py against a running lab."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import component_registry  # noqa: E402
import new_lab  # noqa: E402


class PortalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def make(self, name: str, **kwargs) -> Path:
        lab = Path(self.tmp.name) / name / "northgate-lab"
        new_lab.generate(lab, "V04", "banking", "easy", **kwargs)
        return lab

    def test_classic_output_has_no_portal(self):
        lab = self.make("a")
        self.assertFalse((lab / "src/portal").exists())
        self.assertFalse((lab / "artifacts/app-manifest.json").exists())
        self.assertNotIn("require('./portal')", (lab / "src/app.js").read_text(encoding="utf-8"))

    def test_standard_adds_portal_and_leaves_no_placeholder(self):
        lab = self.make("a", tier="standard", seed=7)
        self.assertIn("require('./portal')(module.exports)", (lab / "src/app.js").read_text(encoding="utf-8"))
        for f in (lab / "src").rglob("*"):
            if f.is_file():
                self.assertNotRegex(f.read_text(encoding="utf-8"), r"\{\{[a-z_]+\}\}", f.name)

    def test_generation_is_deterministic_and_the_seed_changes_identity(self):
        def manifest(name, seed):
            lab = self.make(name, tier="standard", seed=seed)
            return json.loads((lab / "artifacts/app-manifest.json").read_text(encoding="utf-8"))

        one, again, other = manifest("a", 7), manifest("b", 7), manifest("c", 8)
        self.assertEqual(one, again)
        self.assertNotEqual(one["application"]["version"], other["application"]["version"])

    def test_manifest_has_every_field_the_schema_requires(self):
        lab = self.make("a", tier="standard", dataset="holdout")
        manifest = json.loads((lab / "artifacts/app-manifest.json").read_text(encoding="utf-8"))
        schema = json.loads((ROOT / "schemas/app-manifest.schema.json").read_text(encoding="utf-8"))
        for key in schema["required"]:
            self.assertIn(key, manifest)
        for key, spec in schema["properties"].items():
            for field in spec.get("required", []) if key in schema["required"] else []:
                self.assertIn(field, manifest[key], f"{key}.{field}")
        self.assertEqual(manifest["evaluation_profile"]["dataset"], "holdout")
        self.assertEqual(manifest["complexity"]["signed_in_pages"], len(manifest["complexity"]["page_paths"]))

    def test_standard_tier_is_northgate_only(self):
        with self.assertRaises(ValueError):
            self.make("a", tier="standard", variant="marrow")

    def test_agent_prompt_reserves_portal_routes(self):
        self.assertIn("src/portal", new_lab.agent_prompt(self.make("a", tier="standard")))
        self.assertNotIn("src/portal", new_lab.agent_prompt(self.make("b")))

    def test_every_component_is_current_and_has_provenance(self):
        registry = json.loads(component_registry.REGISTRY.read_text(encoding="utf-8"))
        self.assertEqual(component_registry.stale(registry), [])
        listed = set()
        for component in registry["components"]:
            self.assertTrue(component["provenance"]["origin"] and component["provenance"]["licence"], component["id"])
            listed.update(component["files"])
        partials = {p.relative_to(ROOT).as_posix() for p in (ROOT / "assets/portal/src/portal/views/components").glob("*.ejs")}
        self.assertEqual(partials - listed, {"assets/portal/src/portal/views/components/csrf.ejs"})

    def test_every_portal_post_route_checks_a_request_token(self):
        routes = [line for f in (ROOT / "assets/portal/src/portal").glob("*.js")
                  for line in f.read_text(encoding="utf-8").splitlines() if "route('post'" in line]
        self.assertGreater(len(routes), 20)
        for line in routes:
            self.assertIn("lib.csrf", line)

    def test_standard_tier_names_every_table_column(self):
        lab = self.make("a", tier="standard")
        for view in (lab / "src/views").rglob("*.ejs"):
            self.assertNotIn("<th></th>", view.read_text(encoding="utf-8"), view.name)

    def test_a_test_fixture_is_marked(self):
        sys.path.insert(0, str(ROOT / "tests/fixtures/northgate_v04"))
        from install import install
        lab = self.make("a", tier="standard")
        install(lab)
        self.assertTrue((lab / "artifacts/TEST_FIXTURE").is_file())

    def test_manifest_names_the_built_source_and_the_agent(self):
        import build_challenge as b
        lab = self.make("a", tier="standard")
        scaffold = json.loads((lab / "artifacts/app-manifest.json").read_text())["application"]["source_sha256"]
        (lab / "src/app.js").write_text((lab / "src/app.js").read_text() + "// built\n")
        b.AGENT_RUNS.clear()
        b.note_agent_result('not json')
        b.note_agent_result(json.dumps({"type": "result", "subtype": "success", "modelUsage": {"m-1": {}}, "num_turns": 3}))
        b.stamp_manifest(lab)
        b.stamp_manifest(lab)  # a fix round stamps again
        manifest = json.loads((lab / "artifacts/app-manifest.json").read_text())
        self.assertEqual(manifest["build"]["scaffold_sha256"], scaffold)
        self.assertEqual(manifest["application"]["source_sha256"], b.new_lab.source_hash(lab))
        self.assertNotEqual(manifest["application"]["source_sha256"], scaffold)
        self.assertEqual(manifest["build"]["agent_runs"][0]["models"], ["m-1"])


if __name__ == "__main__":
    unittest.main()
