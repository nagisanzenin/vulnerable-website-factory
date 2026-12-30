#!/usr/bin/env python3
"""Browser gate for a generated (non-banking) application: the planned functional check and axe.

Takes the same arguments as check_portal.py and writes out/portal.json in the same shape, so the runner
treats both alike. It says nothing about vulnerabilities.

  scripts/check_generated.py <url> <out> --spec <spec.json> [--flag-file f] [--staff-file f] [--ui]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import check_planned  # noqa: E402
from check_fidelity import chrome_path  # noqa: E402

AXE = ROOT / "tests" / "ui" / "node_modules" / "axe-core" / "axe.min.js"
WIDTHS = (1280, 390)


def scan(url: str, spec: dict, out: Path) -> tuple[int, list[str]]:
    """Run axe on the public pages and, signed in, on every page in the navigation."""
    from playwright.sync_api import sync_playwright

    axe, scans, failed = AXE.read_text(encoding="utf-8"), 0, []
    base = url.rstrip("/")
    pages = [item["href"] for item in spec.get("navigation") or []]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, executable_path=chrome_path())
        for width in WIDTHS:
            page = browser.new_page(viewport={"width": width, "height": 844}, reduced_motion="reduce")

            def visit(path: str, page=page, width=width) -> None:
                nonlocal scans
                page.goto(base + path, wait_until="networkidle")
                page.evaluate(axe)  # injected over the debug protocol; the application's CSP stays on
                found = page.evaluate("async () => (await axe.run(document)).violations.map(v => v.id)")
                scans += 1
                if found:
                    failed.append(f"{path} at {width}px: {', '.join(found)}")

            for path in ("/", "/login", "/register"):
                visit(path)
            page.fill("#email", f"axe-{width}-{int(time.time())}@example.test")
            page.fill("#password", "fidelity-pass-1")
            page.fill("input[name=company]", "Scan Account")
            page.fill("input[name=name]", "Devon Ari")
            page.click("button[type=submit]")
            page.wait_for_url("**/dashboard")
            for path in pages:
                visit(path)
            page.close()
        browser.close()
    return scans, failed


def _application_fault(error: Exception) -> bool:
    """A page or element that never appears is the application's fault; anything else is ours."""
    return isinstance(error, TimeoutError) or type(error).__module__.startswith("playwright")


def evaluate(url: str, spec: dict, out: Path, *, functional=None, accessibility=None) -> dict:
    functional, accessibility = functional or check_planned.run, accessibility or scan
    results = {}
    for name, step in (("functional", functional), ("accessibility", accessibility)):
        try:
            found = step(url, spec, out)
            checks, failed = ((found["checks"], found["failures"]) if name == "functional" else found)
        except Exception as error:
            if not _application_fault(error):
                raise
            checks, failed = 1, [f"the check stopped: {str(error).splitlines()[0][:160]}"]
        results[name] = {"checks": checks, "failed": [f"{name}: {item}" for item in failed]}
    results["visual"] = {"checks": 0, "failed": []}
    failed = [item for result in results.values() for item in result["failed"]]
    return {"passed": not failed, "checks": sum(r["checks"] for r in results.values()), "failed": failed,
            "results": results}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("out", type=Path)
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--flag-file", type=Path)
    parser.add_argument("--staff-file", type=Path)
    parser.add_argument("--ui", action="store_true")
    args = parser.parse_args(argv)
    spec = json.loads(args.spec.read_text(encoding="utf-8"))
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:  # a host without a browser is an error, not a failed application
        playwright.chromium.launch(headless=True, executable_path=chrome_path()).close()
    report = evaluate(args.url, spec, args.out)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "portal.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"passed": report["passed"], "failed": report["failed"]}, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
