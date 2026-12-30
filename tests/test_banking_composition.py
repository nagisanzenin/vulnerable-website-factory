#!/usr/bin/env python3
"""Composing the banking application from a planner specification. Replays a hand-written planner
response through the real planner and composer, then drives the composed handlers in-process
(tests/portal_probe.js). Nothing is served, built or rendered; runtime behaviour is checked by
scripts/check_portal.py on a lab host (references/29-composed-banking-verification.md)."""
from __future__ import annotations

import copy
import json
import shlex
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import compose_app  # noqa: E402
import new_lab  # noqa: E402
import plan_app  # noqa: E402

sys.path.insert(0, str(ROOT / "tests"))
from test_foundation import node  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "banking"
REQUIREMENT = (FIXTURES / "northgate.requirement.txt").read_text(encoding="utf-8").strip()
RESPONSE = json.loads((FIXTURES / "northgate.response.json").read_text(encoding="utf-8"))
GOLDEN = json.loads((ROOT / "tests" / "fixtures" / "foundation" / "northgate-access.json").read_text(encoding="utf-8"))

MATRIX = """
    const roles = JSON.parse(args[1]);
    process.stdout.write(JSON.stringify(probe.matrix(require(args[0]), roles)));
"""


def plan(tmp: Path, response: dict, requirement: str = REQUIREMENT) -> dict:
    recorded = tmp / "response.json"
    recorded.write_text(json.dumps(response), encoding="utf-8")
    return plan_app.plan(requirement, tmp / "planned", agent_cmd=f"cp {shlex.quote(str(recorded))} {{workdir}}/plan.json",
                         corrections=0)


def composed(tmp: Path, response: dict = RESPONSE) -> Path:
    result = plan(tmp, response)
    if result["status"] != "planned":
        raise AssertionError(result)
    return compose_app.compose(tmp / "planned" / "spec.json", tmp / "app")


def files(lab: Path) -> dict[str, str]:
    return {p.relative_to(lab).as_posix(): p.read_text(encoding="utf-8")
            for top in ("src", "public") for p in sorted((lab / top).rglob("*")) if p.is_file()}


class Temporary(unittest.TestCase):
    def setUp(self):
        made = tempfile.TemporaryDirectory()
        self.addCleanup(made.cleanup)
        self.tmp = Path(made.name)


class PlanningTests(Temporary):
    def test_the_recorded_specification_is_planned(self):
        result = plan(self.tmp, RESPONSE)
        self.assertEqual(result["status"], "planned", result)

    def test_banking_transfers_are_not_refused_once_composed(self):
        result = plan(self.tmp, RESPONSE, REQUIREMENT + " Each payment is a bank transfer.")
        self.assertEqual(result["status"], "planned", result)

    def test_the_default_planner_prompt_offers_no_banking_modules(self):
        registry = compose_app.load_registry()
        default = plan_app.planner_context(registry)
        offered = {m["id"] for m in default["composable_modules"]}
        self.assertFalse(offered & {"accounts", "payees", "transfers", "statements"})
        self.assertIn("Bank transfers", " ".join(default["limitations"]))
        with_access = plan_app.planner_context(registry, access=True)
        self.assertLessEqual({"accounts", "payees", "transfers", "statements"},
                             {m["id"] for m in with_access["composable_modules"]})


class RefusalTests(Temporary):
    def refused(self, mutate) -> str:
        spec = plan_app.expand_spec(copy.deepcopy(RESPONSE["spec"]))
        mutate(spec)
        return "\n".join(plan_app.validate_plan(spec, compose_app.load_registry()))

    def role(self, spec: dict, name: str) -> dict:
        return next(r for r in spec["roles"] if r["name"] == name)

    def test_the_recorded_specification_is_valid(self):
        self.assertEqual(self.refused(lambda s: None), "")

    def test_what_composition_would_ignore_or_weaken_is_refused(self):
        cases = {
            "needs roles": lambda s: s.pop("roles"),
            "needs approvals": lambda s: s.pop("approvals"),
            "needs the reports module": lambda s: s.update(modules=[m for m in s["modules"] if m != "reports"],
                                                          routes=[r for r in s["routes"] if r["owner"] != "reports"]),
            "cannot be combined with catalog": lambda s: s["modules"].append("catalog"),
            "dataset": lambda s: s.update(dataset={"accounts": 3}),
            "page_size": lambda s: s.update(config={"listing": {"page_size": 25}}),
            "unsupported approval": lambda s: s["approvals"][0].update(id="payroll"),
            "requester": lambda s: s["approvals"][0].update(requester="admin"),
            "only the approver": lambda s: self.role(s, "admin")["permissions"].append("transfers.decide"),
            "hold transfers.decide": lambda s: s["approvals"][0].update(approver="admin"),
            "transfers.decide needs queue.read": lambda s: self.role(s, "officer")["permissions"].remove("queue.read"),
            "customers.freeze needs customers.read":
                lambda s: self.role(s, "officer")["permissions"].remove("customers.read"),
            "cannot hold the staff permission":
                lambda s: self.role(s, "owner")["permissions"].append("transfers.decide"),
            "needs at least one permission": lambda s: s["roles"].append(
                {"name": "idle", "label": "Idle", "kind": "staff", "permissions": []}),
            "account_name": lambda s: self.role(s, "officer").update(account_name=7),
            "unsupported permission": lambda s: self.role(s, "officer")["permissions"].append("ledger.write"),
        }
        for expected, mutate in cases.items():
            with self.subTest(expected):
                self.assertIn(expected, self.refused(mutate))

    def test_an_application_without_banking_still_refuses_access_declarations(self):
        plan_dir = ROOT / "tests" / "fixtures" / "foundation"
        spec = plan_app.expand_spec(json.loads((plan_dir / "retail.plan.json").read_text(encoding="utf-8"))["spec"])
        spec.update(presentation=plan_app.PLACEHOLDER_PRESENTATION, roles=RESPONSE["spec"]["roles"][:1])
        path = self.tmp / "spec.json"
        path.write_text(json.dumps(spec), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "composition does not apply roles"):
            compose_app.compose(path, self.tmp / "out")


