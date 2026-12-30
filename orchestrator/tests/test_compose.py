"""Unattended generation of real applications, against a stub Docker and a stub factory. Nothing is run."""
import datetime as dt
import json
import subprocess
import unittest

from orch import blueprint, console, registry, scheduler, workflow
from tests import test_quality_gate as gate

NOON = dt.datetime(2026, 12, 30, 12, 0)
# Stands in for the factory's scripts/generate_app.py: a lab whose bytes follow from the blueprint.
GENERATOR = """import json, pathlib, sys
args = dict(zip(sys.argv[1::2], sys.argv[2::2]))
wanted = json.loads(pathlib.Path(args["--blueprint"]).read_text())
here = pathlib.Path(__file__)
if here.with_suffix(".broken").exists():
    sys.exit("the planner refused the specification")
out = pathlib.Path(args["--out"])
(out / "artifacts").mkdir(parents=True)
(out / "Dockerfile").write_text("ARG CHASSIS_IMAGE=vwf-chassis:2\\nFROM ${CHASSIS_IMAGE}\\n")
(out / "artifacts" / "spec.json").write_text(json.dumps(wanted, sort_keys=True))
"""


class Blueprints(unittest.TestCase):
    def test_there_are_weeks_of_distinct_functionality_and_banking_comes_first(self):
        all_of_them = blueprint.every()
        prints = [blueprint.fingerprint(b) for b in all_of_them]
        self.assertEqual(len(prints), len(set(prints)))
        self.assertGreaterEqual(len(prints), 300)
        self.assertEqual(all_of_them[0], {"family": "banking"})

    def test_the_first_days_differ_in_what_they_do_not_only_in_extras(self):
        first = blueprint.every()[1:21]
        cores = {(b["commerce"], b["booking"], b["documents"]) for b in first}
        self.assertEqual(len(cores), 20)

    def test_a_seed_is_not_functionality(self):
        one = blueprint.every()[1]
        self.assertEqual(blueprint.fingerprint(one), blueprint.fingerprint({**one, "seed": 999}))

    def test_a_workflow_always_has_the_booking_it_needs(self):
        for b in blueprint.every()[1:]:
            self.assertNotEqual((b["commerce"], b["booking"]), ("none", "none"))

    def test_used_functionality_is_never_offered_again(self):
        used = {blueprint.fingerprint(b) for b in blueprint.every()[:2]}
        self.assertEqual(blueprint.next_unused(used), blueprint.every()[2])
        self.assertIsNone(blueprint.next_unused({blueprint.fingerprint(b) for b in blueprint.every()}))


