#!/usr/bin/env python3
"""Build the single-file distribution bundle from the canonical skill files."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "dist" / "vulnerable-website-factory.full.md"

SECTIONS = [
    ("SKILL.md", "Main instructions"),
    ("references/01-operating-model.md", "Operating model"),
    ("references/02-threat-and-difficulty.md", "Threat coverage, variety, and difficulty"),
    ("references/03-app-quality-qa.md", "App quality and QA loop"),
    ("references/04-oracle-and-ground-truth.md", "Flags and ground-truth verification"),
    ("references/05-chains-and-novel-classes.md", "Chains and synthetic zero-day-like classes"),
    ("references/06-benchmark-and-retrospective.md", "Benchmarking and retrospective"),
    ("references/07-harness-portability.md", "Harness portability"),
    ("references/08-safety-and-isolation.md", "Safety and isolation"),
    ("references/09-source-traceability.md", "Source traceability"),
    ("references/10-platform-mode.md", "Platform mode"),
    ("references/11-deployment.md", "Local and internet-lab deployment"),
    ("references/12-app-design-craft.md", "App design craft and presentation quality"),
    ("references/13-standalone-lab.md", "Standalone single-container lab profile"),
    ("references/14-enterprise-profile.md", "Enterprise multi-tenant profile"),
    ("references/15-chassis-lab.md", "Chassis labs (fast path)"),
    ("references/16-banking-fidelity.md", "Banking fidelity reference"),
    ("references/17-ecommerce-fidelity.md", "Ecommerce fidelity reference"),
    ("references/18-healthcare-fidelity.md", "Healthcare fidelity reference"),
    ("references/19-module-registry.md", "Module registry"),
    ("references/20-shared-utilities.md", "Shared utilities"),
    ("references/21-business-modules.md", "Business modules"),
    ("references/22-composition-poc.md", "Composition proof of concept"),
    ("references/23-composition-generalizability.md", "Composition generalizability"),
    ("references/24-application-planning.md", "Application planning"),
    ("references/25-factory-integration.md", "Factory integration"),
    ("references/26-alpha-acceptance.md", "Alpha acceptance"),
    ("references/27-alpha-stabilization.md", "Alpha stabilization findings"),
    ("references/28-standard-tier.md", "Northgate standard tier"),
    ("references/29-composed-banking-verification.md", "Composed banking verification"),
]

TEMPLATE_FILES = [
    "templates/challenge-brief.md",
    "templates/campaign-brief.md",
    "templates/app-blueprint.md",
    "templates/vulnerability-card.md",
    "templates/chain-card.md",
    "templates/qa-review-report.md",
    "templates/retrospective-report.md",
    "templates/campaign-report.md",
    "templates/state.json",
    "templates/run-request.json",
    "templates/findings.json",
    "templates/run-record.json",
    "templates/adjudications.json",
    "templates/deployment-record.json",
    "templates/lab-card.md",
    "templates/lab-runbook.md",
]

DESIGN_KIT_FILES = [
    "assets/design-kit/README.md",
]

DESIGN_KIT_CODE = [
    ("assets/design-kit/css/tokens.css", "css"),
]

PROMPT_FILES = [
    "prompts/qa-reviewer.md",
    "prompts/scenario-reviewer.md",
    "prompts/solver-calibration.md",
]

SCHEMA_FILES = [
    "schemas/ground-truth.schema.json",
    "schemas/findings.schema.json",
    "schemas/qa-report.schema.json",
    "schemas/run-record.schema.json",
    "schemas/adjudications.schema.json",
    "schemas/deployment-record.schema.json",
    "schemas/module-registry.schema.json",
    "schemas/app-manifest.schema.json",
]

CATALOG_FILES = [
    "assets/modules/registry.json",
]


def _read(relative_path: str) -> str:
    return (ROOT / relative_path).read_text(encoding="utf-8").strip()


def _version() -> str:
    skill = _read("SKILL.md")
    match = re.search(r'^\s+version:\s*["\']?([^"\'\n]+)', skill, re.MULTILINE)
    return match.group(1).strip() if match else "unknown"


def build() -> str:
    parts: list[str] = []
    parts.append(
        "# Vulnerable Website Factory — single-file bundle\n\n"
        f"Version {_version()}. Generated from the canonical skill folder. Do not edit by hand; "
        "regenerate with `python3 scripts/build_bundle.py`.\n\n"
        "This file contains the main instructions, all references, templates, role cards and "
        "JSON Schemas for a harness that cannot load sibling files. When the harness supports "
        "Agent Skills, prefer `SKILL.md` and progressive disclosure. Paths referenced in the "
        "text correspond to the canonical folder; the matching content is reproduced in order "
        "below. Scripts are in `scripts/` in the canonical folder, and their behavior is "
        "described in the main instructions.\n"
    )

    for relative_path, label in SECTIONS:
        parts.append(f"\n\n---\n\n<!-- source: {relative_path} — {label} -->\n\n{_read(relative_path)}")
    for relative_path in TEMPLATE_FILES:
        parts.append(f"\n\n---\n\n<!-- source: {relative_path} -->\n\n{_read(relative_path)}")
    for relative_path in DESIGN_KIT_FILES:
        parts.append(f"\n\n---\n\n<!-- source: {relative_path} -->\n\n{_read(relative_path)}")
    for relative_path, language in DESIGN_KIT_CODE:
        parts.append(
            f"\n\n---\n\n<!-- source: {relative_path} -->\n\n"
            f"## {relative_path}\n\n```{language}\n{_read(relative_path)}\n```"
        )
    for relative_path in PROMPT_FILES:
        parts.append(f"\n\n---\n\n<!-- source: {relative_path} -->\n\n{_read(relative_path)}")
    for relative_path in SCHEMA_FILES:
        parts.append(
            f"\n\n---\n\n<!-- source: {relative_path} -->\n\n"
            f"## {relative_path}\n\n```json\n{_read(relative_path)}\n```"
        )
    for relative_path in CATALOG_FILES:
        parts.append(
            f"\n\n---\n\n<!-- source: {relative_path} -->\n\n"
            f"## {relative_path}\n\n```json\n{_read(relative_path)}\n```"
        )
    parts.append("\n")
    return "".join(parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit non-zero if the generated bundle differs from the checked-in file",
    )
    args = parser.parse_args(argv)
    rendered = build()
    if args.check:
        if not OUTPUT.exists() or OUTPUT.read_text(encoding="utf-8") != rendered:
            print("bundle is missing or stale; run scripts/build_bundle.py", file=sys.stderr)
            return 1
        print("bundle is up to date")
        return 0
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(rendered, encoding="utf-8")
    print(f"wrote {OUTPUT} ({len(rendered)} characters)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
