"""Tests for the local control-panel helpers and HTTP server (scripts/factory_web.py)."""

from __future__ import annotations

import http.client
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import factory_setup as fs  # noqa: E402
import factory_web as fw  # noqa: E402


class PayloadTest(unittest.TestCase):
    def test_options_has_all_axes(self) -> None:
        o = fw.options_payload()
        self.assertEqual(len(o["industries"]), 10)
        self.assertEqual(len(o["classes"]), 10)
        self.assertEqual(len(o["difficulties"]), 4)

    def test_plan_returns_selection_prompt_and_local_only(self) -> None:
        p = fw.plan_payload(vuln_class="V05", difficulty="easy")
        sel = p["selection"]
        self.assertEqual(sel["difficulty"], "easy")
        self.assertEqual(sel["class"], "V05")
        self.assertTrue(p["local_only"])
        self.assertGreater(len(p["prompt"]), 100)

        p2 = fw.plan_payload(vuln_class="V01", difficulty="easy")
        self.assertFalse(p2["local_only"])
        p3 = fw.plan_payload(vuln_class="V09", difficulty="easy")
        self.assertTrue(p3["local_only"])

    def test_coverage_totals_and_counted_labs(self) -> None:
        c = fw.coverage_payload()
        self.assertEqual(c["total_cells"], 10 * 10 * 4)
        self.assertEqual(c["total_labs"], len(c["labs"]))
        self.assertEqual(set(c["per_class"]), {f"V0{i}" if i < 10 else "V10" for i in range(1, 11)})

    def test_coverage_excludes_retired_labs(self) -> None:
        fake_reg = {
            "labs": [
                {"id": "a", "class": "V01", "industry": "banking", "difficulty": "easy", "status": "built"},
                {"id": "b", "class": "V02", "industry": "banking", "difficulty": "easy", "status": "in_progress"},
                {"id": "c", "class": "V03", "industry": "banking", "difficulty": "easy", "status": "retired"},
            ]
        }
        with mock.patch.object(fw, "_registry", return_value=fake_reg):
            cov = fw.coverage_payload()
        self.assertEqual(cov["total_labs"], 2)
        self.assertEqual(cov["per_class"]["V03"], 0)

    def test_page_has_no_innerhtml_and_has_csrf_meta(self) -> None:
        html = fw.render_page()
        self.assertNotIn("innerHTML", html)
        self.assertIn(f'<meta name="factory-csrf" content="{fw.CSRF_TOKEN}">', html)


class AgentStatusTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._saved_env_file = fs.ENV_FILE
        fs.ENV_FILE = Path(self._tmp.name) / ".factory" / "agent.env"
        self._cmd = os.environ.pop("FACTORY_AGENT_CMD", None)
        self._pid = os.environ.pop("FACTORY_AGENT_PROVIDER", None)

    def tearDown(self) -> None:
        fs.ENV_FILE = self._saved_env_file
        self._tmp.cleanup()
        for key, val in (("FACTORY_AGENT_CMD", self._cmd), ("FACTORY_AGENT_PROVIDER", self._pid)):
            if val is not None:
                os.environ[key] = val
            else:
                os.environ.pop(key, None)

    def test_disconnected_when_no_command(self) -> None:
        st = fw.agent_status()
        self.assertFalse(st["connected"])
        self.assertIn("factory_setup.py", st["setup_cmd"])

    def test_connected_reports_provider_label(self) -> None:
        os.environ["FACTORY_AGENT_CMD"] = "codex exec --full-auto x"
        os.environ["FACTORY_AGENT_PROVIDER"] = "codex"
        st = fw.agent_status()
        self.assertTrue(st["connected"])
        self.assertEqual(st["provider"], "codex")
        self.assertIn("Codex", st["label"])