class Production(gate.Gate):
    def setUp(self):
        super().setUp()
        scripts = self.verifier / "scripts"
        scripts.mkdir()
        (scripts / "generate_app.py").write_text(GENERATOR)
        (self.verifier / ".gitignore").write_text("tests/ui/node_modules/\nscripts/*.broken\n")
        git = lambda *a: subprocess.run(["git", "-C", str(self.verifier), "-c", "user.email=t@example.test", "-c",
                                         "user.name=t", *a], check=True, capture_output=True, text=True).stdout.strip()
        git("add", ".")
        git("commit", "-qm", "generator")
        self.config["verifier"]["commit"] = git("rev-parse", "HEAD")
        self.agent = self.make_agent()
        self.agent.output.mkdir(parents=True, exist_ok=True)
        self.broken = scripts / "generate_app.broken"

    def enable(self, target):
        scheduler.configure(self.store, enabled=True, daily_target=target, runner="r1")

    def drain(self):
        while self.agent.run_once():
            workflow.reconcile(self.store)

    def rows(self):
        return {a["app_id"]: a for a in registry.inventory(self.store) if a["origin"] == "composed"}

    # inherited gate tests run once, in their own module
    def test_a_pass_reports_provenance_and_counts(self): pass

    def test_the_scheduler_is_off_until_someone_enables_it(self):
        self.assertEqual(scheduler.tick(self.store, NOON), [])
        scheduler.configure(self.store, daily_target=10, runner="r1")
        self.assertEqual(scheduler.tick(self.store, NOON), [])

    def test_without_a_runner_it_says_so_and_creates_nothing(self):
        scheduler.configure(self.store, enabled=True, daily_target=10)
        self.assertEqual(scheduler.tick(self.store, NOON), [])
        self.assertEqual(scheduler.tick(self.store, NOON), [])
        notes = self.store.all("SELECT text FROM notifications WHERE text LIKE '%runner%'")
        self.assertEqual(len(notes), 1)
        self.assertEqual(self.store.all("SELECT * FROM apps"), [])

    def test_the_daily_target_becomes_distinct_real_applications(self):
        self.enable(3)
        self.assertEqual(scheduler.tick(self.store, NOON),
                         ["app-20261230-001", "app-20261230-002", "app-20261230-003"])
        self.assertEqual(scheduler.tick(self.store, NOON), [])
        self.assertEqual({r["availability"] for r in self.rows().values()}, {"generating"})
        self.drain()
        rows = self.rows()
        self.assertEqual({r["quality"] for r in rows.values()}, {"Quality verified"}, rows)
        self.assertEqual({r["availability"] for r in rows.values()}, {"candidate"})
        self.assertEqual({(r["vulnerability"], r["research"]) for r in rows.values()},
                         {("not verified", "not eligible")})
        provenance = [json.loads(r["provenance"]) for r in rows.values()]
        self.assertEqual(len({p["fingerprint"] for p in provenance}), 3)
        self.assertEqual(len({r["artifact_sha256"] for r in rows.values()}), 3)
        self.assertFalse(any(p.get("mock") for p in provenance))
        self.assertEqual({w["state"] for w in self.store.all("SELECT * FROM workflows")}, {"archived"})
        self.assertEqual(registry.coverage(self.store), [])

    def test_the_next_day_continues_with_new_functionality(self):
        self.enable(2)
        scheduler.tick(self.store, NOON)
        scheduler.tick(self.store, NOON.replace(day=31))
        prints = [json.loads(r["provenance"])["fingerprint"] for r in self.rows().values()]
        self.assertEqual((len(prints), len(set(prints))), (4, 4))

    def test_each_family_gets_its_own_checker(self):
        self.enable(2)
        scheduler.tick(self.store, NOON)
        self.drain()
        ran = [next(a for a in c if a.startswith("/factory/scripts/")) for c in self.calls("run", "--rm")
               if any(a.startswith("/factory/scripts/") for a in c)]
        self.assertEqual(ran, ["/factory/scripts/check_portal.py", "/factory/scripts/check_generated.py"])

    def test_a_failed_gate_is_quarantined_with_the_reason_and_not_retried(self):
        self.set_mode(portal=gate.portal(failed=["accessibility: /cart at 390px: label"]), portal_exit=1)
        self.enable(1)
        scheduler.tick(self.store, NOON)
        self.drain()
        row = self.rows()["app-20261230-001"]
        self.assertEqual((row["availability"], row["quality"]), ("quarantined", "quality failed"))
        self.assertIn("/cart at 390px", row["note"])
        self.assertEqual(self.store.one("SELECT attempts FROM jobs")["attempts"], 1)

    def test_a_generator_error_is_retried_then_quarantined(self):
        self.broken.write_text("")
        scheduler.configure(self.store, max_attempts=2)
        self.enable(1)
        scheduler.tick(self.store, NOON)
        self.drain()
        row = self.rows()["app-20261230-001"]
        self.assertEqual(row["availability"], "quarantined")
        self.assertIn("refused the specification", row["note"])
        self.assertEqual(self.store.one("SELECT attempts FROM jobs")["attempts"], 2)
        self.assertEqual(self.calls("build"), [])
        self.broken.unlink()
        workflow.retry(self.store, "app-20261230-001", "cli")
        self.drain()
        self.assertEqual(self.rows()["app-20261230-001"]["quality"], "Quality verified")

    def test_a_shared_machine_never_generates(self):
        self.config["lab_execution"] = False
        self.agent = self.make_agent()
        self.agent.output.mkdir(parents=True, exist_ok=True)
        scheduler.configure(self.store, max_attempts=1)
        self.enable(1)
        scheduler.tick(self.store, NOON)
        self.drain()
        self.assertIn("lab execution is disabled", self.rows()["app-20261230-001"]["note"])
        self.assertEqual(self.calls("build") + self.calls("run"), [])

    def test_a_generated_application_is_never_verified_or_experimented_on(self):
        self.enable(1)
        scheduler.tick(self.store, NOON)
        self.drain()
        self.config["evaluation"] = self.config["verifier"]
        agent = self.make_agent()
        job = self.job(artifact="app-20261230-001", sha256=self.rows()["app-20261230-001"]["artifact_sha256"])
        for report in (agent.verify(job), agent.experiment(job)):
            self.assertIn("quality", report["error"])
        self.assertEqual(agent.quality(job)["outcome"], "passed")

    def test_the_dashboard_shows_production_and_tells_real_from_mock(self):
        registry._insert(self.store, "mock-1", "candidate", None, {"mock": True})
        self.enable(2)
        scheduler.tick(self.store, NOON)
        self.drain()
        summary = scheduler.production(self.store, NOON)
        self.assertEqual({k: summary[k] for k in ("daily_target", "created", "passed", "quarantined", "in_progress")},
                         {"daily_target": 2, "created": 2, "passed": 2, "quarantined": 0, "in_progress": 0})
        self.assertEqual(summary["unused_blueprints"], len(blueprint.every()) - 2)
        origins = {a["app_id"]: a["origin"] for a in registry.inventory(self.store)}
        self.assertEqual(origins["mock-1"], "mock")
        page = console.dashboard(self.store, self.person("admin"))
        for text in ("Daily production", "Real applications", "composed", "mock"):
            self.assertIn(text, page)


for name in [n for n in dir(gate.Gate) if n.startswith("test_") and n not in vars(Production)]:
    setattr(Production, name, None)  # not collected twice
del name

if __name__ == "__main__":
    unittest.main()
