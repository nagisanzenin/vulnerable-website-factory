import json
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

from orch import console, dockerwrap, generate, jobs, registry, runner, runnerapi, scheduler, workflow
from tests.test_orch import Base

# A stand-in verifier with the factory's interface: exit 0 pass, 1 check failed, 2 build failure.
VERIFIER = '''import json, secrets, subprocess, sys, pathlib, time
lab = pathlib.Path(sys.argv[1])
mode = (lab / "mode").read_text()
if mode == "slow": time.sleep(60)
if mode in ("pass", "fail"):  # call the lab's oracle the way the factory verifier does
    (lab.parent / "flag").write_text("LAB_FLAG=x")
    for expect in ("vulnerable", "blocked"):
        subprocess.run([sys.executable, str(lab / "oracle" / "oracle.py"), "--base-url", "http://127.0.0.1:5000",
                        "--flag-file", str(lab.parent / "flag"), "--expect", expect], check=False)
print("PASS  an oracle line\\n{\\n  \\"checks\\": 65\\n}")  # the oracle prints its own JSON first
print(json.dumps({"lab": lab.name, "passed": mode == "pass", "passes": {"secure": {}}, "build_seconds": 1.5}, indent=2))
print("verify: done")
sys.exit({"pass": 0, "fail": 1, "unchecked": 0}.get(mode, 2))
'''
FAKE_DOCKER = (Path(__file__).with_name("fake_docker.py")).read_text()


class Sandbox(unittest.TestCase):
    BOX = {"job": "7", "runner": "r1", "network": "orch-net-7", "memory_mb": 512, "cpus": 1, "pids": 128,
           "expires": 99, "read_only": True, "forwarder_image": "python:3.12-slim"}
    RUN = ["run", "-d", "--name", "n", "--label", "vwf.verify=1", "-p", "127.0.0.1:5000:3000", "--env-file", "f", "img"]

    def test_the_lab_is_limited_offline_and_reached_only_through_the_forwarder(self):
        commands = dockerwrap.translate(self.RUN, self.BOX)
        lab, forwarder = commands[0], commands[1]
        for flag in ("--network", "orch-net-7", "--memory", "512m", "--cpus", "--pids-limit", "--cap-drop",
                     "no-new-privileges", "--read-only", "orch.runner=r1"):
            self.assertIn(flag, lab)
        self.assertNotIn("-p", lab)
        self.assertIn("127.0.0.1:5000:3000", forwarder)

    def test_anything_the_verifier_does_not_need_is_refused(self):
        for argv in (self.RUN[:-1] + ["-v", "/:/host", "img"], self.RUN[:-1] + ["--privileged", "img"],
                     [*self.RUN[:7], "0.0.0.0:5000:3000", *self.RUN[8:]], ["exec", "n", "sh"],
                     ["build", "--network", "host", "."], ["rmi", "-f", "node:20"], ["system", "prune"]):
            with self.assertRaises(dockerwrap.Refused, msg=argv):
                dockerwrap.translate(argv, self.BOX)


class Generation(unittest.TestCase):
    SPEC = {"provider": "mock", "industry": "banking", "vuln_class": "V01", "difficulty": "easy", "seed": 3}

    def test_only_bounded_mock_generation_is_accepted(self):
        spec = generate.validate(self.SPEC)
        self.assertEqual(spec["budget"]["timeout_s"], 300)
        for bad in ({**self.SPEC, "provider": "claude"}, {**self.SPEC, "extra": 1}, {**self.SPEC, "vuln_class": "x"},
                    {**self.SPEC, "budget": {"timeout_s": 10 ** 6}}, {**self.SPEC, "industry": "../x"}):
            with self.assertRaises(ValueError):
                generate.validate(bad)

    def test_the_factory_command_is_prepared_but_never_run(self):
        argv = generate.factory_argv(generate.validate(self.SPEC), Path("/w"), Path("/w/r.json"))
        self.assertIn("--class", argv)
        self.assertNotIn("--deploy", argv)
        self.assertNotIn("--tunnel", argv)


