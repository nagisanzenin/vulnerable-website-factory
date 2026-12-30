"""A runner does nothing with a lab unless it was told to, and no container can fill the disk with logs."""
import json
import unittest
from pathlib import Path

from orch import dockerwrap, experiment, runner

EXAMPLE = Path(__file__).resolve().parent.parent / "deploy" / "runner" / "runner.example.json"
CAPPED = ["--log-driver", "json-file", "--log-opt", "max-size=50m", "--log-opt", "max-file=2"]
BOX = {"job": "1", "runner": "t1", "network": "net", "memory_mb": 64, "cpus": 1, "pids": 8, "expires": 0,
       "read_only": True, "forwarder_image": "i"}


def holds(argv: list[str], run: list[str]) -> bool:
    return any(argv[i:i + len(run)] == run for i in range(len(argv)))


class LabExecution(unittest.TestCase):
    def test_a_config_that_does_not_say_refuses(self):
        for config in ({}, {"lab_execution": "true"}, {"lab_execution": 1}):
            agent = runner.Agent.__new__(runner.Agent)
            agent.config = config
            self.assertIn("disabled", agent.refusal()["error"], config)

    def test_only_an_explicit_true_allows_it(self):
        agent = runner.Agent.__new__(runner.Agent)
        agent.config = {"lab_execution": True}
        self.assertIsNone(agent.refusal())

    def test_the_example_config_ships_with_it_off(self):
        self.assertIs(json.loads(EXAMPLE.read_text(encoding="utf-8"))["lab_execution"], False)


class LogSize(unittest.TestCase):
    def test_the_lab_and_its_forwarder_are_capped(self):
        run, create = dockerwrap.translate(["run", "-d", "--name", "n", "--label", "vwf.verify=1", "-p",
                                            "127.0.0.1:5000:3000", "--env-file", "f", "img"], BOX)[:2]
        self.assertTrue(holds(run, CAPPED) and holds(create, CAPPED))

    def test_every_range_container_is_capped(self):
        self.assertTrue(holds(experiment.HARDEN, CAPPED))


if __name__ == "__main__":
    unittest.main()
