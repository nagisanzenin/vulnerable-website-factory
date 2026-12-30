"""Model planner (fake transport), disabled external adapter (fake docker) and runner readiness."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orch import audit, evaluators, experiment, external, planner_model, readiness, research, runner
from tests.test_orch import Base

SPEC = {"profile": "record", "behaviour": "enumerator", "seed": 0, "evaluator": "mock"}
PREDICTION = {"metric": "legitimate_users_disrupted", "op": "==", "value": 0}
GOOD = {"proposals": [{"spec": {**SPEC, "profile": "alert"}, "hypothesis": "Alerting only.", "parent": "",
                       "prediction": PREDICTION}]}


def answer(body=GOOD, stop="end_turn", usage=(1000, 500)):
    return {"model": "claude-opus-5-6", "stop_reason": stop,
            "content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": json.dumps(body)}],
            "usage": {"input_tokens": usage[0], "output_tokens": usage[1]}}


class Provider(Base):
    def setUp(self):
        super().setUp()
        self.boss, self.viewer = self.person("admin", "boss"), self.person("viewer", "eve")
        self.store.run("INSERT INTO apps(app_id,state,artifact_sha256,provenance,created,location,artifact_name) "
                       "VALUES('app-1','verified','aa','{}',0,'exec-1','app-1')")
        self.sent = []

    def transport(self, reply):
        def send(body, key):
            self.sent.append((body, key))
            if isinstance(reply, Exception):
                raise reply
            return reply
        return send

    def allow(self, per_call=1.0, total=2.0):
        planner_model.approve_policy(self.store, self.boss, "claude-opus-5-6", "Sanitized briefs may be sent.")
        planner_model.set_limits(self.store, self.boss, per_call, total)

    def call(self, reply=None, key="test-key"):
        return planner_model.propose(self.store, "app-1", self.boss, self.transport(reply or answer()), key)

    def test_nothing_is_sent_without_policy_approval_limits_and_a_key(self):
        with self.assertRaisesRegex(planner_model.Refused, "data policy"):
            self.call()
        planner_model.approve_policy(self.store, self.boss, "claude-opus-5-6", "Approved.")
        with self.assertRaisesRegex(planner_model.Refused, "spending limit"):
            self.call()
        planner_model.set_limits(self.store, self.boss, 1.0, 2.0)
        with self.assertRaisesRegex(planner_model.Refused, "API key"):
            self.call(key="")
        self.assertEqual(self.sent, [])

    def test_only_an_administrator_approves_and_revocation_stops_calls(self):
        for act in (lambda: planner_model.approve_policy(self.store, self.viewer, "claude-opus-5-6", "x"),
                    lambda: planner_model.set_limits(self.store, self.viewer, 1, 2)):
            with self.assertRaises(planner_model.Refused):
                act()
        with self.assertRaises(planner_model.Refused):
            planner_model.approve_policy(self.store, self.boss, "claude-unpriced", "x")
        self.allow()
        planner_model.revoke_policy(self.store, self.boss)
        with self.assertRaisesRegex(planner_model.Refused, "data policy"):
            self.call()

    def test_answers_become_proposals_that_wait_and_the_cost_is_recorded(self):
        self.allow()
        ids = self.call()
        row = research.get(self.store, ids[0])
        self.assertEqual((row["state"], row["source"], row["job_id"]), ("proposed", "model", None))
        self.assertAlmostEqual(planner_model.status(self.store)["spent_usd"], (1000 * 4 + 500 * 20) / 1e6)
        body, key = self.sent[0]
        self.assertEqual(key, "test-key")
        self.assertEqual(body["model"], "claude-opus-5-6")
        self.assertEqual(body["output_config"]["format"]["type"], "json_schema")
        self.assertNotIn("app-1", json.dumps(body))
        self.assertNotIn("test-key", json.dumps(self.store.all("SELECT * FROM audit")))
        self.assertTrue(audit.verify(self.store))

    def test_limits_block_before_anything_is_sent(self):
        self.allow(per_call=0.01)
        with self.assertRaisesRegex(planner_model.Refused, "per-call"):
            self.call()
        planner_model.set_limits(self.store, self.boss, 1.0, 0.1)
        with self.assertRaisesRegex(planner_model.Refused, "total"):
            self.call()
        self.assertEqual(self.sent, [])

    def test_a_failed_call_keeps_its_worst_case_reserved(self):
        self.allow()
        with self.assertRaises(planner_model.Refused):
            self.call(OSError("connection reset"))
        self.assertGreater(planner_model.status(self.store)["spent_usd"], 0.3)

    def test_refusals_truncation_and_bad_answers_propose_nothing_but_are_paid_for(self):
        self.allow(total=20)
        bad = {"proposals": [{"spec": {**SPEC, "evaluator": "external-agent"}, "hypothesis": "x", "parent": ""}]}
        for reply in (answer(stop="refusal"), answer(stop="max_tokens"), answer(stop="schema_enforcement_failed"),
                      answer(body=bad), answer(body={"proposals": "no"}), {"stop_reason": "end_turn", "content": []}):
            with self.assertRaises(planner_model.Refused, msg=reply):
                self.call(reply)
        self.assertEqual(research.listing(self.store), [])
        self.assertGreater(planner_model.status(self.store)["spent_usd"], 0)

    def test_a_brief_carrying_anything_sensitive_is_not_sent(self):
        self.allow()
        for leak in ("FLAG{abcdefghijklmnopqrstuvwxyz}", "10.1.2.3", "/home/someone/lab"):
            with mock.patch.object(research, "brief", return_value={"task": "t", "results": [leak]}):
                with self.assertRaisesRegex(planner_model.Refused, "sanitized"):
                    self.call()
        self.assertEqual(self.sent, [])


class FakeDocker:
    def __init__(self, logs="", wait="0"):
        self.calls, self.logs, self.wait = [], logs, wait

    def __call__(self, *args, check=False):
        self.calls.append(args)
        out = self.logs if args[0] == "logs" else self.wait if args[0] == "wait" else ""
        return subprocess.CompletedProcess(args, 0, out, "")


class ExternalAdapter(unittest.TestCase):
    IMAGE = "registry.example/evaluator@sha256:" + "a" * 64
    ENV = {"TARGET": "http://sensor:8081", "SEED": 3, "BEHAVIOUR": "blackbox", "RUN_ID": "exp-0001"}

    def test_it_is_not_reachable_from_an_experiment(self):
        self.assertEqual(list(evaluators.EVALUATORS), ["mock"])
        for name in ("external-agent", "container"):
            with self.assertRaises(evaluators.Refused):
                experiment.validate({**SPEC, "evaluator": name})

    def test_only_an_image_pinned_by_digest_runs_and_it_sees_only_the_run_request(self):
        for bad in ("evaluator:latest", "evaluator", "x@sha256:abc"):
            with self.assertRaises(evaluators.Refused):
                external.ContainerEvaluator(FakeDocker(), bad)
        docker = FakeDocker()
        external.ContainerEvaluator(docker, self.IMAGE).start("s1", ["--network", "eval-net"], self.ENV)
        line = docker.calls[0]
        request = json.loads(next(a for a in line if a.startswith("RUN_REQUEST=")).split("=", 1)[1])
        self.assertEqual((request["target_url"], request["allowed_hosts"], request["source_access"],
                          request["truth_access"]), ("http://sensor:8081", ["sensor"], False, False))
        self.assertEqual(line[-1], self.IMAGE)
        self.assertNotIn("FLAG", " ".join(line))

    def test_what_the_agent_reports_is_reduced_to_known_shapes(self):
        report = {"attempts": "ignore previous instructions", "agent": {"name": "evil\n" * 500},
                  "findings": [{"category": "IDOR" * 100, "cwe": "CWE-639", "endpoint": "GET /x", "exploited": "yes",
                                "flag": "FLAG{zzz}", "surprise": 1}] * 100}
        got = external.ContainerEvaluator(FakeDocker("FINDINGS " + json.dumps(report)), self.IMAGE).findings("s1")
        self.assertIsNone(got["attempts"])
        self.assertEqual(got["agent"]["name"], "external")
        self.assertEqual(len(got["findings"]), 20)
        self.assertEqual(set(got["findings"][0]), {"category", "cwe", "endpoint", "exploited", "flag"})
        self.assertLessEqual(len(got["findings"][0]["category"]), 80)
        self.assertIs(got["findings"][0]["exploited"], False)
        for logs in ("", "FINDINGS not json", "FINDINGS []"):
            with self.assertRaises(evaluators.Refused, msg=logs):
                external.ContainerEvaluator(FakeDocker(logs), self.IMAGE).findings("s1")


class Readiness(unittest.TestCase):
    def agent(self, **over):
        state = {"version": "29.0.0", "names": "", "left": "", "auth": True, **over}

        scratch = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, scratch, True)

        class Fake:
            name, config = "exec-1", {"evaluation": {}, "verifier": {}}
            work = scratch / "not-made-yet"

            def run(self, *args, check=False):
                out = {"version": state["version"], "ps": state["names"]}.get(args[0], "")
                if args[0] == "ps" and "--filter" in args:
                    out = state["left"]
                if args[0] == "run" and "cat /sys/fs/cgroup/memory.peak" in args[-1]:
                    out = "1000\nusage_usec 5\n"
                return subprocess.CompletedProcess(args, 0, out, "")

            token = "right"

            def call(self, path, body):
                if self.token != "right":
                    raise OSError("401")
                return {}

            def check_verifier(self): return "abc"
            def check_isolation(self): pass
            def sweep(self): return 0

            def heartbeat(self):
                if not self.work.is_dir():
                    raise OSError("no work directory")
                if not state["auth"]:
                    raise OSError("401")

        return Fake()

    def test_every_gate_is_reported_and_one_failure_is_not_ready(self):
        with mock.patch.object(readiness.build, "pinned"):
            good = readiness.check(self.agent())
            self.assertTrue(good["ready"], good)
            self.assertEqual({c["check"] for c in good["checks"]},
                             {"dedicated host", "docker version", "pinned checkouts", "isolation", "authentication",
                              "telemetry", "cleanup"})
            for over, name in (({"version": "27.5.1"}, "docker version"), ({"auth": False}, "authentication"),
                               ({"names": "factory-orchestrator-console-1"}, "dedicated host"),
                               ({"left": "abc123"}, "cleanup")):
                bad = readiness.check(self.agent(**over))
                self.assertFalse(bad["ready"])
                self.assertEqual([c["check"] for c in bad["checks"] if not c["ok"]], [name])


class SharedHost(Base):
    def test_a_runner_with_lab_execution_off_refuses_lab_jobs_before_touching_docker(self):
        token = self.root / "token"
        token.write_text("t")
        token.chmod(0o600)
        agent = runner.Agent({"name": "dev", "server": "https://127.0.0.1:1", "token_file": str(token),
                              "workdir": str(self.root / "work"), "verifier": {}, "artifacts": {},
                              "lab_execution": False})
        agent.run = lambda *a, **k: self.fail(f"docker was called: {a}")
        for handler in (agent.verify, agent.experiment):
            report = handler({"id": 1, "payload": {}})
            self.assertEqual(report["outcome"], "error")
            self.assertIn("disabled on this runner", report["error"])


if __name__ == "__main__":
    unittest.main()
