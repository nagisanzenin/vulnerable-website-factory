import datetime as dt
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from orch import auth, db, jobs, registry, runnerapi, scheduler, workflow

PY = sys.executable


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.store = db.Store(self.root / "data")

    def lab(self, name="lab", text="one"):
        folder = self.root / name
        folder.mkdir(exist_ok=True)
        (folder / "app.js").write_text(text)
        return folder

    def person(self, role, name=None):
        name = name or f"{role}-user"
        auth.create_user(self.store, name, "correct horse battery", role)
        return auth.authenticate(self.store, name, "correct horse battery")

    def command(self, code, key="k", **over):
        return jobs.submit(self.store, "command", key, {"argv": [PY, "-c", code]}, **over)

    def state(self, job):
        return jobs.get(self.store, job)["state"]


class Registry(Base):
    def test_an_identity_is_immutable_and_never_reused_even_after_archiving(self):
        registry.register(self.store, "a-1", self.lab(), {"by": "test"})
        registry.archive(self.store, "a-1", "gone")
        with self.assertRaises(registry.Refused):
            registry.register(self.store, "a-1", self.lab(), {})
        registry.reserve(self.store, "old-2", "archived elsewhere")
        with self.assertRaises(registry.Refused):
            registry.register(self.store, "old-2", self.lab(), {})

    def test_only_verified_apps_with_their_artifact_intact_count(self):
        for name in ("good", "candidate", "changed", "missing"):
            registry.register(self.store, name, self.lab(name), {})
        for name in ("good", "changed", "missing"):
            registry.record_verification(self.store, name, True, {}, 1.0)
        (self.root / "changed/app.js").write_text("two")
        (self.root / "missing/app.js").unlink()
        (self.root / "missing").rmdir()
        found = {a["app_id"]: a["availability"] for a in registry.inventory(self.store)}
        self.assertEqual(found, {"good": "verified", "candidate": "candidate", "changed": "changed", "missing": "missing"})
        self.assertEqual([a["app_id"] for a in registry.coverage(self.store)], ["good"])

    def test_a_failed_verification_rejects(self):
        registry.register(self.store, "bad", self.lab(), {})
        registry.record_verification(self.store, "bad", False, {"why": "oracle"}, 1.0)
        self.assertEqual(registry.coverage(self.store), [])
        self.assertEqual(registry.inventory(self.store)[0]["availability"], "rejected")

    def test_importing_the_old_registry_claims_no_verification(self):
        legacy, archive = self.root / "registry.json", self.root / "archive"
        self.lab("here")
        legacy.write_text(json.dumps({"labs": [{"id": "here", "status": "built"}, {"id": "nowhere", "status": "built"}]}))
        archive.mkdir()
        (archive / "x.json").write_text(json.dumps({"registry_row": {"id": "dead-1"}}))
        registry.import_legacy(self.store, legacy, [self.root], archive)
        found = {a["app_id"]: a["availability"] for a in registry.inventory(self.store)}
        self.assertEqual(found, {"here": "candidate", "nowhere": "missing", "dead-1": "archived"})
        self.assertEqual(registry.coverage(self.store), [])


class Queue(Base):
    def test_success_failure_and_bounded_retries(self):
        good = self.command("print('hi')", "good")
        bad = self.command("raise SystemExit(3)", "bad", max_attempts=2)
        jobs.drain(self.store)
        self.assertEqual((self.state(good), self.state(bad)), ("succeeded", "failed"))
        self.assertEqual(jobs.get(self.store, bad)["attempts"], 2)

    def test_a_duplicate_of_live_or_successful_work_is_not_added(self):
        first = self.command("pass")
        self.assertEqual(self.command("pass"), first)
        jobs.drain(self.store)
        self.assertEqual(self.command("pass"), first)

    def test_timeout_and_cancel_stop_the_process(self):
        slow = self.command("import time; time.sleep(60)", "slow", timeout_s=1, max_attempts=1)
        started = time.monotonic()
        jobs.drain(self.store)
        self.assertLess(time.monotonic() - started, 15)
        self.assertIn("timeout", jobs.get(self.store, slow)["error"])
        other = self.command("import time; time.sleep(60)", "other")
        runner = threading.Thread(target=jobs.drain, args=(self.store,))
        runner.start()
        while self.state(other) != "running":
            time.sleep(0.05)
        jobs.cancel(self.store, other)
        runner.join(15)
        self.assertEqual(self.state(other), "cancelled")

    def test_memory_limit_applies(self):
        job = self.command("x = bytearray(900_000_000)", memory_mb=200, max_attempts=1)
        jobs.drain(self.store)
        self.assertEqual(self.state(job), "failed")

    def test_concurrency_limit(self):
        for n in range(3):
            self.command("pass", str(n))
        self.assertIsNotNone(jobs.claim(self.store, limit=2))
        self.assertIsNotNone(jobs.claim(self.store, limit=2))
        self.assertIsNone(jobs.claim(self.store, limit=2))

    def test_crash_recovery_requeues_then_fails(self):
        job = self.command("pass", max_attempts=2)
        for expected in ("pending", "failed"):
            jobs.claim(self.store)
            self.assertEqual(jobs.recover(self.store, now=time.time()), 0)  # the lease is still fresh
            self.assertEqual(jobs.recover(self.store, now=time.time() + jobs.LEASE_S + 1), 1)
            self.assertEqual(self.state(job), expected)


