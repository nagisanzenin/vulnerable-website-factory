"""The application quality rubric: what a specification says, and what a recorded check run shows."""
import json
import unittest
from pathlib import Path

from orch import quality

HERE = Path(__file__).resolve().parent.parent
FACTORY = HERE.parent / "vulnerable-website-factory"
RECORDED = HERE / "quality" / "recorded"
SHARED = HERE.parent / "factory-modernization"
PILOT = HERE / "quality" / "northgate-pilot.spec.json"
EVIDENCE = HERE.parent / "m1.1-review" / "evidence" / "verify" / "portal-secure.json"


def gate(*names, passed=True, failed=()):
    return {"passed": passed, "failed": list(failed), "results": {"functional": {"passed": list(names)}}}


def rubric(*criteria):
    return {"tiers": ["standard", "advanced"], "criteria": [
        {"id": i, "area": "a", "tier": t, "title": i, "spec": s, "checks": c} for i, t, s, c in criteria]}


ROLES = ("roles", "standard", {"min": ["roles", 2]}, ["^customer cannot open /staff$", "^officer can open /staff$"])
AUDIT = ("audit", "advanced", {"has": ["administration", "audit-log"]}, ["^actions are in the audit log$"])


class Scoring(unittest.TestCase):
    def test_a_specification_alone_is_never_checked(self):
        got = quality.evaluate(rubric(ROLES), {"roles": ["a", "b"]})
        self.assertEqual((got["tier_specified"], got["tier_checked"]), ("standard", None))
        self.assertEqual(got["independently_verified"], "no independent review is recorded")

    def test_every_named_check_must_pass_in_a_clean_run(self):
        spec, both = {"roles": ["a", "b"]}, ("customer cannot open /staff", "officer can open /staff")
        self.assertEqual(quality.evaluate(rubric(ROLES), spec, gate(*both))["tier_checked"], "standard")
        for run in (gate(both[0]), gate(*both, passed=False), gate(*both, failed=["x"]), {"passed": True}):
            self.assertIsNone(quality.evaluate(rubric(ROLES), spec, run)["tier_checked"], run)

    def test_tiers_are_cumulative_and_pages_alone_reach_none(self):
        pages = {"pages": [f"/p{n}" for n in range(40)]}
        std = quality.load_rubric()
        self.assertIsNone(quality.evaluate(std, pages)["tier_specified"])
        only_audit = {"administration": ["audit-log"]}
        self.assertIsNone(quality.evaluate(rubric(ROLES, AUDIT), only_audit)["tier_specified"])

    def test_a_criterion_without_a_check_can_never_be_checked(self):
        free = ("x", "standard", {"has": ["data", "synthetic"]}, [])
        got = quality.evaluate(rubric(free), {"data": {"synthetic": True}}, gate("anything"))
        self.assertEqual((got["tier_specified"], got["tier_checked"]), ("standard", None))

    def test_the_rubric_covers_every_area_in_every_tier_it_names(self):
        loaded = quality.load_rubric()
        self.assertEqual(loaded["tiers"], ["standard", "advanced", "enterprise"])
        self.assertEqual({c["area"] for c in loaded["criteria"]}, {
            "pages", "workflows", "authentication", "authorization", "administration", "data", "audit", "usability"})
        self.assertEqual({c["tier"] for c in loaded["criteria"]}, set(loaded["tiers"]))
        self.assertEqual(len({c["id"] for c in loaded["criteria"]}), len(loaded["criteria"]))

    def test_a_declared_approval_counts_as_a_workflow_with_an_approver(self):
        planned = {"routes": [{"method": "GET", "path": "/a"}], "modules": [],
                   "approvals": [{"id": "refund", "subject": "s", "requester": "agent", "approver": "admin"}]}
        got = quality.evaluate(quality.load_rubric(), planned)
        row = next(c for c in got["criteria"] if c["id"] == "separation-of-duties")
        self.assertEqual((row["specified"], row["checked"]), (True, False))


class Pilot(unittest.TestCase):
    def test_the_pilot_is_specified_as_advanced(self):
        got = quality.evaluate(quality.load_rubric(), json.loads(PILOT.read_text(encoding="utf-8")))
        self.assertEqual(got["tier_specified"], "advanced")

    @unittest.skipUnless(EVIDENCE.is_file(), "the recorded gate run is not here")
    def test_the_recorded_gate_run_checks_advanced_but_not_enterprise(self):
        got = quality.evaluate(quality.load_rubric(), json.loads(PILOT.read_text(encoding="utf-8")),
                               json.loads(EVIDENCE.read_text(encoding="utf-8")))
        self.assertEqual(got["tier_checked"], "advanced")


@unittest.skipUnless(FACTORY.is_dir(), "the factory checkout is not here")
class Replay(unittest.TestCase):
    def replay(self, name):
        return quality.replay(FACTORY, RECORDED / f"{name}.requirement.txt", RECORDED / f"{name}.response.json")

    def test_a_recorded_response_is_validated_by_the_factory_and_scored(self):
        result, spec = self.replay("summit-outdoor")
        self.assertEqual(result["status"], "planned")
        got = quality.evaluate(quality.load_rubric(), spec)
        self.assertIsNone(got["tier_specified"])
        missed = {c["id"] for c in got["criteria"] if c["specified"] is False and c["tier"] == "standard"}
        self.assertEqual(missed, {"isolation"})

    def test_banking_modules_are_refused_by_the_composer(self):
        result, spec = self.replay("harbour-bank")
        self.assertIsNone(spec)
        self.assertIn("unsupported module: accounts is not served by composition", result["error"])


@unittest.skipUnless((SHARED / "scripts" / "access_spec.py").is_file(),
                     "a factory checkout with access declarations is not here")
class AccessDeclarations(unittest.TestCase):
    def test_a_specification_can_now_state_who_may_do_what(self):
        result, spec = quality.replay(SHARED, RECORDED / "summit-outdoor.requirement.txt",
                                      RECORDED / "summit-outdoor-staffed.response.json")
        self.assertEqual(result["status"], "planned", result)
        got = quality.evaluate(quality.load_rubric(), spec)
        self.assertEqual((got["tier_specified"], got["tier_checked"]), ("standard", None))
        stated = {c["id"] for c in got["criteria"] if c["specified"]}
        self.assertLessEqual({"isolation", "roles", "server-authorization", "separation-of-duties", "user-admin",
                              "audit-log", "account-recovery", "second-factor", "session-control"}, stated)


if __name__ == "__main__":
    unittest.main()
