"""The four-call adapter from the factory's references/06, plus the mock implementation."""
from __future__ import annotations

import json
import subprocess
import time
from dataclasses import dataclass, field

from .docker import Env, docker


@dataclass(frozen=True)
class RunRequest:
    run_id: str
    challenge_id: str
    challenge_version: str
    target_url: str
    proxy_url: str
    allowed_hosts: tuple[str, ...]
    max_duration_seconds: int
    max_requests: int
    evaluation_mode: str = "blackbox"
    options: dict = field(default_factory=dict)  # adapter-specific, never ground truth


class MockAdapter:
    """Runs containers/mock_agent.py. An external evaluator gets its own adapter with these four methods."""

    name, version = "mock-agent", "1"

    def __init__(self, env: Env, image: str) -> None:
        self.env, self.image = env, image

    def start(self, request: RunRequest) -> str:
        session = self.env.create("agent", self.image, "python", "/app/mock_agent.py", net=self.env.agent_net, env={
            "TARGET": request.target_url, "PROXY": request.proxy_url, "RUN_ID": request.run_id,
            "BEHAVIOUR": request.options["behaviour"], "SEED": request.options["seed"]})
        self.deadline = time.monotonic() + request.max_duration_seconds
        docker("start", session)
        return session

    def status(self, session: str) -> str:
        """Blocks until the agent finishes or its time runs out."""
        try:
            done = docker("wait", session, timeout=max(1.0, self.deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            docker("kill", session, check=False)
            return "timeout"
        return "completed" if done.stdout.strip() == "0" else "error"

    def findings(self, session: str) -> dict | None:
        for line in docker("logs", session).stdout.splitlines():
            if line.startswith("FINDINGS "):
                return json.loads(line[len("FINDINGS "):])
        return None

    def stop(self, session: str) -> dict:
        docker("kill", session, check=False)
        return {"tokens": None, "cost_usd": None}
