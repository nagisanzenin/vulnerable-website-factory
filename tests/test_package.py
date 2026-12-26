"""Package-integrity checks for the portable agent skill."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def _load_build_bundle():
    spec = importlib.util.spec_from_file_location("build_bundle", SCRIPTS / "build_bundle.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class PackageTests(unittest.TestCase):
    def test_frontmatter(self) -> None:
        text = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\n"))
        frontmatter = text.split("---", 2)[1]
        name_match = re.search(r"^name:\s*(.+)$", frontmatter, re.MULTILINE)
        desc_match = re.search(r"^description:\s*(.+)$", frontmatter, re.MULTILINE)
        self.assertIsNotNone(name_match)
        self.assertIsNotNone(desc_match)
        name = name_match.group(1).strip()
        description = desc_match.group(1).strip()
        self.assertEqual(name, "vulnerable-website-factory")
        self.assertRegex(name, r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
        self.assertLessEqual(len(name), 64)
        self.assertLessEqual(len(description), 1024)
        self.assertGreater(len(description), 80)

    def test_required_files_exist(self) -> None:
        files = [
            "SKILL.md",
            "start.sh",
            "README.md",
            "README.vi.md",
            "CHANGELOG.md",
            "SECURITY.md",
            "CONTRIBUTING.md",
            "SHA256SUMS",
            "ruff.toml",
            "schemas/ground-truth.schema.json",
            "schemas/findings.schema.json",
            "schemas/qa-report.schema.json",
            "schemas/run-record.schema.json",
            "schemas/adjudications.schema.json",
            "schemas/deployment-record.schema.json",
            "scripts/validate_artifacts.py",
            "scripts/score_findings.py",
            "scripts/build_bundle.py",
            "scripts/build_dashboard.py",
            "examples/dashboard-demo/generate_demo.py",
            "prompts/qa-reviewer.md",
            "prompts/scenario-reviewer.md",
            "prompts/solver-calibration.md",
            "examples/northstar-bank/ground-truth.json",
            "examples/northstar-bank/findings.sample.json",
            "examples/northstar-bank/qa-report.sample.json",
            "examples/northstar-bank/run-record.sample.json",
            "examples/northstar-bank/adjudications.sample.json",
            "templates/adjudications.json",
            "templates/deployment-record.json",
            "references/11-deployment.md",
            "scripts/deploy_app.py",
            "scripts/check_presentation.py",
            "references/12-app-design-craft.md",
            "assets/design-kit/README.md",
            "assets/design-kit/css/tokens.css",
            "assets/design-kit/js/app.js",
            "assets/design-kit/pages/dashboard.html",
            "references/13-standalone-lab.md",
            "templates/lab-card.md",
            "templates/lab-runbook.md",
            "scripts/check_lab.py",
            "examples/ledgerly-idor/Dockerfile",
            "examples/ledgerly-idor/.dockerignore",
            "examples/ledgerly-idor/README.md",
            "examples/ledgerly-idor/docs/lab-card.md",
            "examples/ledgerly-idor/docs/RUNBOOK.md",
            "examples/ledgerly-idor/oracle/oracle.py",
            "examples/ledgerly-idor/artifacts/ground-truth.json",
            "examples/ledgerly-idor/src/slots/invoice-read.secure.js",
            "examples/ledgerly-idor/src/slots/invoice-read.vulnerable.js",
            "references/14-enterprise-profile.md",
            "references/15-chassis-lab.md",
            "assets/enterprise-base/README.md",
            "assets/enterprise-base/Dockerfile",
            "assets/enterprise-base/compose.yaml",
            "assets/enterprise-base/package-lock.json",
            "assets/enterprise-base/scripts/select-slots.cjs",
            "assets/enterprise-base/api/src/slots/types.ts",
            "assets/enterprise-base/api/src/seed/challenge.ts",
            "assets/enterprise-base/api/test/security.test.ts",
            "assets/enterprise-base/api/test/chain.oracle.test.ts",
            "assets/enterprise-base/api/test/chain.attachment.oracle.test.ts",
            "assets/enterprise-base/api/src/slots/invite-accept.unbound_email.ts",
            "assets/enterprise-base/api/src/slots/request-read.any_member.ts",
            "assets/enterprise-base/api/src/slots/attachment-fetch.any_member.ts",
            "assets/enterprise-base/web/src/main.tsx",
            "examples/keystone-larkspur-chain/README.md",
            "examples/keystone-larkspur-chain/docs/lab-card.md",
            "examples/keystone-larkspur-chain/docs/RUNBOOK.md",
            "examples/keystone-larkspur-chain/artifacts/ground-truth.json",
            "examples/keystone-larkspur-chain/artifacts/qa-report.json",
            "examples/keystone-larkspur-file-chain/README.md",
            "examples/keystone-larkspur-file-chain/docs/lab-card.md",
            "examples/keystone-larkspur-file-chain/docs/RUNBOOK.md",
            "examples/keystone-larkspur-file-chain/artifacts/ground-truth.json",
            "examples/keystone-larkspur-file-chain/artifacts/qa-report.json",
            "scripts/run-lab.sh",
            "scripts/select_challenge.py",
            "scripts/build_challenge.py",
            "scripts/factory-build.sh",
            "scripts/factory_setup.py",
            "scripts/factory_web.py",
            "scripts/chassis.py",
            "scripts/new_lab.py",
            "scripts/verify_lab.py",
            "assets/chassis/Dockerfile",
            "assets/chassis/VERSION",
            "assets/chassis/package.json",
            "assets/chassis/package-lock.json",
            "assets/chassis/bin/select-variant.js",
            "assets/chassis/lib/boot.sh",
            "assets/chassis/lib/server.js",
            "assets/chassis/scaffold/src/app.js",
            "assets/chassis/scaffold/oracle/oracle.py",
            "coverage/taxonomy.json",
            "coverage/registry.json",
            ".github/workflows/ci.yml",
            "dist/vulnerable-website-factory.full.md",
        ]
        for relative in files:
            self.assertTrue((ROOT / relative).is_file(), relative)

    def test_all_reference_files_are_linked_from_skill(self) -> None:
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        for reference in sorted((ROOT / "references").glob("*.md")):
            self.assertIn(reference.name, skill, f"{reference.name} is not discoverable")

    def test_markdown_links_resolve(self) -> None:
        link_re = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
        for markdown in ROOT.rglob("*.md"):
            if "dist" in markdown.parts or "node_modules" in markdown.parts:
                continue
            text = markdown.read_text(encoding="utf-8")
            for target in link_re.findall(text):
                target = target.strip().split()[0]
                if not target or target.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                file_part = target.split("#", 1)[0]
                if not file_part:
                    continue
                resolved = (markdown.parent / file_part).resolve()
                self.assertTrue(
                    resolved.exists(),
                    f"broken link in {markdown.relative_to(ROOT)}: {target}",
                )

    def test_json_files_parse_and_schemas_are_draft_2020_12(self) -> None:
        json_files = list((ROOT / "schemas").glob("*.json"))
        json_files += list((ROOT / "templates").glob("*.json"))
        json_files += list((ROOT / "examples").rglob("*.json"))
        for path in json_files:
            with path.open("r", encoding="utf-8") as handle:
                json.load(handle)
        for schema_path in (ROOT / "schemas").glob("*.json"):
            schema = json.loads(schema_path.read_text(encoding="utf-8"))
            self.assertEqual(
                schema.get("$schema"),
                "https://json-schema.org/draft/2020-12/schema",
                schema_path.name,
            )

    def test_example_schema_pointers_resolve(self) -> None:
        for path in (ROOT / "examples").rglob("*.json"):
            data = json.loads(path.read_text(encoding="utf-8"))
            schema_ref = data.get("$schema")
            if schema_ref:
                resolved = (path.parent / schema_ref).resolve()
                self.assertTrue(resolved.is_file(), f"{path}: $schema -> {schema_ref}")

    def test_bundle_is_fresh(self) -> None:
        module = _load_build_bundle()
        expected = module.build()
        actual = (ROOT / "dist" / "vulnerable-website-factory.full.md").read_text(
            encoding="utf-8"
        )
        self.assertEqual(
            actual,
            expected,
            "dist bundle is stale; run python3 scripts/build_bundle.py",
        )

    def test_bundle_includes_all_canonical_files(self) -> None:
        module = _load_build_bundle()
        section_paths = {path for path, _label in module.SECTIONS}
        for directory, declared in (
            ("references", section_paths),
            ("templates", set(module.TEMPLATE_FILES)),
            ("prompts", set(module.PROMPT_FILES)),
            ("schemas", set(module.SCHEMA_FILES)),
        ):
            for path in sorted((ROOT / directory).iterdir()):
                if not path.is_file():
                    continue
                rel = path.relative_to(ROOT).as_posix()
                self.assertIn(rel, declared, f"{rel} missing from scripts/build_bundle.py")

    def test_versions_are_synced(self) -> None:
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        readme_vi = (ROOT / "README.vi.md").read_text(encoding="utf-8")

        m_skill = re.search(r'^\s+version:\s*["\']?([0-9]+\.[0-9]+\.[0-9]+)["\']?', skill, re.MULTILINE)
        m_changelog = re.search(r"^##\s+([0-9]+\.[0-9]+\.[0-9]+)\b", changelog, re.MULTILINE)
        m_readme = re.search(r"^Version:\s*\*\*([0-9]+\.[0-9]+\.[0-9]+)\*\*", readme, re.MULTILINE)
        m_readme_vi = re.search(r"^Phiên bản:\s*\*\*([0-9]+\.[0-9]+\.[0-9]+)\*\*", readme_vi, re.MULTILINE)
        self.assertIsNotNone(m_skill)
        self.assertIsNotNone(m_changelog)
        self.assertIsNotNone(m_readme)
        self.assertIsNotNone(m_readme_vi)
        assert m_skill and m_changelog and m_readme and m_readme_vi
        versions = {
            "SKILL.md": m_skill.group(1),
            "CHANGELOG.md": m_changelog.group(1),
            "README.md": m_readme.group(1),
            "README.vi.md": m_readme_vi.group(1),
        }
        self.assertEqual(len(set(versions.values())), 1, f"version mismatch: {versions}")

    def test_sha256sums_match_files_on_disk(self) -> None:
        lines = [
            line.strip()
            for line in (ROOT / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertGreater(len(lines), 0)
        for line in lines:
            expected, rel = line.split(None, 1)
            rel_path = rel[2:] if rel.startswith("./") else rel
            target = ROOT / rel_path
            self.assertTrue(target.is_file(), f"SHA256SUMS references missing file: {rel_path}")
            actual = hashlib.sha256(target.read_bytes()).hexdigest()
            self.assertEqual(actual, expected, f"SHA256SUMS mismatch for {rel_path}")

    def test_no_private_absolute_paths_in_canonical_docs(self) -> None:
        for path in list(ROOT.glob("*.md")) + list((ROOT / "references").glob("*.md")):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("/Users/quanduong", text, str(path))
            self.assertNotIn("Documents/Github", text, str(path))


if __name__ == "__main__":
    unittest.main()
