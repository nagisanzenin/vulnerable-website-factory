#!/usr/bin/env python3
"""Regression check of the reference standard-tier application against its committed screenshots.

    check_reference_portal.py [--update-baseline]

Generates the reference lab (V04, easy, seed 7), runs the secure build and compares every screen with
tests/ui/baseline/northgate. This checks the application, not a challenge.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import build_challenge  # noqa: E402
import chassis  # noqa: E402
import new_lab  # noqa: E402

BASELINE = ROOT / "tests" / "ui" / "baseline" / "northgate"


def main(argv: list[str]) -> int:
    update = "--update-baseline" in argv
    if chassis.ensure() != 0:
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        lab = Path(tmp) / "northgate-reference"
        new_lab.generate(lab, "V04", "banking", "easy", tier="standard", seed=7)
        ok, out = build_challenge.run_portal(lab, variant="secure", baseline=None if update else BASELINE)
        print(out)
        if ok and update:
            shutil.rmtree(BASELINE, ignore_errors=True)
            shutil.copytree(lab / "artifacts" / "evidence" / "portal" / "secure" / "screenshots", BASELINE)
            print(f"baseline updated: {len(list(BASELINE.glob('*.png')))} screens")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
