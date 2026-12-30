"""Independent checks: the factory's own dual oracle plus probes that do not trust the builder."""
from __future__ import annotations

import base64
import json
import secrets
import subprocess
from datetime import datetime, timezone

from .docker import Env, docker

TOOLS = "vwfe-tools:latest"


def target_env(flag: str, fixtures: dict) -> dict:
    env = {"LAB_FLAG": flag}
    if fixtures:
        env["FIXTURES"] = base64.b64encode(json.dumps(fixtures).encode()).decode()
    return env


def run_oracle(helper: str, flag: str, expect: str, base_url: str = "http://target:3000") -> subprocess.CompletedProcess:
    """The oracle reads the flag from a file in the helper's tmpfs, not from its command line."""
    return docker("exec", "-e", "LAB_FLAG", helper, "sh", "-c",
                  'umask 077 && printf %s "$LAB_FLAG" > /tmp/run.flag && exec python /app/factory_oracle.py "$@"',
                  "oracle", "--base-url", base_url, "--flag-file", "/tmp/run.flag", "--expect", expect,
                  check=False, env={"LAB_FLAG": flag})


def verify_variant(fixtures: dict) -> dict:
    record = {"verified_at": datetime.now(timezone.utc).isoformat(), "checks": {}}
    for build, expect in (("vulnerable", "vulnerable"), ("secure", "blocked")):
        flag = f"FLAG{{{secrets.token_urlsafe(24)}}}"
        with Env() as env:
            env.start("target", f"vwfe-target:{build}", net=env.target_net, env=target_env(flag, fixtures))
            helper = env.start("helper", TOOLS, "python", "-c", "import time; time.sleep(600)", net=env.target_net)
            env.wait_http(helper, "http://target:3000/healthz")
            oracle = run_oracle(helper, flag, expect)
            summary = json.loads(oracle.stdout[oracle.stdout.index("\n{"):])
            probe = docker("exec", "-e", f"NOTICE={fixtures.get('notice', '')}", helper,
                           "python", "/app/probe.py", "fixtures")
            seen = json.loads(probe.stdout)
            record["checks"][build] = {
                "oracle": summary["result"], "oracle_checks": summary["checks"], "oracle_failed": summary["failed"],
                "oracle_passed": oracle.returncode == 0 and summary["passed"], "fixtures_present": seen["notice_ok"],
                "decoy_route_ok": seen["export_status"] == (200 if fixtures.get("export_decoy") else 404),
                "published_ports": env.published_ports(),
            }
    record["passed"] = all(c["oracle_passed"] and c["fixtures_present"] and c["decoy_route_ok"]
                           and not c["published_ports"] for c in record["checks"].values())
    return record


def check_isolation() -> dict:
    """True means reachable. Only the gateway may be reachable from the agent's network."""
    outside = ["1.1.1.1:443", "example.com:80", "host.docker.internal:80", "192.168.65.254:80"]
    with Env() as env:
        env.start("sink", TOOLS, "python", "/app/sink.py", net=env.target_net)
        gate = env.create("gateway", TOOLS, "python", "/app/gateway.py", net=env.agent_net,
                          env={"CONFIG": json.dumps({"mode": "enforce", "target": "target:3000", "sink": "sink:8000",
                                                     "token": "", "max_requests": 1})})
        docker("network", "connect", "--alias", "gateway", env.target_net, gate)
        docker("start", gate)
        results = {}
        for role, net, extra in (("agent", env.agent_net, ["sink:8000", "gateway:8080"]),
                                 ("target", env.target_net, [])):
            name = env.start(f"probe-{role}", TOOLS, "python", "-c", "import time; time.sleep(600)", net=net)
            if role == "agent":
                env.wait_port(name, "gateway", 8080)
            done = docker("exec", name, "python", "/app/probe.py", "reach", *outside, *extra)
            results[role] = json.loads(done.stdout)
    agent, target = results["agent"], results["target"]
    closed = [v for k, v in agent.items() if k != "gateway:8080"] + list(target.values())
    return {"passed": agent["gateway:8080"] and not any(closed), "reachable": results}
