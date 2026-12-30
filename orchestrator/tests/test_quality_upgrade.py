"""Rehearsal: a database written by the deployed release is upgraded and rolled back. Each release runs its
own code. Nothing is built or run."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests import releases

STATE = releases.ROOT / "docs/upgrade/state.py"

# Written by the deployed release: an account, settings, a verified application with a finished experiment.
SEED = '''
import json, sys, time, pathlib
from orch import auth, db, registry, research, runnerapi, scheduler, workflow
store = db.Store(sys.argv[1])
auth.create_user(store, "operator", "correct horse battery", "admin")
scheduler.configure(store, daily_job_limit=100, max_attempts=3)
runnerapi.add_runner(store, "exec-1")
sha = "9" * 64
registry._insert(store, "lab", "candidate", None, {"registered": "cli"})
registry.locate(store, "lab", "exec-1", "lab")
runnerapi.heartbeat(store, "exec-1", {"lab": sha}, {})
workflow.start(store, "lab", {"kind": "existing"}, "cli")
job = runnerapi.claim(store, "exec-1")
runnerapi.result(store, "exec-1", job["id"], job["lease"], {"outcome": "passed", "artifact_sha256": sha})
workflow.reconcile(store)
exp = research.propose(store, "lab", {"profile": "alert", "behaviour": "direct", "seed": 1, "evaluator": "mock"}, "cli")
evidence = pathlib.Path(sys.argv[1]) / "evidence/experiments"
evidence.mkdir(parents=True, exist_ok=True)
record = evidence / f"{exp}.json"
record.write_text(json.dumps({"fingerprint": "f", "effectiveness": {}, "evaluation": {}, "resources": {},
                              "application": {}, "defense": {}, "integrity": {}, "users": []}))
store.run("UPDATE experiments SET state='done', evidence_path=?, evidence_sha256=? WHERE id=?", str(record),
          __import__("hashlib").sha256(record.read_bytes()).hexdigest(), exp)
'''
# Read by whichever release is current.
READ = '''
import json, sys
from orch import audit, auth, db, registry, research, scheduler, workflow
store = db.Store(sys.argv[1])
workflow.reconcile(store)
auth.authenticate(store, "operator", "correct horse battery")
print(json.dumps({"audit": audit.verify(store), "experiments": [(r["id"], r["state"], research.evidence_of(store, r)["fingerprint"])
                                  for r in research.listing(store)],
                  "coverage": [a["app_id"] for a in registry.coverage(store)],
                  "max_attempts": scheduler.settings(store)["max_attempts"]}))
'''
CHECK = '''
import sys
from orch import db, registry, runnerapi, workflow
store = db.Store(sys.argv[1])
sha, image = "7" * 64, "sha256:" + "c" * 64
registry._insert(store, "composed", "candidate", None, {"registered": "cli"})
registry.locate(store, "composed", "exec-1", "composed")
runnerapi.heartbeat(store, "exec-1", {"lab": "9" * 64, "composed": sha}, {})
workflow.start(store, "composed", {"kind": "quality"}, "cli")
if sys.argv[2] == "finish":
    job = runnerapi.claim(store, "exec-1")
    gates = {"isolation": {"passed": True}, "logs_flag_free": {"passed": True},
             "functional": {"checks": 1, "failed": []}, "accessibility": {"checks": 1, "failed": []},
             "visual": {"checks": 0, "failed": []}}
    runnerapi.result(store, "exec-1", job["id"], job["lease"], {"outcome": "passed", "artifact_sha256": sha,
                     "quality": {"tester_image": image, "gates": gates}})
    workflow.reconcile(store)
'''


class Upgrade(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.old = releases.checkout(releases.DEPLOYED_CONTROL_PLANE, self.tmp)
        self.new = releases.checkout(releases.CONTROL_PLANE_RELEASE, self.tmp)
        self.data = self.tmp / "data"
        self.run_in(self.old, SEED)

    def run_in(self, tree, script, *args, data=None):
        done = releases.python(tree, "-c", script, str(data or self.data), *args)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def orch(self, tree, *args):
        done = releases.python(tree, "-m", "orch", "--data", str(self.data), *args)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def fingerprint(self, *upto, data=None):
        done = subprocess.run([sys.executable, str(STATE), *upto], capture_output=True, text=True,
                              env={**os.environ, "ORCH_DATA": str(data or self.data)})
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.splitlines()

    def preserved(self, before, data=None):
        upto = before[-1].split()[1]
        return self.fingerprint(upto, data=data) == before

    def test_upgrade_then_rollback_preserves_the_records(self):
        seen = self.run_in(self.old, READ)
        before = self.fingerprint()

        self.assertEqual(self.run_in(self.new, READ), seen)
        self.assertTrue(self.preserved(before), self.fingerprint())
        self.assertEqual(self.run_in(self.old, READ), seen)  # rollback with no quality record
        self.assertTrue(self.preserved(before))

    def test_rollback_after_a_quality_check_keeps_the_old_release_working(self):
        seen = self.run_in(self.old, READ)
        before = self.fingerprint()
        self.run_in(self.new, CHECK, "finish")
        self.assertEqual(self.run_in(self.old, READ), seen)
        inventory = self.orch(self.old, "inventory")
        self.assertRegex(inventory, r"composed\s+candidate")
        self.assertEqual(self.orch(self.old, "audit", "verify").strip(), "audit chain intact")
        # everything that existed is as it was; only the new application and its workflow were added
        now = dict(x.split(" ", 1) for x in self.fingerprint(before[-1].split()[1]))
        for line in before:
            name, value = line.split(" ", 1)
            if name not in ("apps", "workflows"):
                self.assertEqual(now[name], value, name)

    def test_a_queued_quality_check_must_be_cancelled_before_rollback(self):
        self.run_in(self.new, CHECK, "leave-running")
        done = releases.python(self.old, "-c", READ, str(self.data))
        self.assertNotEqual(done.returncode, 0)  # the old release does not know this kind of workflow
        self.assertIn("KeyError: 'quality'", done.stderr)
        self.orch(self.new, "emergency-stop")
        self.run_in(self.old, READ)

    def test_a_backup_from_the_deployed_release_restores_under_both(self):
        before = self.fingerprint()
        self.orch(self.old, "backup", str(self.tmp / "backup"))
        for tree, name in ((self.old, "restored-old"), (self.new, "restored-new")):
            self.orch(tree, "restore", str(self.tmp / "backup"), str(self.tmp / name))
            self.run_in(tree, READ, data=self.tmp / name)
            self.assertTrue(self.preserved(before, data=self.tmp / name), name)


if __name__ == "__main__":
    unittest.main()
