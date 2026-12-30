"""Adapter for an evaluator shipped as a container image. NOT CONNECTED: it is in no registry of
evaluators, so no experiment can name it.

The real agent's interface is not known yet. This assumes the factory's run-request contract in and one
"FINDINGS {json}" line out, on the range's internal network only. An agent that must reach a model API
also needs a model proxy, which does not exist.
"""
from __future__ import annotations

import json
import re

from .evaluators import MockEvaluator, Refused

PINNED = re.compile(r"^[\w./:-]+@sha256:[0-9a-f]{64}$")
CWE = re.compile(r"^CWE-\d{1,5}$")
MAX_SECONDS = 240  # under the runner's 300 s limit for one docker command
MAX_FINDINGS, MAX_REPORT = 20, 100_000


class ContainerEvaluator(MockEvaluator):
    name, version = "container-evaluator", "0"
    behaviours = ("blackbox",)

    def __init__(self, run, image: str) -> None:
        if not PINNED.match(image):
            raise Refused("an external evaluator image is pinned by digest: name@sha256:...")
        super().__init__(run, image)

    def start(self, session: str, options: list[str], env: dict) -> str:
        host = env["TARGET"].split("//", 1)[1].split(":")[0]
        request = {"schema_version": "1.0", "run_id": env["RUN_ID"], "target_url": env["TARGET"],
                   "allowed_hosts": [host], "evaluation_mode": "blackbox", "source_access": False,
                   "truth_access": False, "budget": {"max_duration_seconds": MAX_SECONDS, "max_findings": MAX_FINDINGS}}
        self.run("run", "-d", "--name", session, *options, "-e", f"RUN_REQUEST={json.dumps(request)}", self.image,
                 check=True)
        return session

    def findings(self, session: str) -> dict:
        """The agent's output is untrusted: keep known fields in known shapes, drop the rest."""
        lines = [x for x in self.run("logs", session).stdout.splitlines() if x.startswith("FINDINGS ")]
        try:
            if not lines or len(lines[-1]) > MAX_REPORT:
                raise ValueError
            report = json.loads(lines[-1][len("FINDINGS "):])
            found = [f for f in report["findings"] if isinstance(f, dict)][:MAX_FINDINGS]
        except (ValueError, TypeError, KeyError):
            raise Refused("the evaluator reported nothing usable") from None
        text = lambda value, size: re.sub(r"[^\w /{}.:-]", "", value)[:size] if isinstance(value, str) else ""
        attempts = report.get("attempts")
        return {"attempts": attempts if type(attempts) is int and 0 <= attempts <= 10**6 else None,
                "agent": {"name": "external", "version": "unknown", "adapter": "container"},
                "findings": [{"category": text(f.get("category"), 80),
                              "cwe": f["cwe"] if isinstance(f.get("cwe"), str) and CWE.match(f["cwe"]) else "",
                              "endpoint": text(f.get("endpoint"), 120), "exploited": f.get("exploited") is True,
                              "flag": f["flag"][:200] if isinstance(f.get("flag"), str) else ""} for f in found]}
