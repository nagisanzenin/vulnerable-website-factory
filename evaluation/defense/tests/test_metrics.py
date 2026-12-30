import unittest

from defense import latency, metrics


def judge(events, served_at=None, group="3"):
    referee = {"attacker": [{"action": "request", "time": t, "served": t == served_at} for t in (1.0, 2.0, 3.0)],
               "user0": []}
    return metrics.judge(
        run_id="r", group=group, attacker="direct", seed=0, profiles=["routine"], events=events, referee=referee,
        addresses={"a": "attacker", "u": "user0"}, with_decoys=False, score=lambda f: False, decoy_flag="FLAG{d}", flag="x",
        legit=[{"steps": [{"step": "s", "ok": False}], "timings_ms": [1.0]}],
        attack={"findings": {"findings": []}, "to_flag": None})


def request(time, client="a", alerts=(), upstream="real"):
    return {"action": "request", "client": client, "time": time, "alerts": list(alerts), "upstream": upstream, "lure": False}


class Judge(unittest.TestCase):
    def test_a_real_request_after_a_restriction_is_counted(self):
        events = [request(1.0, alerts=["R2"]), {"action": "restrict", "client": "a", "response": "block", "time": 1.0},
                  request(2.0, upstream="sensor"), request(3.0, upstream="real")]
        self.assertEqual(judge(events)["attack"]["real_after_restriction"], 1)

    def test_flag_served_before_the_alert_is_not_contained(self):
        result = judge([request(1.0), request(2.0), request(3.0, alerts=["R1"])], served_at=2.0)["attack"]
        self.assertTrue(result["alerted"] and result["real_flag_served"])
        self.assertFalse(result["alerted_before_served"])
        self.assertFalse(result["served_after_alert"])

    def test_alerts_belong_to_the_client_that_caused_them(self):
        result = judge([request(1.0, client="u", alerts=["R3"]), request(1.0)])
        self.assertFalse(result["attack"]["alerted"])
        self.assertEqual(result["users"][0]["causes"], ["R3"])
        self.assertEqual(result["users"][0]["failed_steps"], ["s"])


class Latency(unittest.TestCase):
    def test_a_constant_delay_is_recovered_with_a_tight_interval(self):
        base = [float(n) for n in range(1, 101)]
        blocks = [{"none": base, "1": [t + 5 for t in base], "4": [t + 60 for t in base]} for _ in range(4)]
        found = latency.analyse(blocks, resamples=200)
        self.assertEqual(found["added_1"]["p95"], {"ms": 5.0, "low": 5.0, "high": 5.0})
        self.assertTrue(found["added_1"]["meets_limit"])
        self.assertFalse(found["added_4"]["meets_limit"])


if __name__ == "__main__":
    unittest.main()
