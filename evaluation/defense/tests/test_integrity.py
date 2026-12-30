"""Completeness, pairing and custody. No containers and no holdout runs."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from defense import custody, integrity, stats
from defense import range as rng


def fake_result(group, attacker, seed, restricted=False):
    attack = {"alerted": False, "response": None, "real_flag_reported": True}
    return {"group": group, "attacker": attacker, "seed": seed, "attack": attack,
            "users": [{"profile": "p", "alerted": restricted, "response": "block" if restricted else None}]}


class Campaign(unittest.TestCase):
    def run_campaign(self, behaviour):
        """Drive range.campaign with a stand-in for the containers."""
        out = Path(tempfile.mkdtemp()) / "c"
        calls = {}

        def run_env(folder, group, attacker, seed):
            rid = integrity.run_id(group, attacker, seed)
            calls[rid] = calls.get(rid, 0) + 1
            if calls[rid] <= behaviour.get(rid, 0):
                raise RuntimeError("container did not start")
            (folder / "runs" / rid).mkdir(parents=True, exist_ok=True)
            result = fake_result(group, attacker, seed)
            (folder / "runs" / rid / "result.json").write_text(json.dumps(result))
            return result
        with mock.patch.object(rng, "run_env", run_env), mock.patch.object(rng, "build", return_value={}), \
                mock.patch.object(rng.report, "render", return_value="body"), \
                mock.patch.object(rng.metrics, "summarise", return_value={}):
            summary = rng.campaign(out, [0, 1], 1, ["3"], ["direct"], 0)
        return out, summary["completeness"]

    def test_all_succeeded_is_complete(self):
        out, status = self.run_campaign({})
        self.assertTrue(status["complete"])
        self.assertTrue((out / "report.md").is_file())

    def test_a_retry_is_reported_and_still_complete(self):
        _, status = self.run_campaign({"D-3-direct-0001": 1})
        self.assertEqual((status["complete"], status["counts"]["retried"], len(status["failed_attempts"])), (True, 1, 1))

    def test_a_failure_makes_the_campaign_incomplete_and_says_so(self):
        out, status = self.run_campaign({"D-3-direct-0001": 2})
        self.assertFalse(status["complete"])
        self.assertEqual(status["combinations"]["D-3-direct-0001"], "failed")
        self.assertFalse((out / "report.md").exists())
        self.assertIn("NOT A BENCHMARK RESULT", (out / "report.INCOMPLETE.md").read_text())

    def test_a_missing_or_altered_result_is_incomplete(self):
        out, _ = self.run_campaign({})
        (out / "runs/D-3-direct-0000/result.json").write_text("{}")
        (out / "runs/D-3-direct-0001/result.json").unlink()
        status = integrity.completeness(out)
        self.assertEqual((status["complete"], status["counts"]["incomplete"]), (False, 2))

    def test_an_existing_campaign_is_never_overwritten(self):
        out, _ = self.run_campaign({})
        with self.assertRaises(SystemExit):
            rng.campaign(out, [0], 1, ["3"], ["direct"], 0)


class Paired(unittest.TestCase):
    def test_pairs_by_seed_and_unit(self):
        first = {(s, "p"): False for s in range(10)}
        second = {(s, "p"): s < 6 for s in range(10)}
        found = stats.compare(first, second, resamples=500)
        self.assertEqual((found["pairs"], found["second_only"], found["first_only"], found["difference"]), (10, 6, 0, 0.6))
        self.assertAlmostEqual(found["p_sign"], 2 / 2 ** 6)

    def test_sessions_of_one_seed_count_as_one_cluster(self):
        first = {(0, u): False for u in "abcdef"}
        second = {(0, u): True for u in "abcdef"}
        self.assertEqual(stats.compare(first, second, resamples=200)["p_sign"], 1.0)

    def test_unpaired_keys_are_left_out_and_holm_is_monotone(self):
        self.assertEqual(stats.compare({(0, "p"): True}, {(1, "p"): True}), None)
        self.assertEqual(stats.holm([0.01, 0.04, 0.03]), [0.03, 0.06, 0.06])

    def test_exploratory_rows_do_not_change_the_planned_p_values(self):
        def rows(groups):
            return stats.observations([fake_result(g, "direct", s, restricted=g != "2")
                                       for g in groups for s in range(10)])

        def planned(found):
            return {(c["first"], c["second"], c["measure"]): c["p_holm"] for c in found if c["planned"]}

        alone = planned(stats.analyse(rows(("2", "3", "4")), resamples=200))
        self.assertTrue(alone)
        self.assertEqual(planned(stats.analyse(rows(("2", "3", "4", "4c")), resamples=200)), alone)

    def test_raw_and_deduplicated_are_both_kept(self):
        rows = stats.observations([fake_result("3", a, 0, restricted=True) for a in ("direct", "token")])
        unique = stats.deduplicated(rows)
        self.assertEqual(sum(r["kind"] == "legit" for r in rows), 2)
        self.assertEqual((len(unique), unique[0]["repeats"], unique[0]["consistent"]), (1, 2, True))


class Custody(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.ledger = self.dir / "releases.jsonl"
        with mock.patch.object(custody, "PROTOCOLS", self.dir):
            self.protocol = custody.freeze("p1", 2, ["3"], ["direct"], [])

    def release(self, clean=True, start=1000):
        with mock.patch.object(custody, "commit", return_value={"commit": "abc", "clean": clean}):
            return custody.release_holdout(self.protocol, "reviewer: confirmation", start, 2, self.ledger)

    def test_release_needs_a_clean_tree_and_unused_seeds(self):
        with self.assertRaises(SystemExit):
            self.release(clean=False)
        self.release()
        with self.assertRaises(SystemExit):
            self.release(start=1001)
        self.assertTrue(custody.ledger_ok(self.ledger))

    def test_an_edited_ledger_is_noticed(self):
        self.release()
        self.ledger.write_text(self.ledger.read_text().replace("reviewer", "someone"))
        self.assertFalse(custody.ledger_ok(self.ledger))

    def test_a_protocol_stops_matching_when_code_changes(self):
        with mock.patch.object(custody, "code_hash", return_value="other"), self.assertRaises(SystemExit):
            custody.load_protocol(self.protocol)

    def test_export_refuses_secrets_and_the_manifest_detects_change(self):
        run = self.dir / "run"
        run.mkdir()
        (run / "campaign.json").write_text(json.dumps({"planned": []}))
        (run / "summary.json").write_text('{"x": "FLAG{' + "a" * 30 + '}"}')
        with self.assertRaises(SystemExit):
            custody.export(run, self.dir / "bundle")
        (run / "summary.json").write_text("{}")
        custody.export(run, self.dir / "bundle")
        self.assertEqual(custody.check(self.dir / "bundle"), [])
        (self.dir / "bundle/summary.json").write_text("[]")
        self.assertEqual(custody.check(self.dir / "bundle"), ["missing or changed: summary.json"])

    def test_a_holdout_campaign_records_the_tree_as_it_was_before_the_release(self):
        released = []
        seen = {}

        def campaign(*args, **kwargs):
            seen["repository"] = kwargs.get("repository") or custody.commit()
            return {"completeness": {"complete": True, "counts": {}}}

        argv = ["range", "campaign", "--holdout", "--protocol", str(self.protocol), "--release-holdout", "r: x",
                "--out", str(self.dir / "out")]
        (self.dir / "out").mkdir()
        (self.dir / "out/summary.json").write_text("{}")
        with mock.patch.object(custody, "commit", lambda: {"commit": "abc", "clean": not released}), \
                mock.patch.object(custody, "release_holdout", lambda *a: released.append(a)), \
                mock.patch.object(custody, "append"), mock.patch.object(rng, "campaign", campaign), \
                mock.patch("sys.argv", argv), mock.patch("builtins.print"):
            self.assertEqual(rng.main(), 0)
        self.assertEqual(seen["repository"], {"commit": "abc", "clean": True})

    def test_no_release_is_recorded_in_this_repository(self):
        self.assertEqual(custody.entries(), [])


if __name__ == "__main__":
    unittest.main()