class JobSnapshotTest(unittest.TestCase):
    def test_fresh_job_snapshot_fields(self) -> None:
        job = fw.Job(["true"])  # not started: no subprocess, no network
        snap = job.snapshot(0)
        self.assertEqual(snap["status"], "running")
        self.assertIsNone(snap["url"])
        self.assertFalse(snap["ready"])
        self.assertFalse(snap["probe_done"])
        self.assertEqual(snap["lines"], [])
        self.assertEqual(snap["stamps"], [])
        self.assertIn("elapsed", snap)

    def test_activity_lines_carry_timestamps(self) -> None:
        job = fw.Job(["true"])
        before = time.time()
        with job._lock:
            job._append("selected: V01")
        snap = job.snapshot(0)
        self.assertEqual(snap["lines"], ["selected: V01"])
        self.assertEqual(len(snap["stamps"]), 1)
        self.assertGreaterEqual(snap["stamps"][0], before)
        self.assertLessEqual(snap["stamps"][0], time.time())
        self.assertGreaterEqual(snap["elapsed"], 0)

    def test_nonzero_exit_marks_error_even_with_url(self) -> None:
        script = (
            'import sys; '
            'print("== run-lab =="); '
            'print("  public : https://demo-box.trycloudflare.com"); '
            'sys.exit(1)'
        )
        job = fw.Job([sys.executable, "-c", script])
        with mock.patch.object(fw.Job, "_probe", lambda self: None):
            job._run()
        self.assertEqual(job.status, "error")

    def test_probe_aborts_immediately_when_stopped(self) -> None:
        job = fw.Job(["true"])
        job.url = "https://unreachable.invalid"
        job.status = "stopped"
        job._stop_event.set()
        t0 = time.monotonic()
        job._probe()
        self.assertLess(time.monotonic() - t0, 1.0)
        self.assertFalse(job.ready)

    def test_probe_does_not_follow_redirects(self) -> None:
        hits: list[str] = []

        class RedirectHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                hits.append(self.path)
                if self.path == "/healthz":
                    self.send_response(302)
                    self.send_header("Location", "/secret-internal")
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.end_headers()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            port = srv.server_address[1]
            opener = fw._no_redirect_opener()
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                opener.open(f"http://127.0.0.1:{port}/healthz", timeout=3)
            self.assertEqual(ctx.exception.code, 302)
            ctx.exception.close()
            self.assertEqual(hits, ["/healthz"])
        finally:
            srv.shutdown()
            srv.server_close()


class TokenTest(unittest.TestCase):
    def test_no_token_configured_is_open(self) -> None:
        self.assertTrue(fw.check_token(None))
        self.assertTrue(fw.check_token(""))

    def test_token_required_and_matched(self) -> None:
        self.assertFalse(fw.check_token("s3cret"))
        self.assertFalse(fw.check_token("s3cret", header="wrong"))
        self.assertTrue(fw.check_token("s3cret", header="s3cret"))
        self.assertTrue(fw.check_token("s3cret", query="s3cret"))
        self.assertTrue(fw.check_token("s3cret", cookie_header="a=1; ftoken=s3cret; b=2"))
        self.assertTrue(fw.check_token("s3cret", auth_header="Bearer s3cret"))

    def test_token_from_cookie_mismatch(self) -> None:
        self.assertFalse(fw.check_token("s3cret", cookie_header="ftoken=nope"))

    def test_non_ascii_token_returns_false_not_typeerror(self) -> None:
        self.assertFalse(fw.check_token("s3cret", header="töken-🔒"))
        self.assertFalse(fw.check_token("s3cret", query="日本語"))
        self.assertTrue(fw.check_token("töken-🔒", header="töken-🔒"))


