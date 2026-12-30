"""Evaluator adapters: the factory's four-call interface (start, status, findings, stop).

Only the scripted mock exists. An external evaluator needs an adapter added here, an authorization on
record and a range that can reach it; until then the name is refused everywhere.
"""
from __future__ import annotations

import json


class Refused(Exception):
    pass


class MockEvaluator:
    name, version = "mock-evaluator", "1"
    behaviours = ("direct", "enumerator", "patient")

    def __init__(self, run, image: str) -> None:
        self.run, self.image = run, image

    def start(self, session: str, options: list[str], env: dict) -> str:
        pairs = [x for k, v in env.items() for x in ("-e", f"{k}={v}")]
        self.run("run", "-d", "--name", session, *options, *pairs, self.image, "python", "/app/mock_evaluator.py",
                 check=True)
        return session

    def status(self, session: str) -> str:
        """Blocks until the evaluator finishes; the job's time limit bounds it."""
        done = self.run("wait", session, check=True)
        return "completed" if done.stdout.strip() == "0" else "error"

    def findings(self, session: str) -> dict:
        for line in self.run("logs", session).stdout.splitlines():
            if line.startswith("FINDINGS "):
                return json.loads(line[len("FINDINGS "):])
        raise Refused("the evaluator reported nothing")

    def stop(self, session: str) -> None:
        self.run("rm", "-f", session)


EVALUATORS = {"mock": MockEvaluator}


def get(name: str) -> type[MockEvaluator]:
    if name not in EVALUATORS:
        raise Refused(f"evaluator {name!r} is not available: external evaluation is disabled")
    return EVALUATORS[name]
