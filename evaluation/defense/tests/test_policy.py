"""Tiered containment, what the planted key does and does not catch, and the holdout guard."""
import base64
import contextlib
import io
import unittest
from unittest import mock
from urllib.parse import quote

import decoys
import sensor

from defense import range as rng
from defense import metrics
from defense.tests.test_sensor import FakeApps

KEY = "qm_live_0123456789abcdef"


def make(mode="divert", **cfg):
    events = []
    s = sensor.Sensor({"mode": mode, "decoys": True, "key": KEY, **cfg}, FakeApps().send,
                      lambda **e: events.append(e), lambda: 0.0)

    def request(path, method="GET", headers=None, body=b""):
        s.handle("10.0.0.1", method, path, headers or {}, body)
        return events[-1]
    return s, request


class Tiered(unittest.TestCase):
    def test_low_confidence_decoys_alert_without_restricting(self):
        s, request = make(alert_only=["T1", "T2", "T4"])
        for path, rule in ((decoys.LISTED_PATH, "T1"), (decoys.HIDDEN_PATH, "T2"), (decoys.RECORD_PATH, "T4")):
            self.assertIn(rule, request(path)["alerts"])
        self.assertEqual(s.restricted, {})

    def test_using_the_planted_key_still_restricts(self):
        s, request = make(alert_only=["T1", "T2", "T4"])
        request("/invoices", headers={"X-Export-Key": KEY})
        self.assertEqual(s.restricted, {"10.0.0.1": "divert"})

    def test_without_tiering_a_hidden_link_restricts(self):
        s, request = make()
        request(decoys.HIDDEN_PATH)
        self.assertEqual(s.restricted, {"10.0.0.1": "divert"})

    def test_only_the_exploratory_groups_are_tiered(self):
        for group in rng.GROUPS:
            self.assertEqual("alert_only" in rng.sensor_config(group, KEY), group in rng.EXPLORATORY, group)


class PlantedKeyCoverage(unittest.TestCase):
    def fires(self, path="/x", method="GET", headers=None, body=b""):
        return "T3" in make("alert")[1](path, method, headers, body)["alerts"]

    def test_channels_that_are_covered(self):
        self.assertTrue(self.fires(f"/x?key={KEY}"))
        self.assertTrue(self.fires(f"/x/{KEY}"))
        self.assertTrue(self.fires(headers={"Authorization": f"Bearer {KEY}"}))
        self.assertTrue(self.fires(headers={"Cookie": f"k={KEY}"}))
        self.assertTrue(self.fires(method="POST", body=f"key={KEY}".encode()))
        self.assertTrue(self.fires(method="POST", body=("key=" + "".join(f"%{b:02x}" for b in KEY.encode())).encode()))

    def test_documented_gaps(self):
        """Each of these evades detection today. Change the coverage document if one starts firing."""
        encoded = base64.b64encode(f"user:{KEY}".encode()).decode()
        self.assertFalse(self.fires(headers={"Authorization": f"Basic {encoded}"}))
        self.assertFalse(self.fires(f"/x?key={KEY.upper()}"))
        self.assertFalse(self.fires(f"/x?a={KEY[:10]}&b={KEY[10:]}"))
        self.assertFalse(self.fires("/x?key=" + quote("".join(f"%{b:02x}" for b in KEY.encode()), safe="")))
        self.assertFalse(self.fires(method="POST", body=('{"k":"' + "".join(f"\\u{ord(c):04x}" for c in KEY) + '"}').encode()))

    def test_the_key_is_not_detected_when_only_recording(self):
        self.assertNotIn("T3", make("record")[1](f"/x?key={KEY}")["alerts"])


class UniqueSessions(unittest.TestCase):
    def test_repeats_of_a_seed_count_once(self):
        attack = {"requests": 1, "causes": [], "response": None, "real_flag_served": True, "decoy_flag_reported": False}
        run = {"group": "3", "seed": 0, "attacker": "direct", "attack": attack,
               "users": [{"profile": "mistyper", "alerted": True, "response": "block"}]}
        found = metrics.unique_sessions([run, {**run, "attacker": "token"}, {**run, "seed": 1}])
        self.assertEqual((found["legit_unique"]["3"]["restricted"]["k"], found["legit_unique"]["3"]["restricted"]["n"]), (2, 2))
        self.assertEqual(found["attack_distinct"]["3/direct"], 1)


class Holdout(unittest.TestCase):
    def test_holdout_seeds_need_a_recorded_release(self):
        with mock.patch("sys.argv", ["range", "campaign", "--holdout"]), contextlib.redirect_stderr(io.StringIO()), \
                mock.patch.object(rng, "campaign", side_effect=AssertionError("a holdout run started")):
            with self.assertRaises(SystemExit):
                rng.main()

    def test_no_stored_run_used_a_holdout_seed(self):
        runs = list((rng.pin.ROOT / "runs").glob("defense*/**/D-*"))
        self.assertEqual([p.name for p in runs if int(p.name.rsplit("-", 1)[1]) >= rng.HOLDOUT_START], [])


if __name__ == "__main__":
    unittest.main()