class TeardownTest(unittest.TestCase):
    def test_parse_deploy_meta_single(self) -> None:
        lines = ["== run-lab ==", "  lab dir   : runs/tideport-sqli",
                 "  mode      : single container", "  name      : tideport-sqli"]
        name, lab_dir, compose = fw.parse_deploy_meta(lines)
        self.assertEqual(name, "tideport-sqli")
        self.assertEqual(lab_dir, "runs/tideport-sqli")
        self.assertFalse(compose)

    def test_parse_deploy_meta_compose(self) -> None:
        lines = ["== run-lab ==", "  lab dir   : assets/enterprise-base",
                 "  mode      : compose (compose.yaml)", "  name      : enterprise-base"]
        name, lab_dir, compose = fw.parse_deploy_meta(lines)
        self.assertEqual(name, "enterprise-base")
        self.assertTrue(compose)

    def test_parse_deploy_meta_anchored_to_run_lab_section(self) -> None:
        lines = [
            "agent stdout: name : spoofed-before",
            "agent stdout: lab dir : /etc",
            "== run-lab ==",
            "  lab dir   : runs/real-lab",
            "  mode      : single container",
            "  name      : real-lab",
            "",
            "  name      : spoofed-after-blank",
            "  lab dir   : /tmp/evil",
        ]
        name, lab_dir, compose = fw.parse_deploy_meta(lines)
        self.assertEqual(name, "real-lab")
        self.assertEqual(lab_dir, "runs/real-lab")
        self.assertFalse(compose)

    def test_parse_deploy_meta_rejects_invalid_container_name(self) -> None:
        lines = [
            "== run-lab ==",
            "  lab dir   : runs/x",
            "  mode      : single container",
            "  name      : --all",
        ]
        name, _, _ = fw.parse_deploy_meta(lines)
        self.assertIsNone(name)

    def test_stop_tears_down_and_marks_stopped(self) -> None:
        job = fw.Job(["true"])
        job.lines = ["== run-lab ==", "  mode      : single container", "  name      : demo-lab"]
        called: list[list[str]] = []

        def fake_run(cmd, **kwargs):
            called.append(cmd)
            return mock.Mock(returncode=0)

        with mock.patch.object(fw.subprocess, "run", side_effect=fake_run):
            job.stop()
        self.assertEqual(job.status, "stopped")
        self.assertIn("lab stopped and torn down", job.lines)
        self.assertTrue(any(c[-2:] == ["--", "demo-lab"] for c in called), called)

    def test_stop_skips_compose_outside_root(self) -> None:
        job = fw.Job(["true"])
        job.lines = [
            "== run-lab ==",
            "  lab dir   : /tmp",
            "  mode      : compose (compose.yaml)",
            "  name      : outside-lab",
        ]
        with mock.patch.object(fw.subprocess, "run") as mock_run:
            job.stop()
        mock_run.assert_not_called()
        self.assertTrue(any("outside factory root" in line for line in job.lines))

    def test_stop_before_deploy_logs_build_cancelled(self) -> None:
        job = fw.Job(["true"])
        job.stop()
        self.assertEqual(job.status, "stopped")
        self.assertIn("build cancelled", job.lines)
        self.assertNotIn("lab stopped and torn down", job.lines)

    def test_stop_is_idempotent(self) -> None:
        job = fw.Job(["true"])
        job.status = "stopped"
        job.stop()  # must not raise
        self.assertEqual(job.status, "stopped")


class BuildCmdTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._saved_env_file = fs.ENV_FILE
        fs.ENV_FILE = Path(self._tmp.name) / ".factory" / "agent.env"
        self._saved = os.environ.pop("FACTORY_AGENT_CMD", None)

    def tearDown(self) -> None:
        fs.ENV_FILE = self._saved_env_file
        self._tmp.cleanup()
        if self._saved is not None:
            os.environ["FACTORY_AGENT_CMD"] = self._saved
        else:
            os.environ.pop("FACTORY_AGENT_CMD", None)

    def test_dry_run_has_no_agent_or_deploy(self) -> None:
        cmd = fw.build_cmd({"difficulty": "easy", "dry_run": True})
        self.assertIn("--difficulty", cmd)
        self.assertIn("--dry-run", cmd)
        self.assertNotIn("--agent-cmd", cmd)
        self.assertNotIn("--deploy", cmd)

    def test_real_build_without_agent_raises(self) -> None:
        with self.assertRaises(ValueError):
            fw.build_cmd({"difficulty": "easy"})

    def test_real_build_dynamically_reads_agent_env(self) -> None:
        fs.write_agent_env({"FACTORY_AGENT_PROVIDER": "custom", "FACTORY_AGENT_CMD": "dynamic-agent {prompt_file}"})
        cmd = fw.build_cmd({"difficulty": "easy"})
        self.assertIn("--agent-cmd", cmd)
        self.assertIn("dynamic-agent {prompt_file}", cmd)

    def test_real_build_with_agent(self) -> None:
        os.environ["FACTORY_AGENT_CMD"] = "my-agent --file {prompt_file}"
        cmd = fw.build_cmd({"industry": "banking", "deploy": True, "protocol": "http2"})
        self.assertIn("--agent-cmd", cmd)
        self.assertIn("my-agent --file {prompt_file}", cmd)
        self.assertIn("--industry", cmd)
        self.assertIn("banking", cmd)
        self.assertIn("--register", cmd)
        self.assertIn("--deploy", cmd)
        self.assertIn("--protocol", cmd)
        self.assertIn("http2", cmd)

    def test_invalid_protocol_raises(self) -> None:
        os.environ["FACTORY_AGENT_CMD"] = "my-agent"
        with self.assertRaises(ValueError):
            fw.build_cmd({"protocol": "tcp"})

    def test_fast_path_is_default_and_can_be_turned_off(self) -> None:
        os.environ["FACTORY_AGENT_CMD"] = "my-agent"
        self.assertNotIn("--no-chassis", fw.build_cmd({"difficulty": "easy"}))
        self.assertIn("--no-chassis", fw.build_cmd({"difficulty": "easy", "chassis": False}))
        self.assertNotIn("--no-chassis", fw.build_cmd({"difficulty": "easy", "chassis": True, "dry_run": True}))
        with self.assertRaises(ValueError):
            fw.build_cmd({"difficulty": "easy", "chassis": "false", "dry_run": True})

    def test_no_deploy_and_no_register(self) -> None:
        os.environ["FACTORY_AGENT_CMD"] = "my-agent"
        cmd = fw.build_cmd({"difficulty": "easy", "deploy": False, "register": False})
        self.assertNotIn("--deploy", cmd)
        self.assertNotIn("--register", cmd)