NOON = dt.datetime(2026, 12, 29, 12, 0)


class Scheduling(Base):
    def count(self):
        return len(jobs.listing(self.store))

    def test_disabled_by_default(self):
        self.assertFalse(scheduler.settings(self.store)["enabled"])
        self.assertEqual(scheduler.tick(self.store, NOON), [])

    def test_target_window_maintenance_and_pause(self):
        runnerapi.add_runner(self.store, "r1")
        scheduler.configure(self.store, runner="r1", enabled=True, daily_target=2, window=["09:00", "17:00"],
                            maintenance=[["12:00", "13:00"]])
        self.assertEqual(scheduler.tick(self.store, NOON), [])
        self.assertEqual(scheduler.tick(self.store, NOON.replace(hour=8)), [])
        self.assertEqual(len(scheduler.tick(self.store, NOON.replace(hour=14))), 2)
        self.assertEqual(scheduler.tick(self.store, NOON.replace(hour=15)), [])
        scheduler.configure(self.store, paused=True)
        self.assertEqual(scheduler.tick(self.store, NOON.replace(day=30, hour=14)), [])
        self.assertFalse(scheduler.may_run(self.store, NOON.replace(hour=14)))

    def test_bad_settings_are_rejected(self):
        for bad in ({"daily_target": -1}, {"concurrency": 0}, {"window": ["9", "x"]}, {"nope": 1}):
            with self.assertRaises(ValueError):
                scheduler.configure(self.store, **bad)


class Workflow(Base):
    def run_all(self):
        jobs.drain(self.store)

    def test_stops_for_approval_then_completes_and_keeps_evidence_apart(self):
        workflow.start(self.store, "app-1")
        self.run_all()
        self.assertEqual(workflow.get(self.store, "app-1")["state"], "awaiting_approval")
        with self.assertRaises(workflow.Refused):
            workflow.approve(self.store, "app-1", "reviewer")  # a typed name authorises nothing
        workflow.approve(self.store, "app-1", self.person("approver"))
        self.run_all()
        self.assertEqual(workflow.get(self.store, "app-1")["state"], "archived")
        evidence = list((self.store.evidence / "app-1").iterdir())
        self.assertTrue(evidence)
        self.assertNotIn(self.store.artifacts, evidence[0].parents)
        self.assertEqual(registry.coverage(self.store), [])
        self.assertEqual(registry.inventory(self.store)[0]["availability"], "mock")
        self.assertGreaterEqual({b["stage"] for b in self.store.all("SELECT stage FROM timings")},
                                {"generate", "verify", "evaluate"})

    def test_failed_verification_stops_everything(self):
        workflow.start(self.store, "app-2", {"mock_fail": "verify"})
        self.run_all()
        self.assertEqual(workflow.get(self.store, "app-2")["state"], "failed")
        self.assertEqual(registry.coverage(self.store), [])
        with self.assertRaises(workflow.Refused):
            workflow.approve(self.store, "app-2", self.person("approver"))
        kinds = {j["key"].rsplit(":", 1)[1] for j in jobs.listing(self.store)}
        self.assertEqual(kinds, {"plan", "generate", "verify"})

    def test_cancelling_a_job_cancels_its_workflow(self):
        workflow.start(self.store, "app-3")
        jobs.cancel(self.store, jobs.listing(self.store)[0]["id"])
        workflow.reconcile(self.store)
        self.assertEqual(workflow.get(self.store, "app-3")["state"], "cancelled")

    def test_stages_run_wherever_the_worker_was_started(self):
        before = os.getcwd()
        self.addCleanup(os.chdir, before)
        os.chdir(self.root)
        workflow.start(self.store, "app-4")
        jobs.drain(self.store)
        self.assertEqual(workflow.get(self.store, "app-4")["state"], "awaiting_approval")

    def test_campaign_completeness(self):
        self.store.campaign("c1", planned=3, succeeded=2, failed=1)
        self.assertEqual(self.store.all("SELECT complete FROM campaigns")[0]["complete"], 0)


class Backup(Base):
    def test_a_backup_restores_identities_jobs_and_evidence(self):
        from orch import backup
        workflow.start(self.store, "app-b")
        jobs.drain(self.store)
        backup.create(self.store, self.root / "bk")
        restored = db.Store(backup.restore(self.root / "bk", self.root / "restored"))
        self.assertEqual(restored.all("SELECT app_id FROM apps")[0]["app_id"], "app-b")
        self.assertTrue((restored.evidence / "app-b/verification.json").is_file())
        (self.root / "bk/state.db").write_bytes(b"broken")
        with self.assertRaises(ValueError):
            backup.restore(self.root / "bk", self.root / "again")