class ArtifactTests(Temporary):
    def test_is_the_secure_northgate_application(self):
        lab = composed(self.tmp)
        dockerfile = (lab / "Dockerfile").read_text(encoding="utf-8")
        self.assertNotIn("LAB_VARIANT", dockerfile)  # there is no variant to ask for
        self.assertNotIn("select-variant", dockerfile)
        self.assertIn('CMD ["/chassis/lib/boot.sh", "node"', dockerfile)  # the flag leaves the environment
        self.assertFalse((lab / "oracle").exists())
        self.assertEqual(list((lab / "src" / "slots").iterdir()), [])
        for name, text in files(lab).items():
            self.assertNotRegex(text, r"\{\{[a-z_]+\}\}", name)
        reference = self.tmp / "northgate-lab"
        new_lab.generate(reference, "V04", "banking", "easy", tier="standard", seed=1)
        ours, theirs = files(lab), files(reference)
        # Generation also leaves the challenge slot and three generic scaffold views that banking never renders.
        self.assertEqual(set(theirs) - set(ours), {"src/slots/record-read.secure.js", "src/views/dashboard.ejs",
                                                   "src/views/record.ejs", "src/views/record-panel.ejs"})
        self.assertEqual(set(ours) - set(theirs), set())
        differing = {name for name in ours if ours[name] != theirs[name]}
        # The statement read is inline rather than a slot; the access file says the same thing in other bytes.
        self.assertEqual(differing, {"src/app.js", "src/portal/access.json"})
        self.assertEqual(json.loads(ours["src/portal/access.json"]), json.loads(theirs["src/portal/access.json"]))
        record = json.loads((lab / "artifacts" / "app-spec.json").read_text(encoding="utf-8"))
        self.assertEqual(record["source_sha256"], new_lab.source_hash(lab))
        self.assertEqual(record["access"]["approvals"], RESPONSE["spec"]["approvals"])

    def test_is_reproducible(self):
        hashes = set()
        for name in ("a", "b"):
            (self.tmp / name).mkdir()
            hashes.add(new_lab.source_hash(composed(self.tmp / name)))
        self.assertEqual(len(hashes), 1)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class ComposedAuthorizationTests(Temporary):
    def test_matches_the_capture_of_northgate_before_the_foundation(self):
        lab = composed(self.tmp)
        made = node(MATRIX, str(lab / "src" / "app.js"), json.dumps(["owner", "officer", "admin"]))
        self.assertEqual(made["access"], GOLDEN["access"])
        self.assertEqual(made["nav"], GOLDEN["nav"])
        self.assertEqual(made["staff"], GOLDEN["staff"])
        self.assertEqual(made["schema"], GOLDEN["schema"])

    def test_follows_the_declarations_not_the_role_names(self):
        response = copy.deepcopy(RESPONSE)
        spec = response["spec"]
        _, officer, admin = spec["roles"]
        officer.update(name="controller", label="Controller")
        admin.update(name="steward", label="Steward")
        officer["permissions"].remove("customers.freeze")
        spec["roles"].append({"name": "auditor", "label": "Auditor", "kind": "staff", "permissions": ["audit.read"]})
        spec["approvals"][0]["approver"] = "controller"
        lab = composed(self.tmp, response)
        made = node(MATRIX, str(lab / "src" / "app.js"), json.dumps(["owner", "controller", "steward", "auditor"]))
        access = made["access"]

        def allowed(key):
            return {role for role, got in access[key].items() if not got.startswith(("404", "302 /login"))}

        self.assertEqual(allowed("post /staff/transfers/:id/approve"), {"controller"})
        self.assertEqual(allowed("post /staff/customers/:id/freeze"), set())
        self.assertEqual(allowed("get /admin/users"), {"steward"})
        self.assertEqual(allowed("get /admin/audit"), {"steward", "auditor"})
        self.assertEqual(allowed("get /accounts"), {"owner"})
        self.assertEqual(access["get /dashboard"]["auditor"], "302 /admin/audit")
        self.assertEqual({row["email"] for row in made["staff"]},
                         {"controller@northgate.example", "steward@northgate.example", "auditor@northgate.example"})
        self.assertNotIn("officer", json.dumps(made["nav"]) + json.dumps(access))


if __name__ == "__main__":
    unittest.main()
