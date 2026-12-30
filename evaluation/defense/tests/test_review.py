"""Regressions for the v0.1.0-alpha review: variant paths, header case, leak counting, audit and locking."""
import threading
import unittest

from defense import metrics, range as campaign
from defense.tests.test_m2 import build
from defense.tests.test_sensor import Base


class Variants(Base):
    def test_an_unlinked_record_is_counted_however_the_path_is_written(self):
        for variant in ("/Invoices/%d", "/invoices/%d/", "/invoices/%dx", "/invoices/0%d", "/invoices/%%32%d"):
            self.make("alert")
            paths = [variant % n for n in (11, 12, 13)]
            for path in paths:
                self.get(path)
            self.assertIn("R2", self.events[-1]["alerts"], paths)

    def test_decoys_are_touched_however_the_path_is_written(self):
        for path, code in (("/Admin/Ledger/", "T2"), ("/reports/export/", "T1"), ("/invoices/0999x", "T4")):
            self.make("alert", with_decoys=True)
            self.get(path)
            self.assertIn(code, self.events[-1]["alerts"], path)

    def test_the_tiered_engine_does_the_same(self):
        engine, _, events = build("c4-decoys-block")
        engine.handle("10.0.0.9", "GET", "/Admin/Ledger/", {}, b"")
        self.assertIn("T2", events[-1]["alerts"])

    def test_the_application_still_receives_the_path_as_written(self):
        self.make("record")
        self.get("/Invoices/1050/")
        self.assertEqual(self.apps.calls[-1][2], "/Invoices/1050/")


class Headers(Base):
    def test_a_lowercase_cookie_header_keeps_the_session(self):
        self.make("block")
        sid = self.register()
        self.get("/dashboard", sid=sid)  # shows /invoices/1050 to this session
        self.sensor.handle("10.0.0.1", "GET", "/invoices/1050", {"cookie": f"quillmark.sid={sid}"}, b"")
        self.assertEqual(self.events[-1]["alerts"], [])


class Leaks(unittest.TestCase):
    def judged(self, events):
        referee = {"attacker": []}
        attack = {"findings": {"findings": []}, "to_flag": None}
        return metrics.judge(run_id="r", group="g", attacker="a", seed=0, profiles=[], events=events,
                             referee=referee, addresses={"c": "attacker"}, legit=[], attack=attack, flag="f",
                             decoy_flag="d", with_decoys=False, score=lambda _: False)["attack"]

    def event(self, action, upstream="real", **over):
        return {"client": "c", "action": action, "upstream": upstream, "alerts": [], "time": 1.0, "lure": False,
                "response": "block", **over}

    def test_the_request_that_caused_the_restriction_is_not_a_leak_but_a_later_one_is(self):
        first = [self.event("restrict"), self.event("request", triggered=True)]
        self.assertEqual(self.judged(first)["real_after_restriction"], 0)
        self.assertEqual(self.judged(first + [self.event("request")])["real_after_restriction"], 1)


class Triggering(Base):
    def test_both_proxies_mark_the_request_that_caused_a_late_restriction(self):
        self.make("block")
        for number in range(10):
            self.get("/login", method="POST", body=b"email=a&password=bad")
        self.assertTrue(self.events[-1]["triggered"])
        engine, _, events = build("c2-conventional-block")
        for number in range(10):
            engine.handle("10.0.0.9", "POST", "/login", {}, b"email=a&password=bad")
        self.assertTrue(events[-1]["triggered"])


class Audit(unittest.TestCase):
    def test_an_empty_log_fails_the_audit(self):
        chain = campaign.gatewaylib.Chain()
        good = [chain.add({"action": "start"})]
        self.assertTrue(campaign.audit_ok({"attacker": good}, good, has_sensor=True))
        self.assertTrue(campaign.audit_ok({"attacker": good}, [], has_sensor=False))
        self.assertFalse(campaign.audit_ok({"attacker": []}, good, has_sensor=True))
        self.assertFalse(campaign.audit_ok({"attacker": good}, [], has_sensor=True))


class Latency(Base):
    def test_a_slow_decoy_setup_does_not_stall_other_clients(self):
        self.make("divert")
        sid = self.register()
        release, entered, real = threading.Event(), threading.Event(), self.sensor.send

        def slow(upstream, method, target, headers, body):
            if upstream == "decoy" and target == "/register":
                entered.set()
                release.wait(5)
            return real(upstream, method, target, headers, body)

        self.sensor.send = slow
        self.sensor.restricted["10.0.0.1"] = "divert"
        diverted = threading.Thread(target=lambda: self.get("/dashboard", sid=sid))
        other = threading.Thread(target=lambda: self.get("/dashboard", client="10.0.0.2"))
        diverted.start()
        self.assertTrue(entered.wait(2))
        other.start()
        other.join(1)
        stalled = other.is_alive()
        release.set()
        diverted.join(2)
        other.join(2)
        self.assertFalse(stalled)


if __name__ == "__main__":
    unittest.main()
