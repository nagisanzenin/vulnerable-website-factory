"""Tests for the lab chassis: image context, the lab generator and the dynamic verifier.

The Docker end-to-end test builds the chassis and a generated lab, so it runs only with
VWF_DOCKER_TESTS=1 (the CI "chassis" job sets it).
"""

from __future__ import annotations

import base64
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import chassis  # noqa: E402
import check_lab  # noqa: E402
import new_lab  # noqa: E402
import verify_lab  # noqa: E402

TAXONOMY = json.loads((ROOT / "coverage" / "taxonomy.json").read_text(encoding="utf-8"))
EXPECTED_GAPS = 2  # the vulnerable slot variant and the lab card's <FILL_...> fields


def finish_v04(lab: Path) -> None:
    """Do the agent's part for a generated V04 lab: vulnerable variant, exploit, lab card."""
    table = json.loads((lab / "artifacts" / "lab.json").read_text())["route"].strip("/").replace("-", "_")
    (lab / "src" / "slots" / "record-read.vulnerable.js").write_text(
        "'use strict';\n\nmodule.exports = (db, id) =>\n"
        f"  db.prepare('SELECT * FROM {table} WHERE id = ?').get(id);\n", encoding="utf-8")
    oracle = lab / "oracle" / "oracle.py"
    oracle.write_text(oracle.read_text().replace(
        '    raise NotImplementedError("write the exploit and control checks for this lab")',
        "    player = Client(base_url)\n"
        "    player.register()\n"
        '    status, _, body = player.request("GET", f"{ROUTE}/{RESERVED_ID}")\n'
        '    if expect == "vulnerable":\n'
        '        check("player reads the reserved record", status == 200 and flag in body)\n'
        "    else:\n"
        '        check("reserved record is hidden", status == 404 and not leaks(flag, body))'), encoding="utf-8")
    card = lab / "docs" / "lab-card.md"
    card.write_text(card.read_text().replace("<FILL_INTENDED_SOLUTION>", "Open record 1000 by number.")
                    .replace("<FILL_WHY_THIS_DIFFICULTY>", "One request."), encoding="utf-8")


class ChassisContextTests(unittest.TestCase):
    def test_context_has_runtime_and_kit_but_not_scaffold(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            chassis.stage_context(Path(tmp))
            files = {p.relative_to(tmp).as_posix() for p in Path(tmp).rglob("*") if p.is_file()}
        for rel in ("Dockerfile", "package.json", "package-lock.json", "lib/boot.sh", "lib/server.js",
                    "lib/auth.js", "bin/select-variant.js", "views/login.ejs", "kit/app.css",
                    "kit/tokens.css", "kit/favicon.svg"):
            self.assertIn(rel, files)
        for theme in ("finance", "commerce", "health", "saas", "civic"):
            self.assertIn(f"kit/themes/{theme}.css", files)
        self.assertFalse([f for f in files if f.startswith(("scaffold/", "node_modules/"))])
        self.assertIn("multer", (Path(ROOT / "assets" / "chassis" / "package.json").read_text()))

    def test_hash_is_stable_and_tracks_content(self) -> None:
        self.assertEqual(chassis.current_hash(), chassis.current_hash())
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            chassis.stage_context(Path(a))
            chassis.stage_context(Path(b))
            (Path(b) / "lib" / "server.js").write_text("changed", encoding="utf-8")
            self.assertNotEqual(chassis.context_hash(Path(a)), chassis.context_hash(Path(b)))

    def test_tag_uses_version_file(self) -> None:
        version = (ROOT / "assets" / "chassis" / "VERSION").read_text().strip()
        self.assertEqual(chassis.image_tag(), f"vwf-chassis:{version}")

    def test_installed_hash_reads_image_label(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "docker"
            fake.write_text("#!/bin/sh\necho abc123\n", encoding="utf-8")
            fake.chmod(0o755)
            with mock.patch.dict(os.environ, {"FACTORY_DOCKER": str(fake)}):
                self.assertEqual(chassis.installed_hash(), "abc123")

    def test_empty_factory_docker_falls_back_to_docker(self) -> None:
        with mock.patch.dict(os.environ, {"FACTORY_DOCKER": ""}):
            self.assertEqual(chassis._docker(), ["docker"])
        with mock.patch.dict(os.environ, {"FACTORY_DOCKER": "   "}):
            self.assertEqual(chassis._docker(), ["docker"])
        with mock.patch.dict(os.environ, {"FACTORY_DOCKER": "sudo docker"}):
            self.assertEqual(chassis._docker(), ["sudo", "docker"])

    def test_build_handles_missing_docker_cleanly(self) -> None:
        err = io.StringIO()
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"FACTORY_DOCKER": "/nonexistent/vwf-missing-docker"}), \
                redirect_stdout(out), redirect_stderr(err):
            rc = chassis.build()
        self.assertEqual(rc, 1)
        self.assertIn("docker build failed", err.getvalue())

    def test_status_distinguishes_unreachable_docker_from_not_built(self) -> None:
        buf = io.StringIO()
        with mock.patch.dict(os.environ, {"FACTORY_DOCKER": "/nonexistent/vwf-missing-docker"}), \
                redirect_stdout(buf):
            rc = chassis.status()
        self.assertEqual(rc, 1)
        self.assertIn("docker unreachable", buf.getvalue())

        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "docker"
            fake.write_text("#!/bin/sh\necho 'Error: No such image: vwf-chassis:1' >&2\nexit 1\n", encoding="utf-8")
            fake.chmod(0o755)
            buf2 = io.StringIO()
            with mock.patch.dict(os.environ, {"FACTORY_DOCKER": str(fake)}), redirect_stdout(buf2):
                rc2 = chassis.status()
            self.assertEqual(rc2, 1)
            self.assertIn("not built", buf2.getvalue())


class NewLabTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_profiles_cover_the_taxonomy(self) -> None:
        self.assertEqual(set(new_lab.INDUSTRIES), {i["id"] for i in TAXONOMY["industries"]})
        self.assertEqual(set(new_lab.CLASS_SLOTS), {c["id"] for c in TAXONOMY["classes"]})
        themes = {p.stem for p in (ROOT / "assets" / "design-kit" / "css" / "themes").glob("*.css")}
        for industry, prof in new_lab.INDUSTRIES.items():
            self.assertIn(prof["theme"], themes, industry)

    def test_every_combination_renders_and_only_the_agent_gaps_remain(self) -> None:
        for industry in new_lab.INDUSTRIES:
            for vuln_class in new_lab.CLASS_SLOTS:
                lab = self.tmp / f"{industry}-{vuln_class.lower()}"
                new_lab.generate(lab, vuln_class, industry, "medium")
                for path in lab.rglob("*"):
                    if path.is_file():
                        self.assertNotIn("{{", path.read_text(encoding="utf-8"), path)
                rep = check_lab.run(lab, "src/slots")
                self.assertEqual(len(rep.errors), EXPECTED_GAPS, (lab.name, rep.errors))
                self.assertTrue(any("nothing is declared vulnerable" in e for e in rep.errors))
                self.assertTrue(any("<FILL_" in e for e in rep.errors))

    def test_finished_lab_passes_the_static_gate(self) -> None:
        lab = self.tmp / "insurance-v04-easy"
        new_lab.generate(lab, "V04", "insurance", "easy")
        finish_v04(lab)
        rep = check_lab.run(lab, "src/slots")
        self.assertEqual(rep.errors, [])

    def test_metadata_and_dockerfile_point_at_the_chassis(self) -> None:
        lab = self.tmp / "banking-v01-hard"
        new_lab.generate(lab, "V01", "banking", "hard")
        meta = json.loads((lab / "artifacts" / "lab.json").read_text())
        self.assertEqual((meta["class"], meta["industry"], meta["slot"]), ("V01", "banking", "record.search"))
        self.assertEqual(meta["chassis_image"], chassis.image_tag())
        self.assertIn(f"ARG CHASSIS_IMAGE={chassis.image_tag()}", (lab / "Dockerfile").read_text())
        self.assertTrue(verify_lab.uses_chassis(lab))
        self.assertTrue(os.access(lab / "oracle" / "oracle.py", os.X_OK))

    def test_product_override_escaping_and_refusals(self) -> None:
        lab = self.tmp / "ecommerce-v02-easy"
        new_lab.generate(lab, "V02", "ecommerce", "easy", product="O'Brien Bank")
        app_js = (lab / "src" / "app.js").read_text(encoding="utf-8")
        readme = (lab / "README.md").read_text(encoding="utf-8")
        card = (lab / "docs" / "lab-card.md").read_text(encoding="utf-8")
        self.assertIn("product: 'O\\'Brien Bank'", app_js)
        self.assertIn("O\\'Brien Bank Internal", app_js)
        self.assertIn("O'Brien Bank", readme)
        self.assertNotIn("O\\'Brien Bank", readme)
        self.assertIn("O'Brien Bank", card)
        self.assertNotIn("O\\'Brien Bank", card)

        # Cookie falls back to slug when product has no ASCII alphanumerics.
        sym_lab = self.tmp / "sym-v02-easy"
        new_lab.generate(sym_lab, "V02", "ecommerce", "easy", product="---")
        self.assertIn("cookieName: 'symv02easy.sid'", (sym_lab / "src" / "app.js").read_text(encoding="utf-8"))

        with self.assertRaises(FileExistsError):
            new_lab.generate(lab, "V02", "ecommerce", "easy")
        new_lab.generate(lab, "V02", "ecommerce", "easy", force=True)
        with self.assertRaises(ValueError):
            new_lab.generate(self.tmp / "Bad_Name", "V02", "ecommerce", "easy")
        with self.assertRaises(ValueError):
            new_lab.generate(self.tmp / "x-v99", "V99", "ecommerce", "easy")
        with self.assertRaises(ValueError):
            new_lab.generate(self.tmp / "x-v04-expert", "V04", "insurance", "expert")
        for bad_product in ("", "   ", "Line1\nLine2", "Foo\rBar", "Foo\x00Bar", "Foo|Bar", "Foo*/Bar"):
            with self.assertRaises(ValueError, msg=repr(bad_product)):
                new_lab.generate(self.tmp / "bad-prod", "V02", "ecommerce", "easy", product=bad_product)

    def test_out_is_file_and_force_cleans_stale_slots(self) -> None:
        existing_file = self.tmp / "already-file"
        existing_file.write_text("not a dir", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            new_lab.generate(existing_file, "V04", "insurance", "easy", force=True)

        lab = self.tmp / "regen-lab"
        new_lab.generate(lab, "V04", "insurance", "easy")
        (lab / "src" / "slots" / "record-read.vulnerable.js").write_text("module.exports = () => null;\n", encoding="utf-8")
        new_lab.generate(lab, "V01", "insurance", "easy", force=True)
        slots = sorted(p.name for p in (lab / "src" / "slots").iterdir())
        self.assertEqual(slots, ["record-search.secure.js"])
        stub = (lab / "src" / "slots" / "record-search.secure.js").read_text(encoding="utf-8")
        self.assertNotIn("sibling variant", stub)

    def test_v10_decoy_is_placeholder_while_other_classes_get_status_decoy(self) -> None:
        lab_v10 = self.tmp / "banking-v10-medium"
        new_lab.generate(lab_v10, "V10", "banking", "medium")
        self.assertIn("<FILL_DECOY_ENDPOINT_AND_EXPECTED_RESPONSE>", (lab_v10 / "docs" / "lab-card.md").read_text())

        lab_v04 = self.tmp / "banking-v04-medium"
        new_lab.generate(lab_v04, "V04", "banking", "medium")
        card = (lab_v04 / "docs" / "lab-card.md").read_text()
        self.assertNotIn("<FILL_DECOY_ENDPOINT_AND_EXPECTED_RESPONSE>", card)
        self.assertIn("POST /statements/{id}/status", card)

    def test_agent_prompt_includes_local_only_upload_and_v06_rules(self) -> None:
        for cls_id in ("V05", "V07", "V09"):
            lab = self.tmp / f"healthcare-{cls_id.lower()}-hard"
            new_lab.generate(lab, cls_id, "healthcare", "hard")
            prompt = new_lab.agent_prompt(lab)
            self.assertIn("can escape a weak sandbox: keep it strictly local", prompt, cls_id)
            if cls_id == "V09":
                self.assertIn("Content-Disposition: attachment", prompt)
                for needle in ("attachment-upload.vulnerable.js", "slots.attachmentUpload", "exploit()",
                               "<FILL_...>", "check_lab.py", "verify_lab.py", "15-chassis-lab.md",
                               str(lab.resolve())):
                    self.assertIn(needle, prompt)
            self.assertNotIn("{{", prompt)

        lab_v06 = self.tmp / "logistics-v06-medium"
        new_lab.generate(lab_v06, "V06", "logistics", "medium")
        prompt_v06 = new_lab.agent_prompt(lab_v06)
        self.assertIn("outside /lab/public", prompt_v06)
        self.assertIn("/proc", prompt_v06)
        self.assertNotIn("can escape a weak sandbox", prompt_v06)

    def test_cli_reports_what_is_left(self) -> None:
        out = subprocess.run([sys.executable, str(ROOT / "scripts" / "new_lab.py"), "--class", "V06",
                              "--industry", "logistics", "--difficulty", "medium", "--out", str(self.tmp / "lg-v06")],
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("document-download.vulnerable.js", out.stdout)
        again = subprocess.run([sys.executable, str(ROOT / "scripts" / "new_lab.py"), "--class", "V06",
                                "--industry", "logistics", "--difficulty", "medium", "--out", str(self.tmp / "lg-v06")],
                               capture_output=True, text=True)
        self.assertEqual(again.returncode, 2)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class SelectVariantTests(unittest.TestCase):
    SCRIPT = ROOT / "assets" / "chassis" / "bin" / "select-variant.js"

    def test_keeps_one_variant_under_the_slot_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            slots = Path(tmp)
            for name in ("record-read.secure.js", "record-read.vulnerable.js", "export.secure.js"):
                (slots / name).write_text(f"module.exports = '{name}';\n", encoding="utf-8")
            res = subprocess.run(["node", str(self.SCRIPT), str(slots), "vulnerable"], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(sorted(p.name for p in slots.iterdir()), ["export.js", "record-read.js"])
            self.assertIn("record-read.vulnerable.js", (slots / "record-read.js").read_text())
            self.assertIn("export.secure.js", (slots / "export.js").read_text())

    def test_accepts_underscore_slot_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            slots = Path(tmp)
            for name in ("record_read.secure.js", "record_read.vulnerable.js"):
                (slots / name).write_text(f"module.exports = '{name}';\n", encoding="utf-8")
            res = subprocess.run(["node", str(self.SCRIPT), str(slots), "vulnerable"], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(sorted(p.name for p in slots.iterdir()), ["record_read.js"])
            self.assertIn("record_read.vulnerable.js", (slots / "record_read.js").read_text())

    def test_fail_closed_on_missing_empty_and_unrecognized_entries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "no-such-dir"
            res_missing = subprocess.run(["node", str(self.SCRIPT), str(missing), "vulnerable"],
                                         capture_output=True, text=True)
            self.assertNotEqual(res_missing.returncode, 0)

            empty = Path(tmp) / "empty"
            empty.mkdir()
            res_empty = subprocess.run(["node", str(self.SCRIPT), str(empty), "vulnerable"],
                                       capture_output=True, text=True)
            self.assertNotEqual(res_empty.returncode, 0)

            bad_ext = Path(tmp) / "bad-ext"
            bad_ext.mkdir()
            (bad_ext / "record-read.secure.js").write_text("module.exports = 1;\n", encoding="utf-8")
            (bad_ext / "record-read.vulnerable.cjs").write_text("module.exports = 2;\n", encoding="utf-8")
            res_ext = subprocess.run(["node", str(self.SCRIPT), str(bad_ext), "vulnerable"],
                                     capture_output=True, text=True)
            self.assertNotEqual(res_ext.returncode, 0)

            with_subdir = Path(tmp) / "with-subdir"
            with_subdir.mkdir()
            (with_subdir / "record-read.secure.js").write_text("module.exports = 1;\n", encoding="utf-8")
            (with_subdir / "record-read.vulnerable.js").write_text("module.exports = 2;\n", encoding="utf-8")
            (with_subdir / "nested").mkdir()
            res_sub = subprocess.run(["node", str(self.SCRIPT), str(with_subdir), "vulnerable"],
                                     capture_output=True, text=True)
            self.assertNotEqual(res_sub.returncode, 0)


class VerifyLabTests(unittest.TestCase):
    def test_port_publish_errors_are_recognised(self) -> None:
        self.assertTrue(verify_lab.port_publish_failed(
            "ports are not available: exposing port TCP 127.0.0.1:53683 -> 127.0.0.1:0: "
            "/forwards/expose returned unexpected status: 500"))
        self.assertTrue(verify_lab.port_publish_failed("Bind for 127.0.0.1:3000 failed: port is already allocated"))
        self.assertFalse(verify_lab.port_publish_failed("Error: No such image: missing"))

    def test_lab_without_oracle_is_a_usage_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
            result = verify_lab.verify(Path(tmp))
            self.assertFalse(result["passed"])
            self.assertIn("oracle", result["error"])
            self.assertEqual(verify_lab.main([tmp, "--no-evidence"]), 2)

    def test_uses_chassis_ignores_comments_and_non_from_lines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lab = Path(tmp)
            (lab / "Dockerfile").write_text("# FROM vwf-chassis:1\nFROM node:22\nRUN echo vwf-chassis\n",
                                            encoding="utf-8")
            self.assertFalse(verify_lab.uses_chassis(lab))

            (lab / "Dockerfile").write_text("ARG CHASSIS_IMAGE=vwf-chassis:1\nFROM node:22\n", encoding="utf-8")
            self.assertFalse(verify_lab.uses_chassis(lab))

            (lab / "Dockerfile").write_text("ARG CHASSIS_IMAGE=vwf-chassis:1\nFROM ${CHASSIS_IMAGE}\n",
                                            encoding="utf-8")
            self.assertTrue(verify_lab.uses_chassis(lab))

            (lab / "Dockerfile").write_bytes(b"# \xff\xfe invalid utf8\nFROM vwf-chassis:1\n")
            self.assertTrue(verify_lab.uses_chassis(lab))

    def test_empty_factory_docker_defaults_to_docker(self) -> None:
        with mock.patch.dict(os.environ, {"FACTORY_DOCKER": ""}):
            self.assertEqual(verify_lab._docker(), ["docker"])

    def _make_fake_lab(self, root: Path) -> Path:
        lab = root / "sample-lab"
        (lab / "oracle").mkdir(parents=True)
        (lab / "Dockerfile").write_text("FROM node:22\n", encoding="utf-8")
        (lab / "oracle" / "oracle.py").write_text("#!/usr/bin/env python3\n", encoding="utf-8")
        return lab

    def test_verify_unique_names_and_port_retry_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lab = self._make_fake_lab(Path(tmp))
            seen_images: list[str] = []
            seen_names: list[str] = []
            rm_names: list[str] = []
            rmi_images: list[str] = []

            def fake_run(cmd, **kw):
                if cmd[0] == "docker" and cmd[1] == "build":
                    seen_images.append(cmd[cmd.index("-t") + 1])
                    return subprocess.CompletedProcess(cmd, 0, "ok\n", "")
                if cmd[0] == "docker" and cmd[1] == "run":
                    seen_names.append(cmd[cmd.index("--name") + 1])
                    return subprocess.CompletedProcess(cmd, 125, "", "ports are not available")
                if cmd[0] == "docker" and cmd[1] == "rm":
                    rm_names.append(cmd[-1])
                    return subprocess.CompletedProcess(cmd, 0, "", "")
                if cmd[0] == "docker" and cmd[1] == "rmi":
                    rmi_images.append(cmd[-1])
                    return subprocess.CompletedProcess(cmd, 0, "", "")
                return subprocess.CompletedProcess(cmd, 0, "", "")

            with mock.patch.dict(os.environ, {"FACTORY_DOCKER": "docker"}), \
                    mock.patch.object(verify_lab, "_run", side_effect=fake_run):
                r1 = verify_lab.verify(lab)
                r2 = verify_lab.verify(lab)

            self.assertIn("docker run (vulnerable) failed", r1["error"])
            self.assertIn("docker run (vulnerable) failed", r2["error"])
            # Each run gets a unique 8-hex suffix; 5th retry failure still cleans up container + images.
            self.assertEqual(len(seen_images), 4)
            self.assertRegex(seen_images[0], r"^vwf-verify-sample-lab-[0-9a-f]{8}:vulnerable$")
            self.assertNotEqual(seen_images[0], seen_images[2])
            self.assertEqual(len(seen_names), 10)  # 5 retries x 2 runs
            for name in set(seen_names):
                self.assertIn(name, rm_names)
            for img in seen_images:
                self.assertIn(img, rmi_images)

    def test_verify_handles_oracle_timeout_non_utf8_and_logs_rc(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lab = self._make_fake_lab(Path(tmp))
            oracle_calls = 0

            def fake_run(cmd, **kw):
                nonlocal oracle_calls
                if cmd[0] == "docker":
                    if cmd[1] == "logs":
                        # First pass: logs command fails (rc=1); second pass: clean logs with replacement char.
                        if oracle_calls == 1:
                            return subprocess.CompletedProcess(cmd, 1, "", "logs failed")
                        return subprocess.CompletedProcess(cmd, 0, "ok \ufffd\n", "")
                    return subprocess.CompletedProcess(cmd, 0, "ok\n", "")
                oracle_calls += 1
                if oracle_calls == 1:
                    raise subprocess.TimeoutExpired(cmd, 300, output=b"partial \xff\xfe", stderr=b"")
                return subprocess.CompletedProcess(cmd, 1, "", "Traceback: exploded\n")

            buf = io.StringIO()
            with mock.patch.dict(os.environ, {"FACTORY_DOCKER": "docker"}), \
                    mock.patch.object(verify_lab, "_run", side_effect=fake_run), \
                    mock.patch.object(verify_lab, "_wait_healthy", return_value=True), \
                    redirect_stdout(buf):
                res = verify_lab.verify(lab)

            self.assertNotIn("error", res)
            self.assertFalse(res["passed"])
            self.assertEqual(res["passes"]["vulnerable"]["failed_checks"], ["oracle timed out"])
            self.assertFalse(res["passes"]["vulnerable"]["logs_flag_free"])
            self.assertFalse(res["passes"]["secure"]["oracle_passed"])
            self.assertEqual(res["passes"]["secure"]["failed_checks"], ["Traceback: exploded"])
            self.assertTrue(res["passes"]["secure"]["logs_flag_free"])

    def test_verify_detects_and_redacts_encoded_flag_leaks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lab = self._make_fake_lab(Path(tmp))
            fixed_token = "ABCDEFGHIJKLMNOPQRSTUVWX"
            fixed_flag = f"FLAG{{{fixed_token}}}"
            b64_flag = base64.b64encode(fixed_flag.encode()).decode()
            hex_flag = fixed_flag.encode().hex()
            url_flag = urllib.parse.quote(fixed_flag, safe="")
            log_call = 0

            def fake_run(cmd, **kw):
                nonlocal log_call
                if cmd[0] == "docker":
                    if cmd[1] == "logs":
                        log_call += 1
                        if log_call == 1:
                            return subprocess.CompletedProcess(cmd, 0, f"leaked inner {fixed_token}\n", "")
                        return subprocess.CompletedProcess(cmd, 0, f"leaked b64 {b64_flag}\n", "")
                    return subprocess.CompletedProcess(cmd, 0, "ok\n", "")
                return subprocess.CompletedProcess(
                    cmd, 0, f"saw {fixed_flag} {fixed_token} {url_flag} {b64_flag} {hex_flag}\n", ""
                )

            buf = io.StringIO()
            with mock.patch.dict(os.environ, {"FACTORY_DOCKER": "docker"}), \
                    mock.patch.object(verify_lab.secrets, "token_urlsafe", return_value=fixed_token), \
                    mock.patch.object(verify_lab, "_run", side_effect=fake_run), \
                    mock.patch.object(verify_lab, "_wait_healthy", return_value=True), \
                    redirect_stdout(buf):
                res = verify_lab.verify(lab)

            printed = buf.getvalue()
            for leaked in (fixed_flag, fixed_token, url_flag, b64_flag, hex_flag):
                self.assertNotIn(leaked, printed)
            self.assertFalse(res["passes"]["vulnerable"]["logs_flag_free"])
            self.assertFalse(res["passes"]["secure"]["logs_flag_free"])
            self.assertFalse(res["passed"])


@unittest.skipUnless(os.environ.get("VWF_DOCKER_TESTS") == "1", "set VWF_DOCKER_TESTS=1 to run Docker tests")
class ChassisDockerEndToEnd(unittest.TestCase):
    def test_generated_lab_verifies_both_ways(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lab = Path(tmp) / "insurance-v04-easy"
            new_lab.generate(lab, "V04", "insurance", "easy")
            unfinished = verify_lab.verify(lab)
            self.assertFalse(unfinished["passed"])
            finish_v04(lab)
            rep = check_lab.run(lab, "src/slots")
            self.assertEqual(rep.errors, [])
            result = verify_lab.verify(lab)
            self.assertNotIn("error", result)
            self.assertTrue(result["passed"], result)
            for variant in ("vulnerable", "secure"):
                self.assertTrue(result["passes"][variant]["logs_flag_free"])
            docker = verify_lab._docker()
            ps = subprocess.run(
                [*docker, "ps", "-a", "--filter", "name=vwf-verify-insurance-v04-easy-", "--format", "{{.Names}}"],
                capture_output=True, text=True, check=True,
            )
            self.assertEqual(ps.stdout.strip(), "")
            imgs = subprocess.run(
                [*docker, "images", "--format", "{{.Repository}}:{{.Tag}}", "vwf-verify-insurance-v04-easy-*"],
                capture_output=True, text=True, check=True,
            )
            self.assertEqual(imgs.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
