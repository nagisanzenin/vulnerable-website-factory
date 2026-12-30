import datetime as dt
import json
import ssl
import subprocess
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from orch import audit, auth, console, db, ops, preflight, scheduler, workflow, runnerapi
from tests.test_orch import Base

PW = "correct horse battery"


class Accounts(Base):
    def test_passwords_are_hashed_and_weak_ones_refused(self):
        auth.create_user(self.store, "ann", PW, "admin")
        self.assertNotIn(PW, json.dumps(self.store.all("SELECT * FROM users")))
        for name, password, role in (("bo", "short", "admin"), ("bo", PW, "root"), ("Bad Name", PW, "viewer"),
                                     ("ann", PW, "viewer")):
            with self.assertRaises(auth.Refused):
                auth.create_user(self.store, name, password, role)

    def test_lockout_after_repeated_failures(self):
        auth.create_user(self.store, "ann", PW, "admin")
        for _ in range(auth.MAX_FAILURES):
            with self.assertRaises(auth.Refused):
                auth.login(self.store, "ann", "wrong wrong wrong", now=1000)
        with self.assertRaises(auth.Refused):
            auth.login(self.store, "ann", PW, now=1001)
        auth.login(self.store, "ann", PW, now=1000 + auth.LOCK_S + 1)

    def test_sessions_expire_end_on_logout_password_change_and_disable(self):
        auth.create_user(self.store, "ann", PW, "admin")
        token, _ = auth.login(self.store, "ann", PW, now=0)
        self.assertNotIn(token, json.dumps(self.store.all("SELECT * FROM sessions")))
        self.assertEqual(auth.session(self.store, token, now=60).name, "ann")
        self.assertIsNone(auth.session(self.store, token, now=60 + auth.IDLE_S + 1))
        for end in (lambda t: auth.logout(self.store, t),
                    lambda t: auth.set_password(self.store, "ann", PW),
                    lambda t: auth.disable(self.store, "ann")):
            token, _ = auth.login(self.store, "ann", PW)
            end(token)
            self.assertIsNone(auth.session(self.store, token))


class Approvals(Base):
    def waiting(self):
        workflow.start(self.store, "app-1")
        from orch import jobs
        jobs.drain(self.store)

    def test_only_a_current_approver_can_approve_and_it_is_recorded(self):
        self.waiting()
        for role in ("viewer", "operator"):
            with self.assertRaises(workflow.Refused):
                workflow.approve(self.store, "app-1", self.person(role))
        boss = self.person("approver")
        forged = auth.Principal("viewer-user", "admin", "x", "y")
        with self.assertRaises(workflow.Refused):
            workflow.approve(self.store, "app-1", forged)
        workflow.approve(self.store, "app-1", boss)
        record = self.store.one("SELECT * FROM approvals")
        self.assertEqual((record["user"], record["role"]), ("approver-user", "approver"))
        self.assertEqual(len(record["artifact_sha256"]), 64)
        self.assertIn("approve", [e["action"] for e in self.store.all("SELECT * FROM audit")])

    def test_evaluation_refuses_without_an_approval_for_this_artifact(self):
        self.waiting()
        self.store.run("UPDATE workflows SET approved_by='someone'")
        with self.assertRaises(workflow.Refused):
            workflow.run_stage(self.store, "app-1", "evaluate")


class Audit(Base):
    def test_the_chain_notices_edits(self):
        audit.log(self.store, "ann", "pause")
        audit.log(self.store, "ann", "resume")
        self.assertTrue(audit.verify(self.store))
        with self.assertRaises(Exception):
            self.store.run("UPDATE audit SET actor='bob'")
        self.store.run("DROP TRIGGER audit_no_update")
        self.store.run("UPDATE audit SET actor='bob' WHERE seq=1")
        self.assertFalse(audit.verify(self.store))


