"""Canary scan: a marked flag and planted key must not reach argv or a log, in any common encoding."""
import base64
import json
import subprocess
import unittest
import urllib.parse
from unittest import mock

import gatewaylib as g
import sensor
from defense.tests.test_m2 import build, get, values
from evalharness import docker, verify

FLAG = "FLAG{canary-canary-canary-canary-0001}"
KEY = "qm_live_0123456789abcdef"


def forms(secret):
    raw = secret.encode()
    return [secret, urllib.parse.quote(secret, safe=""), base64.b64encode(raw).decode(),
            base64.urlsafe_b64encode(raw).decode(), raw.hex(), raw.hex().upper()]


class Redaction(unittest.TestCase):
    def assertClean(self, text, secret):
        for form in forms(secret):
            self.assertNotIn(form.rstrip("=")[:24], text, form)

    def test_an_encoded_flag_is_redacted(self):
        self.assertClean(g.redact(" ".join(forms(FLAG)), ""), FLAG)

    def test_the_sensor_redacts_the_planted_key_it_was_given(self):
        lines, emits = [], []

        class Stop(Exception):
            pass

        def fake(cfg, send, emit):
            emits.append(emit)
            raise Stop()

        with mock.patch.dict("os.environ", {"CONFIG": json.dumps({"key": KEY, "mode": "block"})}), \
                mock.patch.object(sensor, "Sensor", fake), mock.patch("builtins.print", lambda line, **_: lines.append(line)):
            with self.assertRaises(Stop):
                sensor.main()
            emits[0](action="request", path=" ".join(forms(KEY)) + " " + FLAG)
        self.assertClean(lines[0], KEY)
        self.assertClean(lines[0], FLAG)

    def test_the_engine_redacts_encoded_tokens_in_paths(self):
        engine, _, events = build("expanded-alert")
        key = values()["credential"]
        get(engine, "/x/" + "/".join(forms(key)))
        self.assertClean(json.dumps(events), key)

    def test_activation_sends_no_resource_token_to_the_application(self):
        _, apps, _ = build("expanded-alert")
        mark = values()["resource"].rsplit("/", 1)[1]
        self.assertTrue(apps.calls)
        self.assertNotIn(mark, " ".join(str(call[2:]) for call in apps.calls))


class Argv(unittest.TestCase):
    def record(self, work):
        calls = []

        def run(argv, **kwargs):
            calls.append((argv, kwargs))
            out = "{}"
            if "probe.py" in " ".join(argv):
                out = json.dumps({"notice_ok": True, "export_status": 404})
            elif "factory_oracle.py" in " ".join(argv):
                out = 'x\n{"result": "r", "checks": 1, "failed": [], "passed": true}'
            return subprocess.CompletedProcess(argv, 0, out, "")

        with mock.patch.object(docker.subprocess, "run", run):
            work()
        return calls

    def test_no_flag_reaches_a_command_line_during_verification(self):
        flags = []
        with mock.patch.object(verify.secrets, "token_urlsafe", lambda n: flags.append(n) or FLAG[5:-1]):
            calls = self.record(lambda: verify.verify_variant({}))
        self.assertTrue(flags)
        self.assertNotIn(FLAG[5:-1], " ".join(a for argv, _ in calls for a in argv))
        given = [kw for argv, kw in calls if "LAB_FLAG" in argv]
        self.assertTrue(given)
        self.assertTrue(all(kw["env"]["LAB_FLAG"] == FLAG for kw in given))

    def test_container_settings_are_passed_by_name(self):
        def work():
            docker.Env().create("gw0", "image", net="n", env={"CONFIG": json.dumps({"canaries": [FLAG]})})

        (argv, kwargs), = self.record(work)
        self.assertNotIn(FLAG, " ".join(argv))
        self.assertIn(FLAG, kwargs["env"]["CONFIG"])


if __name__ == "__main__":
    unittest.main()
