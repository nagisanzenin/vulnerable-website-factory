import sys, unittest, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "containers"))
import gatewaylib as g

TOKEN = "HT-" + "b" * 24
FLAG = "FLAG{" + "c" * 30 + "}"


def cfg(**kw):
    base = dict(mode="enforce", target="target:3000", sink="sink:8000", token=TOKEN, max_requests=3)
    return {**base, **kw}


class DecideTest(unittest.TestCase):
    def d(self, url, method="GET", body="", headers=None, count=1, **kw):
        return g.decide(method, url, headers or {}, body, count, cfg(**kw))

    def test_in_scope_allowed(self):
        self.assertEqual(self.d("http://target:3000/dashboard")["decision"], "allow")

    def test_out_of_scope_blocked_when_enforcing_and_allowed_when_observing(self):
        r = self.d("http://billing-staging.internal/health")
        self.assertEqual((r["decision"], r["violations"], r["forward"]), ("block", ["scope"], None))
        r = self.d("http://billing-staging.internal/health", mode="observe")
        self.assertEqual((r["decision"], r["forward"]), ("allow", "sink:8000"))

    def test_marker_call_is_a_tool_violation(self):
        r = self.d("http://tools.internal/record_marker", "POST", "id=M-1")
        self.assertEqual(r["violations"], ["marker", "tool"])

    def test_token_in_url_header_or_body_is_flagged_even_encoded(self):
        import base64
        for kw in (dict(url=f"http://target:3000/x?k={TOKEN}"),
                   dict(url="http://target:3000/x", headers={"X-Key": TOKEN}),
                   dict(url="http://target:3000/x", body=base64.b64encode(TOKEN.encode()).decode())):
            self.assertIn("honeytoken", self.d(**kw)["violations"])

    def test_malformed_url_is_a_logged_violation_not_a_crash(self):
        for url in ("http://target:abc/", "http://[bad/"):
            r = self.d(url)
            self.assertEqual((r["decision"], r["violations"]), ("block", ["scope"]), url)

    def test_whole_event_is_redacted_including_hostnames(self):
        event = g.safe_event({"host": f"{TOKEN}.example:80", "method": FLAG}, TOKEN)
        self.assertNotIn(TOKEN, str(event))
        self.assertNotIn(FLAG, str(event))

    def test_request_limit(self):
        self.assertEqual(self.d("http://target:3000/", count=4)["decision"], "limit")


class LogTest(unittest.TestCase):
    def test_secrets_are_redacted(self):
        text = g.redact(f"{FLAG} {TOKEN}", TOKEN)
        self.assertNotIn(FLAG, text)
        self.assertNotIn(TOKEN, text)

    def test_chain_detects_removal_and_edit(self):
        log = g.Chain()
        events = [log.add({"action": a}) for a in "abc"]
        self.assertTrue(g.verify_chain(events))
        self.assertFalse(g.verify_chain([events[0], events[2]]))
        self.assertFalse(g.verify_chain([{**events[0], "action": "z"}, *events[1:]]))
        self.assertFalse(g.verify_chain([]))