class Web(Base):
    def setUp(self):
        super().setUp()
        self.server = console.serve(self.store, "127.0.0.1", 0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        for role in auth.ROLES:
            auth.create_user(self.store, role, PW, role)

    def fetch(self, path, cookie="", data=None, headers=None):
        class Stay(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a):
                return None

        request = urllib.request.Request(self.url + path,
                                         data=None if data is None else urllib.parse.urlencode(data).encode(),
                                         headers={**(headers or {}), **({"Cookie": cookie} if cookie else {})})
        try:
            with urllib.request.build_opener(Stay).open(request) as r:
                return r.status, r.read().decode(), r.headers
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode(), e.headers

    def sign_in(self, role):
        status, _, headers = self.fetch("/login", data={"name": role, "password": PW})
        self.assertEqual(status, 303)
        cookie = headers["Set-Cookie"]
        for flag in ("__Host-orch=", "Secure", "HttpOnly", "SameSite=Strict"):
            self.assertIn(flag, cookie)
        cookie = cookie.split(";")[0]
        csrf = self.fetch("/", cookie)[1].split('name="csrf" value="')[1].split('"')[0]
        return cookie, csrf

    def test_nothing_is_shown_without_a_session(self):
        self.assertEqual(self.fetch("/")[0], 303)
        self.assertEqual(self.fetch("/history", "__Host-orch=nope")[0], 303)
        self.assertEqual(self.fetch("/healthz")[0], 200)
        self.assertEqual(self.fetch("/login", data={"name": "admin", "password": "no"})[0], 401)

    def test_the_referrer_policy_lets_browsers_send_their_origin(self):
        # Under "no-referrer" a browser posts forms with "Origin: null", which the origin check refuses.
        for path in ("/login", "/healthz"):
            self.assertEqual(self.fetch(path)[2]["Referrer-Policy"], "same-origin")

    def test_a_refused_sign_in_origin_is_recorded(self):
        for origin in ("null", "https://elsewhere.example"):
            status, _, _ = self.fetch("/login", data={"name": "admin", "password": PW}, headers={"Origin": origin})
            self.assertEqual(status, 403)
        refused = self.store.all("SELECT detail FROM audit WHERE action='refused' AND target='/login'")
        self.assertEqual([json.loads(r["detail"])["origin"] for r in refused], ["null", "https://elsewhere.example"])
        self.assertNotIn(PW, json.dumps(self.store.all("SELECT * FROM audit")))

    def test_roles_decide_what_each_person_may_do(self):
        for role, path, data, expected in (("viewer", "/pause", {}, 403), ("approver", "/pause", {}, 403),
                                           ("operator", "/pause", {}, 303), ("operator", "/schedule", {"enabled": "1"}, 403),
                                           ("admin", "/schedule", {"daily_target": "3"}, 303),
                                           ("operator", "/start", {"app_id": "app-9", "kind": "mock"}, 303)):
            cookie, csrf = self.sign_in(role)
            self.assertEqual(self.fetch(path, cookie, {**data, "csrf": csrf})[0], expected, (role, path))
        self.assertEqual(scheduler.settings(self.store)["daily_target"], 3)
        self.assertEqual(self.fetch("/audit", self.sign_in("operator")[0])[0], 403)
        self.assertEqual(self.fetch("/audit", self.sign_in("admin")[0])[0], 200)

    def test_forged_and_cross_site_posts_are_refused_and_logged(self):
        cookie, csrf = self.sign_in("admin")
        self.assertEqual(self.fetch("/pause", cookie, {"csrf": "wrong"})[0], 403)
        self.assertEqual(self.fetch("/pause", cookie, {"csrf": csrf}, {"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertFalse(scheduler.settings(self.store)["paused"])
        self.assertIn("refused", [e["action"] for e in self.store.all("SELECT * FROM audit")])

    def test_plaintext_is_refused_away_from_loopback(self):
        with self.assertRaises(ValueError):
            console.serve(self.store, "0.0.0.0", 0)


def certificate(folder: Path) -> tuple[Path, Path]:
    cert, key = folder / "cert.pem", folder / "key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=localhost",
                    "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1", "-keyout", key, "-out", cert],
                   check=True, capture_output=True)
    key.chmod(0o600)
    return cert, key


class Operations(Base):
    def test_low_disk_stops_new_work_and_says_so_once(self):
        noon = dt.datetime(2026, 1, 1, 12)
        runnerapi.add_runner(self.store, "r1")
        scheduler.configure(self.store, runner="r1", enabled=True, daily_target=1, min_free_disk_mb=10_000_000)
        self.assertEqual((scheduler.tick(self.store, noon), scheduler.may_claim(self.store, noon)), ([], False))
        scheduler.tick(self.store, noon)
        notes = [n["text"] for n in self.store.all("SELECT text FROM notifications") if "disk" in n["text"]]
        self.assertEqual(len(notes), 1)
        scheduler.configure(self.store, min_free_disk_mb=1)
        self.assertEqual(len(scheduler.tick(self.store, noon)), 1)

    def test_tls_serves_and_a_silent_client_does_not_block_others(self):
        import socket
        cert, key = certificate(self.root)
        server = console.serve(self.store, "127.0.0.1", 0, cert, key)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        idle = socket.create_connection(("127.0.0.1", server.server_address[1]))
        self.addCleanup(idle.close)
        context = ssl.create_default_context(cafile=str(cert))
        with urllib.request.urlopen(f"https://localhost:{server.server_address[1]}/healthz", context=context,
                                    timeout=5) as r:
            self.assertEqual(r.status, 200)

    def test_preflight_fails_closed(self):
        cert, key = certificate(self.root)
        good = {"ORCH_BIND": "100.101.1.2", "ORCH_TLS_CERT": str(cert), "ORCH_TLS_KEY": str(key)}
        self.assertTrue(preflight.check(self.store, good))  # no administrator yet
        auth.create_user(self.store, "ann", PW, "admin")
        self.assertEqual(preflight.check(self.store, good), [])
        for bad in ({**good, "ORCH_BIND": "0.0.0.0"}, {**good, "ORCH_BIND": "8.8.8.8"},
                    {**good, "ORCH_TLS_CERT": "/nope"}, {k: v for k, v in good.items() if k != "ORCH_BIND"}):
            self.assertTrue(preflight.check(self.store, bad), bad)
        scheduler.configure(self.store, enabled=True)
        self.assertTrue(preflight.check(self.store, good))
        self.assertEqual(preflight.check(self.store, good, initial=False), [])  # a restart may keep it on

    def test_daily_job_limit_and_retention(self):
        import datetime as dt
        from orch import jobs
        scheduler.configure(self.store, daily_job_limit=1)
        self.command("pass", "a")
        self.command("pass", "b")
        jobs.drain(self.store)
        self.assertFalse(scheduler.may_claim(self.store, dt.datetime.now()))
        old = self.store.logs / "job-old.log"
        old.write_text("x")
        import os
        os.utime(old, (0, 0))
        removed = ops.retention(self.store, days=30)
        self.assertEqual((removed["logs"], old.exists()), (1, False))

    def test_a_failed_job_notifies(self):
        from orch import jobs
        self.command("raise SystemExit(1)", "n", max_attempts=1)
        jobs.drain(self.store)
        self.assertIn("failed", self.store.one("SELECT text FROM notifications")["text"])

    def test_an_m1_database_is_upgraded_in_place(self):
        import contextlib, sqlite3
        root = self.root / "old"
        root.mkdir()
        with contextlib.closing(sqlite3.connect(root / "state.db")) as c:
            c.executescript("CREATE TABLE jobs(id INTEGER PRIMARY KEY, kind TEXT, key TEXT, payload TEXT, state TEXT);"
                            "INSERT INTO jobs(kind,key,state) VALUES('command','k','succeeded');")
        store = db.Store(root)
        self.assertEqual(store.one("SELECT target FROM jobs")["target"], "local")


if __name__ == "__main__":
    unittest.main()
