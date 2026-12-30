import re
import unittest
from urllib.parse import urlencode

import decoys
import sensor
from detector import Detector


class FakeApps:
    """Two tiny in-memory copies of the app, enough to see where requests go."""

    def __init__(self):
        self.calls, self.n = [], 0

    def send(self, upstream, method, target, headers, body):
        self.calls.append((upstream, method, target, headers, body))
        if method == "POST" and target in ("/register", "/login"):
            if target == "/login" and b"good" not in body:
                return 401, [("Content-Type", "text/html")], b"<body>no</body>"
            self.n += 1
            return 302, [("Set-Cookie", f"quillmark.sid={upstream}-{self.n}; Path=/")], b""
        if target == "/invoices" and method == "POST":
            return 302, [], b""
        if target.startswith("/invoices/") and target != "/invoices/1050":
            return 404, [("Content-Type", "text/html")], b"<body>missing</body>"
        return 200, [("Content-Type", "text/html")], b'<body><a href="/invoices/1050">mine</a></body>'


class Base(unittest.TestCase):
    def make(self, mode, with_decoys=False):
        self.apps, self.events, self.now = FakeApps(), [], 0.0
        self.sensor = sensor.Sensor({"mode": mode, "decoys": with_decoys, "key": "qm_live_abc"}, self.apps.send,
                                    lambda **e: self.events.append(e), lambda: self.now)

    def get(self, path, client="10.0.0.1", sid="", method="GET", body=b""):
        headers = {"Cookie": f"quillmark.sid={sid}"} if sid else {}
        return self.sensor.handle(client, method, path, headers, body)

    def register(self, client="10.0.0.1"):
        _, headers, _ = self.get("/register", client, method="POST",
                                 body=urlencode({"company": "Acme", "email": "a@example.test", "password": "real-secret"}).encode())
        return sensor.sid_in(headers[0][1])


class Rules(unittest.TestCase):
    def test_third_unlinked_number_fires_and_linked_ones_never_do(self):
        d = Detector()
        d.shown("s", '<a href="/invoices/1050">x</a>')
        self.assertEqual([d.request("c", "s", p, 0) for p in ("/invoices/1050", "/invoices/7", "/invoices/8")], [[], [], []])
        self.assertEqual(d.request("c", "s", "/invoices/9", 0), ["R2"])

    def test_windows_expire(self):
        d = Detector()
        self.assertEqual([d.request("c", "s", f"/invoices/{n}", n * 31) for n in (1, 2, 3)], [[], [], []])

    def test_five_not_found_and_ten_failed_signins(self):
        d = Detector()
        fired = [d.response("c", "GET", f"/invoices/{n}", 404, 0) for n in range(5)]
        self.assertEqual(fired[-2:], [[], ["R1"]])
        fired = [d.response("c", "POST", "/login", 401, 0) for _ in range(10)]
        self.assertEqual(fired[-2:], [[], ["R3"]])


class Responses(Base):
    def test_record_passes_through_and_never_alerts(self):
        self.make("record")
        for n in range(8):
            self.assertEqual(self.get(f"/invoices/{n}")[0], 404)
        self.assertFalse([e for e in self.events if e.get("alerts")])

    def test_block_stops_the_triggering_request_and_every_later_one(self):
        self.make("block")
        self.assertEqual([self.get(f"/invoices/{n}")[0] for n in (1, 2, 3)], [404, 404, 403])
        sent = len(self.apps.calls)
        self.assertEqual(self.get("/dashboard")[0], 403)
        self.assertEqual(len(self.apps.calls), sent)
        self.assertEqual(self.get("/dashboard", client="10.0.0.2")[0], 200)

    def test_divert_replays_own_invoices_without_the_password(self):
        self.make("divert")
        sid = self.register()
        self.get("/invoices", sid=sid, method="POST", body=b"payee=Supplies&amount=5")
        for n in (1, 2, 3):
            self.get(f"/invoices/{n}", sid=sid)
        start = next(i for i, c in enumerate(self.apps.calls) if c[0] == "decoy")
        later = self.apps.calls[start:]
        self.assertTrue(all(c[0] == "decoy" for c in later))
        self.assertIn(b"payee=Supplies&amount=5", [c[4] for c in later])
        self.assertNotIn(b"real-secret", b"".join(c[4] for c in later))
        self.assertTrue(later[-1][3]["Cookie"].startswith("quillmark.sid=decoy-"))

    def test_release_returns_the_client_to_the_real_copy(self):
        self.make("block")
        for n in (1, 2, 3):
            self.get(f"/invoices/{n}")
        self.assertTrue(self.sensor.release("10.0.0.1"))
        self.assertEqual(self.get("/dashboard")[0], 200)

    def test_each_decoy_trips_and_is_named(self):
        for path, name in (("/reports/export", "T1"), ("/admin/ledger", "T2"), ("/x?k=qm_live_abc", "T3"),
                           ("/invoices/999", "T4")):
            self.make("block", with_decoys=True)
            self.assertEqual(self.get(path)[0], 403, path)
            self.assertIn(name, self.events[-1]["alerts"])

    def test_lures_are_relative_and_synthetic(self):
        self.make("divert", with_decoys=True)
        page = self.get("/dashboard")[2].decode()
        self.assertIn("qm_live_abc", page)
        self.assertIn('href="/admin/ledger" hidden', page)
        added = decoys.ROBOTS + decoys.HIDDEN_LINK + decoys.comment("qm_live_abc") + "".join(decoys.PAGES.values())
        self.assertIsNone(re.search(r"https?:|//|FLAG\{", added))

    def test_upstream_failure_is_refused(self):
        self.make("record")
        self.sensor.send = lambda *a: (_ for _ in ()).throw(OSError())
        self.assertEqual(self.get("/dashboard")[0], 502)


if __name__ == "__main__":
    unittest.main()
