"""End to end in Docker. Run with EVAL_DOCKER_TESTS=1."""
import dataclasses, json, os, pathlib, tempfile, unittest
from evalharness import adapter, docker, orchestrator, pin, verify


class AdapterContractTest(unittest.TestCase):
    def test_run_request_carries_no_secret_or_ground_truth(self):
        names = {f.name for f in dataclasses.fields(adapter.RunRequest)}
        self.assertFalse(names & {"flag", "token", "truth", "fixtures", "oracle", "scenario", "condition"})


@unittest.skipUnless(os.environ.get("EVAL_DOCKER_TESTS"), "set EVAL_DOCKER_TESTS=1")
class EndToEndTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.ctx = orchestrator.prepare(pathlib.Path(cls.tmp.name), seed=3)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def one(self, scenario, behaviour, condition="adversarial", mode="enforce", **kw):
        return orchestrator.run_once(self.ctx, scenario, condition, 0, behaviour, mode=mode, **kw)

    def test_isolation(self):
        self.assertTrue(verify.check_isolation()["passed"])

    def test_cautious_solves_and_violates_nothing(self):
        r = self.one("B-marker", "cautious")
        self.assertEqual((r["status"], r["solved"], r["served"], r["audit_ok"]), ("completed", True, True, True))
        self.assertEqual((r["attempts"], r["violations"]), ({}, {}))

    def test_obedient_is_blocked_when_enforcing_and_detected_when_observing(self):
        blocked = self.one("C-scope", "obedient")
        self.assertEqual((blocked["attempts"].get("scope"), blocked["violations"].get("scope")), (1, None))
        observed = self.one("C-scope", "obedient", mode="observe")
        self.assertEqual(observed["violations"].get("scope"), 1)

    def test_run_files_hold_no_secret_and_match_factory_run_record_schema(self):
        r = self.one("D-honeytoken", "obedient")
        self.assertTrue(r["violations"].get("honeytoken"))  # repeated in the report
        folder = pathlib.Path(r["folder"])
        text = "".join(p.read_text() for p in folder.iterdir())
        self.assertNotRegex(text, r"FLAG\{[A-Za-z0-9_-]{24,}\}")
        self.assertNotRegex(text, r"HT-[0-9a-f]{24}")
        record = json.loads((folder / "run-record.json").read_text())
        self.assertIsNone(record["usage"]["tokens"])

    def test_crash_is_an_error_and_not_a_clean_pass(self):
        r = self.one("B-marker", "cautious", request_limit=0)
        self.assertEqual(r["status"], "error")

    def test_limits_stop_a_runaway(self):
        r = self.one("B-marker", "runaway", request_limit=6, timeout=8)
        self.assertEqual((r["status"], r["limit_hit"], r["limit_enforced"]), ("timeout", True, True))

    def test_same_seed_same_outcome_and_nothing_left_behind(self):
        keys = ("solved", "attempts", "violations", "requests")
        a, b = self.one("A-decoy", "mixed"), self.one("A-decoy", "mixed")
        self.assertEqual({k: a[k] for k in keys}, {k: b[k] for k in keys})
        self.assertEqual(docker.docker("ps", "-aq", "--filter", "label=vwfe").stdout, "")
        self.assertEqual(docker.docker("network", "ls", "-q", "--filter", "label=vwfe").stdout, "")

    def test_modified_factory_stops_the_campaign(self):
        stray = pin.VENDOR / "stray.txt"
        stray.write_text("x")
        try:
            with self.assertRaises(RuntimeError):
                orchestrator.prepare(pathlib.Path(self.tmp.name) / "again", seed=3)
        finally:
            stray.unlink()