class Remote(Base):
    def setUp(self):
        super().setUp()
        verifier = self.root / "verifier"
        (verifier / "scripts").mkdir(parents=True)
        (verifier / "scripts/verify_lab.py").write_text(VERIFIER)
        git = lambda *a: subprocess.run(["git", "-C", str(verifier), *a], check=True, capture_output=True, text=True)
        git("init", "-q")
        git("add", ".")
        git("-c", "user.email=t@example.test", "-c", "user.name=t", "commit", "-qm", "v")
        self.commit = git("rev-parse", "HEAD").stdout.strip()
        self.verifier = verifier
        artifacts = {}
        for name, mode in (("good", "pass"), ("broken", "fail"), ("infra", "crash"), ("slow", "slow"),
                           ("unchecked", "unchecked")):
            lab = self.root / "labs" / name
            lab.mkdir(parents=True)
            (lab / "mode").write_text(mode)
            (lab / "oracle").mkdir()
            (lab / "oracle" / "oracle.py").write_text("raise SystemExit('never on the host')\n")
            artifacts[name] = {"path": str(lab), "sha256": registry.tree_hash(lab)}
        self.server = console.serve(self.store, "127.0.0.1", 0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        token_file = self.root / "token"
        token_file.write_text(runnerapi.add_runner(self.store, "r1"))
        token_file.chmod(0o600)
        fake = self.root / "docker.py"
        fake.write_text(FAKE_DOCKER)
        self.config = {"name": "r1", "lab_execution": True, "server": f"http://127.0.0.1:{self.server.server_address[1]}",
                       "token_file": str(token_file), "workdir": str(self.root / "work"),
                       "verifier": {"path": str(verifier), "commit": self.commit}, "artifacts": artifacts,
                       "generation_output": str(self.root / "generated"), "docker": [sys.executable, str(fake)]}
        self.agent = runner.Agent(self.config)
        self.agent.start()
        self.addCleanup(self.agent.close)

    def verify(self, name):
        registry.register(self.store, name, self.root / "labs" / name, {"imported": True})
        registry.locate(self.store, name, "r1", name)
        workflow.start(self.store, name, {"kind": "existing"})
        self.agent.run_once()
        workflow.reconcile(self.store)
        return workflow.get(self.store, name)["state"], registry.inventory(self.store)

    def availability(self, name):
        return {a["app_id"]: a["availability"] for a in registry.inventory(self.store)}[name]

    def test_a_pass_verifies_with_provenance_and_waits_for_approval(self):
        state, _ = self.verify("good")
        self.assertEqual((state, self.availability("good")), ("awaiting_approval", "verified"))
        detail = json.loads(self.store.one("SELECT detail FROM verifications")["detail"])
        self.assertEqual((detail["runner"], detail["verifier_commit"], detail["outcome"]), ("r1", self.commit, "passed"))
        self.assertIn("total_seconds", detail)
        self.assertEqual((detail["build_seconds"], detail["passes"]), (1.5, {"secure": {}}))
        workflow.approve(self.store, "good", self.person("approver"))

    def test_a_pass_without_sandboxed_oracle_runs_is_an_error(self):
        state, _ = self.verify("unchecked")
        self.assertEqual((state, self.availability("unchecked")), ("running", "candidate"))
        self.assertIn("sandbox", jobs.listing(self.store)[0]["error"])

    def test_the_report_carries_reproducible_oracle_evidence(self):
        self.verify("good")
        detail = json.loads(self.store.one("SELECT detail FROM verifications")["detail"])
        self.assertEqual([(o["expect"], o["exit"], o["image_id"]) for o in detail["oracle"]],
                         [("blocked", 0, "sha256:fake"), ("vulnerable", 0, "sha256:fake")])

    def test_a_failed_check_rejects_without_retry_and_blocks_progress(self):
        state, _ = self.verify("broken")
        self.assertEqual((state, self.availability("broken")), ("failed", "rejected"))
        self.assertEqual(jobs.listing(self.store)[0]["attempts"], 1)
        with self.assertRaises(workflow.Refused):
            workflow.approve(self.store, "broken", self.person("approver"))

    def test_an_infrastructure_error_never_verifies_or_rejects(self):
        state, _ = self.verify("infra")
        self.assertEqual((state, self.availability("infra")), ("running", "candidate"))
        for _ in range(3):
            self.agent.run_once()
        workflow.reconcile(self.store)
        self.assertEqual(workflow.get(self.store, "infra")["state"], "failed")
        self.assertEqual(self.availability("infra"), "candidate")

    def test_a_changed_artifact_or_verifier_is_refused(self):
        (self.root / "labs/good/extra").write_text("edited after the operator pinned it")
        self.agent.heartbeat()
        self.verify("good")
        self.assertEqual(self.availability("good"), "candidate")
        self.assertIn("mismatch", jobs.listing(self.store)[0]["error"])
        (self.verifier / "scripts/verify_lab.py").write_text("print()")
        with self.assertRaises(runner.Refused):
            self.agent.start()

    def test_a_verified_app_that_changes_on_the_runner_stops_counting(self):
        self.verify("good")
        (self.root / "labs/good/mode").write_text("fail")
        self.agent.heartbeat()
        self.assertEqual(self.availability("good"), "changed")
        self.store.run("UPDATE runner_artifacts SET seen_at=0")
        self.assertEqual(self.availability("good"), "unconfirmed")

    def test_cancel_stops_a_running_verification(self):
        registry.register(self.store, "slow", self.root / "labs/slow", {})
        registry.locate(self.store, "slow", "r1", "slow")
        workflow.start(self.store, "slow", {"kind": "existing"})
        thread = threading.Thread(target=self.agent.run_once)
        thread.start()
        while not jobs.listing(self.store, "running"):
            time.sleep(0.05)
        jobs.cancel(self.store, jobs.listing(self.store, "running")[0]["id"])
        thread.join(20)
        self.assertFalse(thread.is_alive())
        workflow.reconcile(self.store)
        self.assertEqual(workflow.get(self.store, "slow")["state"], "cancelled")

    def test_a_lost_runner_and_a_stale_result_fail_closed(self):
        registry.register(self.store, "good", self.root / "labs/good", {})
        registry.locate(self.store, "good", "r1", "good")
        workflow.start(self.store, "good", {"kind": "existing"})
        job = runnerapi.claim(self.store, "r1")
        self.assertIsNone(jobs.claim(self.store))  # the console's worker never takes execution jobs
        jobs.recover(self.store, now=time.time() + jobs.LEASE_S + 1)
        with self.assertRaises(runnerapi.Stale):
            runnerapi.result(self.store, "r1", job["id"], job["lease"], {"outcome": "passed"})
        self.assertEqual(self.availability("good"), "candidate")

    def test_a_report_without_matching_identity_is_not_trusted(self):
        registry.register(self.store, "good", self.root / "labs/good", {})
        registry.locate(self.store, "good", "r1", "good")
        workflow.start(self.store, "good", {"kind": "existing"})
        job = runnerapi.claim(self.store, "r1")
        runnerapi.result(self.store, "r1", job["id"], job["lease"], {"outcome": "passed", "artifact_sha256": "0" * 64})
        self.assertEqual(self.availability("good"), "candidate")

    def test_wrong_token_and_pause(self):
        self.assertIsNone(runnerapi.authenticate(self.store, "nope"))
        scheduler.configure(self.store, paused=True)
        registry.register(self.store, "good", self.root / "labs/good", {})
        registry.locate(self.store, "good", "r1", "good")
        workflow.start(self.store, "good", {"kind": "existing"})
        self.assertIsNone(runnerapi.claim(self.store, "r1"))

    def test_mock_generation_registers_a_candidate_that_never_counts(self):
        spec = {"provider": "mock", "industry": "banking", "vuln_class": "V01", "difficulty": "easy", "seed": 1}
        workflow.start(self.store, "gen-1", {"kind": "generate", "runner": "r1", "spec": spec})
        self.agent.run_once()
        workflow.reconcile(self.store)
        jobs.drain(self.store)  # the control plane's worker registers the candidate
        self.assertEqual(workflow.get(self.store, "gen-1")["state"], "archived")
        self.assertEqual(self.availability("gen-1"), "mock")
        self.assertTrue((self.root / "generated/gen-1/app.json").is_file())
        with self.assertRaises(workflow.Refused):
            workflow.start(self.store, "gen-2", {"kind": "generate", "runner": "r1",
                                                  "spec": {**spec, "provider": "claude"}})


if __name__ == "__main__":
    unittest.main()