class MainAuthGuardTest(unittest.TestCase):
    def test_refuses_non_loopback_without_token(self) -> None:
        saved = os.environ.pop("FACTORY_WEB_TOKEN", None)
        try:
            rc = fw.main(["--host", "0.0.0.0", "--port", "0"])
            self.assertNotEqual(rc, 0)
        finally:
            if saved is not None:
                os.environ["FACTORY_WEB_TOKEN"] = saved

    def test_refuses_unsafe_token_chars(self) -> None:
        saved = os.environ.get("FACTORY_WEB_TOKEN")
        os.environ["FACTORY_WEB_TOKEN"] = "bad;token"
        try:
            rc = fw.main(["--host", "127.0.0.1", "--port", "0"])
            self.assertNotEqual(rc, 0)
        finally:
            if saved is None:
                os.environ.pop("FACTORY_WEB_TOKEN", None)
            else:
                os.environ["FACTORY_WEB_TOKEN"] = saved


class HttpSecurityTest(unittest.TestCase):
    def setUp(self) -> None:
        self._saved_token = os.environ.pop("FACTORY_WEB_TOKEN", None)
        self._saved_agent = os.environ.pop("FACTORY_AGENT_CMD", None)
        self._tmp = tempfile.TemporaryDirectory()
        self._saved_env_file = fs.ENV_FILE
        fs.ENV_FILE = Path(self._tmp.name) / ".factory" / "agent.env"
        with fw.JOBS_LOCK:
            fw.JOBS.clear()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), fw.Handler)
        self.srv.bound_host = "127.0.0.1"  # type: ignore[attr-defined]
        self.srv.secure_cookie = False  # type: ignore[attr-defined]
        self.port = self.srv.server_address[1]
        self._thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        fw._stop_all_jobs()
        with fw.JOBS_LOCK:
            fw.JOBS.clear()
        self.srv.shutdown()
        self.srv.server_close()
        fs.ENV_FILE = self._saved_env_file
        self._tmp.cleanup()
        for k, v in (("FACTORY_WEB_TOKEN", self._saved_token), ("FACTORY_AGENT_CMD", self._saved_agent)):
            if v is not None:
                os.environ[k] = v
            else:
                os.environ.pop(k, None)

    def _request(self, method: str, path: str, *, body: bytes | None = None, headers: dict[str, str] | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        hdrs = {"Host": f"127.0.0.1:{self.port}"}
        if headers:
            hdrs.update(headers)
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        resp_headers = dict(resp.getheaders())
        conn.close()
        return resp.status, resp_headers, data

    def test_host_header_rebinding_blocked(self) -> None:
        status, _, _ = self._request("GET", "/api/status", headers={"Host": "evil.example:8099"})
        self.assertEqual(status, 403)
        status_ok, hdrs, _ = self._request("GET", "/api/status", headers={"Host": f"localhost:{self.port}"})
        self.assertEqual(status_ok, 200)
        self.assertEqual(hdrs.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(hdrs.get("X-Frame-Options"), "DENY")
        self.assertEqual(hdrs.get("Referrer-Policy"), "no-referrer")
        self.assertEqual(hdrs.get("Cache-Control"), "no-store")
        self.assertIn("default-src", hdrs.get("Content-Security-Policy", ""))

    def test_post_requires_json_csrf_and_same_origin(self) -> None:
        # Wrong Content-Type -> 415
        st, _, _ = self._request(
            "POST", "/api/build", body=b"{}",
            headers={"Content-Type": "text/plain", "X-Factory-CSRF": fw.CSRF_TOKEN},
        )
        self.assertEqual(st, 415)

        # Missing CSRF -> 403
        st, _, _ = self._request(
            "POST", "/api/build", body=b'{"dry_run":true}',
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(st, 403)

        # Cross-site Sec-Fetch-Site -> 403
        st, _, _ = self._request(
            "POST", "/api/build", body=b'{"dry_run":true}',
            headers={
                "Content-Type": "application/json",
                "X-Factory-CSRF": fw.CSRF_TOKEN,
                "Sec-Fetch-Site": "cross-site",
            },
        )
        self.assertEqual(st, 403)

        # Mismatched Origin -> 403
        st, _, _ = self._request(
            "POST", "/api/build", body=b'{"dry_run":true}',
            headers={
                "Content-Type": "application/json",
                "X-Factory-CSRF": fw.CSRF_TOKEN,
                "Origin": "http://attacker.example",
            },
        )
        self.assertEqual(st, 403)

    def test_untrusted_workdir_rejected(self) -> None:
        hdrs = {"Content-Type": "application/json", "X-Factory-CSRF": fw.CSRF_TOKEN}
        for bad_wd in ("/tmp/evil", "../outside", "runs/../../outside"):
            st, _, data = self._request(
                "POST", "/api/build",
                body=json.dumps({"dry_run": True, "workdir": bad_wd}).encode(),
                headers=hdrs,
            )
            self.assertEqual(st, 400, f"expected 400 for {bad_wd}, got {st}: {data!r}")

    def test_body_validation_errors(self) -> None:
        hdrs = {"Content-Type": "application/json", "X-Factory-CSRF": fw.CSRF_TOKEN}
        # Non-dict JSON
        st, _, _ = self._request("POST", "/api/build", body=b"[1, 2]", headers=hdrs)
        self.assertEqual(st, 400)

        # Invalid protocol
        st, _, _ = self._request("POST", "/api/build", body=b'{"dry_run":true,"protocol":"icmp"}', headers=hdrs)
        self.assertEqual(st, 400)

        # Non-boolean chassis
        st, _, _ = self._request("POST", "/api/build", body=b'{"dry_run":true,"chassis":"false"}', headers=hdrs)
        self.assertEqual(st, 400)

        # Oversized body -> 413
        st, _, _ = self._request(
            "POST", "/api/build", body=b" " * (fw.MAX_BODY_BYTES + 1), headers=hdrs,
        )
        self.assertEqual(st, 413)

        # Invalid Content-Length -> 400
        st, _, _ = self._request(
            "POST", "/api/build", body=b"",
            headers={**hdrs, "Content-Length": "not-a-number"},
        )
        self.assertEqual(st, 400)

    def test_query_token_redirects_303_and_sets_cookie(self) -> None:
        os.environ["FACTORY_WEB_TOKEN"] = "topsecret123"
        # Non-ASCII token -> 401 (not 500)
        st_bad, _, _ = self._request("GET", "/api/status", headers={"X-Factory-Token": "töken"})
        self.assertEqual(st_bad, 401)

        # Valid query token -> 303 to / with HttpOnly cookie (+ Secure when forwarded https)
        st, hdrs, _ = self._request(
            "GET", "/?token=topsecret123", headers={"X-Forwarded-Proto": "https"}
        )
        self.assertEqual(st, 303)
        self.assertEqual(hdrs.get("Location"), "/")
        cookie = hdrs.get("Set-Cookie", "")
        self.assertIn("ftoken=topsecret123", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertIn("Secure", cookie)

        # Bearer auth skips CSRF requirement on POST
        with mock.patch.object(fw.Job, "start", lambda self: None):
            st_post, _, data = self._request(
                "POST", "/api/build",
                body=b'{"dry_run":true}',
                headers={
                    "Content-Type": "application/json",
                    "Authorization": "Bearer topsecret123",
                },
            )
        self.assertEqual(st_post, 200, data)

    def test_negative_since_clamped_and_concurrent_build_conflict(self) -> None:
        job = fw.Job(["true"])
        job.lines = ["line0", "line1"]
        with fw.JOBS_LOCK:
            fw.JOBS[job.id] = job

        # Negative and non-int since both clamp to 0
        st, _, data = self._request("GET", f"/api/build/log?job_id={job.id}&since=-5")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(data)["lines"], ["line0", "line1"])

        st2, _, data2 = self._request("GET", f"/api/build/log?job_id={job.id}&since=abc")
        self.assertEqual(st2, 200)
        self.assertEqual(json.loads(data2)["lines"], ["line0", "line1"])

        # Another running job -> 409 Conflict
        st_conflict, _, _ = self._request(
            "POST", "/api/build",
            body=b'{"dry_run":true}',
            headers={"Content-Type": "application/json", "X-Factory-CSRF": fw.CSRF_TOKEN},
        )
        self.assertEqual(st_conflict, 409)


if __name__ == "__main__":
    unittest.main()
