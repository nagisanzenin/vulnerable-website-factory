"""The verdict of the generic gate. The browser parts are replaced; nothing is launched."""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import check_generated  # noqa: E402


class VerdictTests(unittest.TestCase):
    def setUp(self):
        made = tempfile.TemporaryDirectory()
        self.addCleanup(made.cleanup)
        self.out = Path(made.name)

    def evaluate(self, functional=None, accessibility=None):
        return check_generated.evaluate(
            "http://127.0.0.1:3000", {}, self.out,
            functional=functional or (lambda *a: {"checks": 12, "failures": []}),
            accessibility=accessibility or (lambda *a: (6, [])))

    def test_a_clean_run_passes_with_counts_in_every_class(self):
        report = self.evaluate()
        self.assertTrue(report["passed"])
        self.assertEqual(report["results"]["functional"], {"checks": 12, "failed": []})
        self.assertEqual(report["results"]["accessibility"], {"checks": 6, "failed": []})
        self.assertEqual(report["results"]["visual"], {"checks": 0, "failed": []})

    def test_any_failure_in_either_class_fails(self):
        for kwargs in ({"functional": lambda *a: {"checks": 3, "failures": ["/cart responds"]}},
                       {"accessibility": lambda *a: (2, ["/ at 390px: label"])}):
            report = self.evaluate(**kwargs)
            self.assertFalse(report["passed"])
            self.assertEqual(len(report["failed"]), 1)

    def test_a_page_that_never_appears_is_a_failure_of_the_application(self):
        def stalls(*args):
            raise TimeoutError("waiting for #title")
        report = self.evaluate(functional=stalls)
        self.assertFalse(report["passed"])
        self.assertIn("waiting for #title", report["failed"][0])

    def test_a_fault_of_the_checker_is_not_a_verdict(self):
        def broken(*args):
            raise ImportError("no browser")
        with self.assertRaises(ImportError):
            self.evaluate(functional=broken)


class BrowserTests(unittest.TestCase):
    """A stand-in browser: the gate must launch the host's Chrome and create its own output folder."""

    def test_the_host_browser_is_used_and_the_report_folder_is_created(self):
        launched = []
        page = types.SimpleNamespace(close=lambda: None)
        chromium = types.SimpleNamespace(launch=lambda **kw: launched.append(kw) or page)

        class Driver:
            def __enter__(self):
                return types.SimpleNamespace(chromium=chromium)

            def __exit__(self, *exc):
                return False

        fake = types.ModuleType("playwright.sync_api")
        fake.sync_playwright = Driver
        report = {"passed": True, "checks": 1, "failed": [], "results": {}}
        with tempfile.TemporaryDirectory() as made, \
                mock.patch.dict(sys.modules, {"playwright": types.ModuleType("playwright"), "playwright.sync_api": fake}), \
                mock.patch.object(check_generated, "chrome_path", lambda: "/opt/chrome", create=True), \
                mock.patch.object(check_generated, "evaluate", lambda *a: report), \
                contextlib.redirect_stdout(io.StringIO()):
            spec = Path(made) / "spec.json"
            spec.write_text("{}", encoding="utf-8")
            out = Path(made) / "not" / "yet"
            self.assertEqual(check_generated.main(["http://127.0.0.1:1", str(out), "--spec", str(spec)]), 0)
            self.assertTrue((out / "portal.json").is_file())
        self.assertEqual(launched, [{"headless": True, "executable_path": "/opt/chrome"}])


if __name__ == "__main__":
    unittest.main()
