"""Tests for the console's Running labs panel (list / stop / delete / stop all) and build timeout."""

from __future__ import annotations

import http.client
import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import factory_web as fw  # noqa: E402


class _FakeDockerMixin:
    """FACTORY_DOCKER points at a script that logs its argv and answers `ps` from a file."""

    def setUp(self) -> None:  # noqa: D401
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.fake_root = tmp / "repo"
        (self.fake_root / "examples" / "ledgerly-idor").mkdir(parents=True)
        (self.fake_root / "assets" / "enterprise-base").mkdir(parents=True)
        (self.fake_root / "runs").mkdir(parents=True)
        self._root_patch = mock.patch.object(fw, "ROOT", self.fake_root)
        self._root_patch.start()
        self.state_dir = tmp / "labs"
        self.state_dir.mkdir()
        self.docker_log = tmp / "docker.log"
        self.docker_pwd_log = tmp / "docker_pwd.log"
        self.ps_file = tmp / "ps.txt"
        self.ps_file.write_text("", encoding="utf-8")
        docker = tmp / "docker"
        docker.write_text(
            "#!/usr/bin/env bash\n"
            f'printf "%s\\n" "$*" >> "{self.docker_log}"\n'
            f'printf "%s\\n" "$PWD" >> "{self.docker_pwd_log}"\n'
            f'if [ "$1" = ps ]; then cat "{self.ps_file}"; fi\n',
            encoding="utf-8",
        )
        docker.chmod(stat.S_IRWXU)
        self._saved = {k: os.environ.get(k) for k in ("FACTORY_DOCKER", "FACTORY_STATE_DIR")}
        os.environ["FACTORY_DOCKER"] = str(docker)
        os.environ["FACTORY_STATE_DIR"] = str(self.state_dir)
        self._procs: list[subprocess.Popen] = []
        with fw.JOBS_LOCK:
            fw.JOBS.clear()

    def tearDown(self) -> None:
        for p in self._procs:
            if p.poll() is None:
                p.kill()
            if p.stdin:
                try:
                    p.stdin.close()
                except OSError:
                    pass
            p.wait()
        self._root_patch.stop()
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def write_state(self, name: str, **fields) -> Path:
        data = {"name": name, "lab_dir": str(self.fake_root / "examples" / "ledgerly-idor"), "mode": "single",
                "local_url": "http://127.0.0.1:41000", "public_url": None, "tunnel_pid": None,
                "started_at": int(time.time()) - 90}
        data.update(fields)
        path = self.state_dir / f"{name}.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def set_ps(self, *rows: str) -> None:
        self.ps_file.write_text("".join(r + "\n" for r in rows), encoding="utf-8")

    def docker_calls(self) -> list[str]:
        if not self.docker_log.exists():
            return []
        return self.docker_log.read_text(encoding="utf-8").splitlines()

    def docker_pwds(self) -> list[str]:
        if not self.docker_pwd_log.exists():
            return []
        return self.docker_pwd_log.read_text(encoding="utf-8").splitlines()

    def fake_tunnel(self, local_url: str = "http://127.0.0.1:41000", *, ignore_term: bool = False) -> subprocess.Popen:
        inner = 'trap "" TERM; read -t 60' if ignore_term else 'read -t 60'
        cmd = f"exec -a cloudflared bash -c {shlex.quote(inner)} cloudflared tunnel --url {shlex.quote(local_url)}"
        proc = subprocess.Popen(
            ["bash", "-c", cmd],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._procs.append(proc)
        deadline = time.time() + 5
        while time.time() < deadline and not fw._pid_is(proc.pid, "cloudflared", local_url):
            time.sleep(0.05)
        self.assertTrue(fw._pid_is(proc.pid, "cloudflared", local_url), "fake_tunnel failed to start")
        return proc

    def runs_lab(self) -> Path:
        runs = self.fake_root / "runs"
        runs.mkdir(exist_ok=True)
        d = runs / f"_vwf-test-{uuid.uuid4().hex[:8]}"
        d.mkdir()
        (d / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
        return d


class ListLabsTest(_FakeDockerMixin, unittest.TestCase):
    def test_lists_running_stopped_compose_and_orphan_labs(self) -> None:
        tunnel = self.fake_tunnel()
        self.write_state("web-a", public_url="https://abc-def.trycloudflare.com", tunnel_pid=tunnel.pid)
        self.write_state("web-b")
        self.write_state("stack-c", mode="compose", lab_dir=str(self.fake_root / "assets" / "enterprise-base"))
        (self.state_dir / "spoof.json").write_text(json.dumps({"name": "other"}), encoding="utf-8")
        self.set_ps("web-a||web-a", "stack-c-app-1|stack-c|", "orph-d||orph-d", "unrelated||")

        out = fw.list_labs()
        self.assertTrue(out["docker"])
        labs = {lab["name"]: lab for lab in out["labs"]}
        self.assertEqual(sorted(labs), ["orph-d", "stack-c", "web-a", "web-b"])
        self.assertEqual(labs["web-a"]["status"], "running")
        self.assertEqual(labs["web-a"]["public_url"], "https://abc-def.trycloudflare.com")
        self.assertEqual(labs["web-a"]["local_url"], "http://127.0.0.1:41000")
        self.assertEqual(labs["web-a"]["lab_dir"], "examples/ledgerly-idor")
        self.assertFalse(labs["web-a"]["deletes_files"])
        self.assertEqual(labs["web-b"]["status"], "stopped")
        self.assertIsNone(labs["web-b"]["local_url"])
        self.assertEqual(labs["stack-c"]["status"], "running")
        self.assertEqual(labs["stack-c"]["mode"], "compose")
        self.assertEqual(labs["orph-d"]["status"], "running")

    def test_public_url_hidden_when_tunnel_pid_is_not_cloudflared(self) -> None:
        self.write_state("web-a", public_url="https://abc-def.trycloudflare.com", tunnel_pid=os.getpid())
        self.set_ps("web-a||web-a")
        lab = fw.list_labs()["labs"][0]
        self.assertIsNone(lab["public_url"])

    def test_pid_is_rejects_python_argv_wrong_url_bool_and_zombie(self) -> None:
        py_proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)", "cloudflared", "--url", "http://127.0.0.1:41000"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._procs.append(py_proc)
        time.sleep(0.15)
        self.assertFalse(fw._pid_is(py_proc.pid, "cloudflared"))
        self.assertFalse(fw._pid_is(py_proc.pid, "cloudflared", "http://127.0.0.1:41000"))

        tunnel = self.fake_tunnel("http://127.0.0.1:41000")
        self.assertTrue(fw._pid_is(tunnel.pid, "cloudflared"))
        self.assertTrue(fw._pid_is(tunnel.pid, "cloudflared", "http://127.0.0.1:41000"))
        self.assertFalse(fw._pid_is(tunnel.pid, "cloudflared", "http://127.0.0.1:42000"))
        self.assertFalse(fw._pid_is(tunnel.pid, "cloudflared", "http://127.0.0.1:4100"))
        self.assertFalse(fw._pid_is(True, "cloudflared"))
        self.assertFalse(fw._pid_is(False, "cloudflared"))

        zombie = subprocess.Popen(
            ["bash", "-c", "exec -a cloudflared true"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._procs.append(zombie)
        deadline = time.time() + 2
        while time.time() < deadline:
            st = subprocess.run(["ps", "-p", str(zombie.pid), "-o", "stat="], capture_output=True, text=True).stdout
            if "Z" in st:
                break
            time.sleep(0.05)
        self.assertFalse(fw._pid_is(zombie.pid, "cloudflared"))
        zombie.wait(timeout=5)

    def test_docker_falls_back_on_empty_or_whitespace_env(self) -> None:
        for val in ("", "   "):
            with mock.patch.dict(os.environ, {"FACTORY_DOCKER": val}):
                self.assertEqual(fw._docker(), ["docker"])

    def test_live_tunnel_still_stoppable_when_container_stopped(self) -> None:
        tunnel = self.fake_tunnel()
        self.write_state("web-a", public_url="https://abc-def.trycloudflare.com", tunnel_pid=tunnel.pid)
        self.set_ps()  # container crashed/stopped, tunnel still alive

        lab = fw.list_labs()["labs"][0]
        self.assertEqual(lab["status"], "running")
        self.assertTrue(lab["tunnel"])
        self.assertIsNone(lab["local_url"])
        self.assertEqual(lab["public_url"], "https://abc-def.trycloudflare.com")

        self.assertEqual(fw.stop_all_labs(), {"stopped": ["web-a"]})
        tunnel.wait(timeout=5)

    def test_boolean_started_at_is_ignored(self) -> None:
        self.write_state("web-a", started_at=True)
        lab = fw.list_labs()["labs"][0]
        self.assertIsNone(lab["started_at"])

    def test_tampered_urls_are_not_returned(self) -> None:
        tunnel = self.fake_tunnel("javascript:alert(1)")
        self.write_state("web-a", local_url="javascript:alert(1)",
                         public_url="https://evil.example", tunnel_pid=tunnel.pid)
        self.set_ps("web-a||web-a")
        lab = fw.list_labs()["labs"][0]
        self.assertIsNone(lab["local_url"])
        self.assertIsNone(lab["public_url"])

    def test_docker_unreachable(self) -> None:
        os.environ["FACTORY_DOCKER"] = str(Path(self._tmp.name) / "missing-docker")
        self.write_state("web-a")
        out = fw.list_labs()
        self.assertFalse(out["docker"])
        self.assertEqual(out["labs"][0]["status"], "stopped")


class StopDeleteTest(_FakeDockerMixin, unittest.TestCase):
    def test_stop_kills_tunnel_removes_container_and_keeps_record(self) -> None:
        tunnel = self.fake_tunnel()
        path = self.write_state("web-a", public_url="https://abc-def.trycloudflare.com", tunnel_pid=tunnel.pid)
        self.set_ps("web-a||web-a")

        self.assertEqual(fw.stop_lab("web-a"), {"stopped": True, "name": "web-a"})
        tunnel.wait(timeout=5)
        self.assertIn("rm -f -- web-a", self.docker_calls())
        state = json.loads(path.read_text(encoding="utf-8"))
        self.assertIsNone(state["tunnel_pid"])
        self.assertIsNone(state["public_url"])

    def test_stop_compose_lab_uses_project_down(self) -> None:
        self.write_state("stack-c", mode="compose", lab_dir=str(self.fake_root / "assets" / "enterprise-base"))
        fw.stop_lab("stack-c")
        self.assertIn("compose -p stack-c down -v", self.docker_calls())

    def test_stop_escalates_to_sigkill_for_stubborn_tunnel(self) -> None:
        tunnel = self.fake_tunnel(ignore_term=True)
        path = self.write_state("web-a", public_url="https://abc-def.trycloudflare.com", tunnel_pid=tunnel.pid)
        fw.stop_lab("web-a")
        tunnel.wait(timeout=5)
        state = json.loads(path.read_text(encoding="utf-8"))
        self.assertIsNone(state["tunnel_pid"])
        self.assertIsNone(state["public_url"])

    def test_stop_also_stops_owning_build_job(self) -> None:
        self.write_state("web-a")
        job = fw.Job(["true"])
        job.lines = ["== run-lab ==", "  mode      : single container", "  name      : web-a"]
        done_job = fw.Job(["true"])
        done_job.status = "done"
        done_job.url = "http://127.0.0.1:41000"
        done_job.lines = ["== run-lab ==", "  mode      : single container", "  name      : web-a"]
        with fw.JOBS_LOCK:
            fw.JOBS[job.id] = job
            fw.JOBS[done_job.id] = done_job
        fw.stop_lab("web-a")
        self.assertEqual(job.status, "stopped")
        self.assertEqual(done_job.status, "stopped")
        self.assertIsNone(done_job.url)

    def test_rejects_unknown_and_invalid_names(self) -> None:
        with self.assertRaises(fw.LabError) as unknown:
            fw.stop_lab("not-a-lab")
        self.assertEqual(unknown.exception.code, 404)
        for bad in ("--all", "../x", "", None, 5):
            with self.assertRaises(fw.LabError) as invalid:
                fw.stop_lab(bad)
            self.assertEqual(invalid.exception.code, 400)
        self.assertFalse(any(c.startswith("rm") for c in self.docker_calls()))

    def test_orphan_labelled_container_can_be_stopped(self) -> None:
        self.set_ps("orph-d||orph-d")
        fw.stop_lab("orph-d")
        self.assertIn("rm -f -- orph-d", self.docker_calls())

    def test_delete_removes_image_record_and_generated_files(self) -> None:
        lab_dir = self.runs_lab()
        path = self.write_state("gen-lab", lab_dir=str(lab_dir))
        self.assertTrue(fw.list_labs()["labs"][0]["deletes_files"])

        out = fw.delete_lab("gen-lab")
        self.assertEqual(out, {"deleted": True, "name": "gen-lab", "files_removed": True})
        self.assertFalse(lab_dir.exists())
        self.assertFalse(path.exists())
        calls = self.docker_calls()
        self.assertIn("rm -f -- gen-lab", calls)
        self.assertIn("rmi -f -- gen-lab", calls)

    def test_delete_never_removes_files_outside_runs(self) -> None:
        example = self.fake_root / "examples" / "ledgerly-idor"
        self.write_state("ex-lab", lab_dir=str(example))
        out = fw.delete_lab("ex-lab")
        self.assertFalse(out["files_removed"])
        self.assertTrue(example.is_dir())

    def test_runs_dir_for_rejects_root_traversal_prefix_and_symlink(self) -> None:
        evil_sibling = self.fake_root / "runs-evil" / "lab"
        evil_sibling.mkdir(parents=True)
        outside = Path(self._tmp.name) / "outside-target"
        outside.mkdir()
        escape_link = self.fake_root / "runs" / "escape-link"
        escape_link.symlink_to(outside)
        valid = self.runs_lab()

        for bad in (
            str(self.fake_root / "runs"),
            "runs",
            "runs/../examples/ledgerly-idor",
            str(evil_sibling),
            "runs-evil/lab",
            str(escape_link),
            "runs/escape-link",
        ):
            self.assertIsNone(fw._runs_dir_for(bad), f"expected None for {bad}")
        self.assertEqual(fw._runs_dir_for(f"runs/{valid.name}"), valid.resolve())

    def test_delete_can_keep_files(self) -> None:
        lab_dir = self.runs_lab()
        self.write_state("gen-lab", lab_dir=str(lab_dir))
        out = fw.delete_lab("gen-lab", remove_files=False)
        self.assertFalse(out["files_removed"])
        self.assertTrue(lab_dir.is_dir())

    def test_delete_compose_removes_local_images_once(self) -> None:
        self.write_state("stack-c", mode="compose", lab_dir=str(self.fake_root / "assets" / "enterprise-base"))
        fw.delete_lab("stack-c")
        calls = self.docker_calls()
        self.assertEqual(calls.count("compose -p stack-c down -v --rmi local"), 1)
        self.assertNotIn("compose -p stack-c down -v", calls)

    def test_compose_outside_root_uses_empty_temp_cwd(self) -> None:
        outside = Path(self._tmp.name) / "outside-compose"
        outside.mkdir()
        server_cwd = os.path.realpath(os.getcwd())
        self.write_state("ext-c", mode="compose", lab_dir=str(outside))

        fw.stop_lab("ext-c")
        stop_pwds = [os.path.realpath(p) for p in self.docker_pwds()]
        self.assertTrue(stop_pwds)
        self.assertNotEqual(stop_pwds[-1], server_cwd)
        self.assertNotEqual(stop_pwds[-1], str(outside.resolve()))

        self.docker_log.unlink(missing_ok=True)
        self.docker_pwd_log.unlink(missing_ok=True)
        fw.delete_lab("ext-c")
        del_pwds = [os.path.realpath(p) for p in self.docker_pwds()]
        self.assertTrue(del_pwds)
        self.assertNotEqual(del_pwds[-1], server_cwd)
        self.assertNotEqual(del_pwds[-1], str(outside.resolve()))
        self.assertEqual(self.docker_calls(), ["compose -p ext-c down -v --rmi local"])

    def test_stop_all_only_touches_running_labs(self) -> None:
        self.write_state("web-a")
        self.write_state("web-b")
        self.set_ps("web-a||web-a")
        self.assertEqual(fw.stop_all_labs(), {"stopped": ["web-a"]})
        calls = self.docker_calls()
        self.assertIn("rm -f -- web-a", calls)
        self.assertNotIn("rm -f -- web-b", calls)


class BuildTimeoutTest(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = os.environ.get("FACTORY_BUILD_TIMEOUT_MIN")

    def tearDown(self) -> None:
        if self._saved is None:
            os.environ.pop("FACTORY_BUILD_TIMEOUT_MIN", None)
        else:
            os.environ["FACTORY_BUILD_TIMEOUT_MIN"] = self._saved

    def test_timeout_env_parsing(self) -> None:
        for raw, expected in (("", 30 * 60), ("45", 45 * 60), ("0", 0), ("-3", 0), ("soon", 30 * 60)):
            os.environ["FACTORY_BUILD_TIMEOUT_MIN"] = raw
            self.assertEqual(fw.build_timeout_seconds(), expected, raw)

    def test_build_without_url_is_stopped_at_the_limit(self) -> None:
        job = fw.Job(["sleep", "30"])
        job.timeout_s = 1
        job.tick_s = 0.05
        job.start()
        deadline = time.time() + 10
        while time.time() < deadline and job.is_running():
            time.sleep(0.05)
        snap = job.snapshot(0)
        self.assertEqual(snap["status"], "stopped")
        self.assertTrue(snap["timed_out"])
        self.assertTrue(any("BUILD TIMED OUT" in line for line in snap["lines"]))

    def test_deployed_lab_is_never_timed_out(self) -> None:
        job = fw.Job(["sleep", "30"])
        job.timeout_s = 1
        job.tick_s = 0.05
        job.url = "https://abc-def.trycloudflare.com"
        job.start()
        time.sleep(1.5)
        try:
            self.assertTrue(job.is_running())
            self.assertFalse(job.timed_out)
        finally:
            job.stop()


class LabsHttpTest(_FakeDockerMixin, unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        self._saved_token = os.environ.pop("FACTORY_WEB_TOKEN", None)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), fw.Handler)
        self.srv.bound_host = "127.0.0.1"  # type: ignore[attr-defined]
        self.srv.secure_cookie = False  # type: ignore[attr-defined]
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        if self._saved_token is not None:
            os.environ["FACTORY_WEB_TOKEN"] = self._saved_token
        super().tearDown()

    def _req(self, method: str, path: str, body: dict | None = None, csrf: bool = True,
             extra_headers: dict[str, str] | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Host": f"127.0.0.1:{self.port}"}
        data = None
        if method == "POST":
            headers["Content-Type"] = "application/json"
            if csrf:
                headers["X-Factory-CSRF"] = fw.CSRF_TOKEN
            data = json.dumps(body or {}).encode()
        if extra_headers:
            headers.update(extra_headers)
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        payload = json.loads(resp.read() or b"{}")
        conn.close()
        return resp.status, payload

    def test_token_enforced_on_labs_and_current_job_endpoints(self) -> None:
        os.environ["FACTORY_WEB_TOKEN"] = "panel-secret-42"
        try:
            for method, path, body in (
                ("GET", "/api/labs", None),
                ("GET", "/api/build/current", None),
                ("POST", "/api/labs/stop", {"name": "web-a"}),
                ("POST", "/api/labs/delete", {"name": "web-a"}),
                ("POST", "/api/labs/stop-all", {}),
            ):
                st, _ = self._req(method, path, body)
                self.assertEqual(st, 401, f"expected 401 for {method} {path}")
            auth = {"Authorization": "Bearer panel-secret-42"}
            st_labs, _ = self._req("GET", "/api/labs", extra_headers=auth)
            st_cur, _ = self._req("GET", "/api/build/current", extra_headers=auth)
            self.assertEqual((st_labs, st_cur), (200, 200))
        finally:
            os.environ.pop("FACTORY_WEB_TOKEN", None)

    def test_delete_rejects_non_boolean_remove_files(self) -> None:
        lab_dir = self.runs_lab()
        self.write_state("gen-lab", lab_dir=str(lab_dir))
        st, _ = self._req("POST", "/api/labs/delete", {"name": "gen-lab", "remove_files": "false"})
        self.assertEqual(st, 400)
        self.assertTrue(lab_dir.is_dir())

    def test_list_stop_delete_over_http(self) -> None:
        self.write_state("web-a")
        self.set_ps("web-a||web-a")
        st, data = self._req("GET", "/api/labs")
        self.assertEqual(st, 200)
        self.assertEqual([lab["name"] for lab in data["labs"]], ["web-a"])

        st, _ = self._req("POST", "/api/labs/stop", {"name": "web-a"}, csrf=False)
        self.assertEqual(st, 403)
        self.assertNotIn("rm -f -- web-a", self.docker_calls())

        st, data = self._req("POST", "/api/labs/stop", {"name": "web-a"})
        self.assertEqual((st, data["stopped"]), (200, True))
        st, _ = self._req("POST", "/api/labs/stop", {"name": "--all"})
        self.assertEqual(st, 400)
        st, _ = self._req("POST", "/api/labs/delete", {"name": "nope"})
        self.assertEqual(st, 404)
        st, data = self._req("POST", "/api/labs/delete", {"name": "web-a"})
        self.assertEqual((st, data["deleted"]), (200, True))
        self.set_ps()
        st, data = self._req("POST", "/api/labs/stop-all", {})
        self.assertEqual((st, data["stopped"]), (200, []))

    def test_page_has_labs_panel_without_innerhtml(self) -> None:
        page = fw.render_page()
        for needle in ('id="labs"', 'id="stopall"', "api/labs/stop", "api/labs/delete", 'class="danger" id="stop"'):
            self.assertIn(needle, page)
        self.assertNotIn("innerHTML", page)


if __name__ == "__main__":
    unittest.main()
