"""The operator scripts for one research cycle, with a stub runner and a stub Docker. Nothing runs a lab."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from orch import db, jobs

ROOT = Path(__file__).resolve().parent.parent
CYCLE = ROOT / "deploy/runner/one_cycle.sh"
RECORD = ROOT / "deploy/vps/cycle_record.py"

ORCH_STUB = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
cfg = next(a for a in sys.argv if a.endswith(".json"))
command = sys.argv[1]
with open(os.environ["STUB_LOG"], "a") as log:
    log.write(json.dumps([command, json.loads(Path(cfg).read_text())["lab_execution"]]) + "\n")
if command == "runner-check":
    sys.exit(int(os.environ.get("STUB_NOT_READY", "0")))
ran = os.environ.get("STUB_RAN", "true,true,false,true").split(",")
done = sum(1 for line in open(os.environ["STUB_LOG"]) if line.startswith('["runner-agent"')) - 1
print(json.dumps({"ran": ran[done] == "true"}))
'''
DOCKER_STUB = r'''#!/bin/sh
case "$1 $2" in
  "ps -a") printf '%s' "$STUB_CONTAINERS" ;;
  "events "*) exec true ;;
esac
'''


class OneCycle(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for name, text in (("orch", ORCH_STUB), ("docker", DOCKER_STUB)):
            (self.tmp / name).write_text(text)
            (self.tmp / name).chmod(0o755)
        commits = {}
        for name in ("verifier", "evaluation"):
            repo = self.tmp / name
            git = lambda *a: subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *a],
                                            check=True, capture_output=True, text=True).stdout.strip()
            repo.mkdir()
            git("init", "-q")
            git("commit", "-q", "--allow-empty", "-m", "x")
            commits[name] = {"path": str(repo), "commit": git("rev-parse", "HEAD")}
        self.commits = commits
        self.config = self.tmp / "runner.json"
        self.write_config(False)

    def write_config(self, enabled: bool):
        self.config.write_text(json.dumps({"name": "exec-1", "lab_execution": enabled, **self.commits}) + "\n")

    def run_cycle(self, answers: str, **extra):
        log = self.tmp / "stub.log"
        log.write_text("")
        env = {**os.environ, "PATH": f"{self.tmp}:{os.environ['PATH']}", "ORCH_CMD": str(self.tmp / "orch"),
               "ORCH_DIR": str(ROOT), "OUT": str(self.tmp / "out"), "STUB_LOG": str(log), "STUB_CONTAINERS": "",
               "VERIFIER_COMMIT": self.commits["verifier"]["commit"],
               "EVALUATION_COMMIT": self.commits["evaluation"]["commit"], **extra}
        before = self.config.read_bytes()
        done = subprocess.run(["bash", str(CYCLE), str(self.config)], input=answers, env=env, capture_output=True,
                              text=True, timeout=60)
        self.assertEqual(self.config.read_bytes(), before, "the configuration must be restored byte for byte")
        return done, [json.loads(line) for line in log.read_text().splitlines()]

    def test_four_single_job_runs_with_execution_enabled_only_during_them(self):
        done, calls = self.run_cycle("yes\nyes\nyes\nyes\n")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual([c[0] for c in calls], ["runner-check"] + ["runner-agent"] * 4)
        self.assertTrue(all(enabled is True for _, enabled in calls))
        self.assertIn("CYCLE COMPLETE", done.stdout)
        self.assertIn("lab_execution restored", done.stdout)
        self.assertTrue((self.tmp / "out/SHA256SUMS").is_file())

    def test_anything_but_yes_stops_and_restores(self):
        done, calls = self.run_cycle("yes\nno\n")
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(len([c for c in calls if c[0] == "runner-agent"]), 1)

    def test_closed_input_stops_and_restores(self):
        done, _ = self.run_cycle("")
        self.assertNotEqual(done.returncode, 0)

    def test_a_host_that_is_not_ready_runs_no_job(self):
        done, calls = self.run_cycle("yes\n" * 4, STUB_NOT_READY="1")
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual([c[0] for c in calls], ["runner-check"])

    def test_an_unexpected_job_stops_the_cycle(self):
        done, calls = self.run_cycle("yes\n" * 4, STUB_RAN="true,true,true,true")  # a job during the refresh
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(len([c for c in calls if c[0] == "runner-agent"]), 3)

    def test_refuses_to_start(self):
        for extra in ({"STUB_CONTAINERS": "someone-else"}, {"VERIFIER_COMMIT": "0" * 40}):
            done, calls = self.run_cycle("yes\n" * 4, **extra)
            self.assertNotEqual(done.returncode, 0, extra)
            self.assertEqual(calls, [], extra)
        self.write_config(True)
        done, calls = self.run_cycle("yes\n" * 4)
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(calls, [])


class CycleRecord(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = db.Store(self.tmp)

    def run_record(self, *args):
        return subprocess.run([sys.executable, str(RECORD), str(self.tmp / "state.db"), *args], capture_output=True,
                              text=True, timeout=30)

    def test_idle_control_plane(self):
        done = self.run_record("--idle")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("IDLE", done.stdout)

    def test_a_queued_job_is_not_idle(self):
        jobs.submit(self.store, "verify", "k", {}, target="exec-1")
        done = self.run_record("--idle")
        self.assertEqual(done.returncode, 1)
        self.assertIn("NOT IDLE", done.stdout)

    def test_brief_shows_the_latest_jobs(self):
        jobs.submit(self.store, "verify", "wf:northgate:verify", {}, target="exec-1")
        done = self.run_record("--brief")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("job 1 verify pending wf:northgate:verify", done.stdout)

    def test_dump_holds_jobs_and_experiments_without_credentials(self):
        jobs.submit(self.store, "verify", "k", {"sha256": "a"}, target="exec-1")
        done = self.run_record()
        record = json.loads(done.stdout)
        self.assertEqual(record["jobs"][0]["kind"], "verify")
        self.assertEqual(set(record), {"jobs", "apps", "experiments", "verifications", "workflows", "settings"})


if __name__ == "__main__":
    unittest.main()
