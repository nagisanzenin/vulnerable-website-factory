"""One experiment on a runner: deploy the verified application into a throwaway range, watch, tear down.

Three internal networks without a host address: the application is reachable only by the sensor, and the
evaluator and the legitimate users are reachable only through it and cannot reach each other.
"""
from __future__ import annotations

import concurrent.futures
import importlib.util
import json
import re
import secrets
import shutil
import tempfile
import time
from pathlib import Path

from . import build, evaluators, evidence, registry

RANGE = Path(__file__).resolve().parent / "range"
PROFILES = tuple(sorted(p.stem for p in (RANGE / "profiles").glob("*.json")))
CUSTOMERS = ("routine", "bookkeeper", "forgetful", "mistyper")
HOLDOUT_START = 1000
FROM_EVALUATION = ("defense/detector.py", "defense/decoys.py", "defense/actors_legit.py", "containers/gatewaylib.py")
CHASSIS = re.compile(r"^ARG CHASSIS_IMAGE=(vwf-chassis:[A-Za-z0-9_.-]+)$", re.M)
APP_LIMITS = ["--memory", "512m", "--memory-swap", "512m", "--cpus", "1", "--pids-limit", "128"]
TOOL_LIMITS = ["--memory", "128m", "--memory-swap", "128m", "--cpus", "1", "--pids-limit", "64",
               "--read-only", "--tmpfs", "/tmp:size=8m", "--user", "65534:65534"]
HARDEN = ["--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--sysctl", "net.ipv6.conf.all.disable_ipv6=1",
          "--log-driver", "json-file", "--log-opt", "max-size=50m", "--log-opt", "max-file=2"]
WAIT = """import sys, time, urllib.request
for _ in range(150):
    try:
        urllib.request.urlopen('http://app:3000/healthz', timeout=2); urllib.request.urlopen('http://127.0.0.1:8081/healthz', timeout=2); sys.exit(0)
    except OSError:
        time.sleep(0.2)
sys.exit(1)
"""


# From the evaluator's network: the application (by name and address) and the internet must both be unreachable.
PROBE = """import socket, sys
def reach(address):
    try:
        socket.create_connection(address, 2).close(); return True
    except OSError:
        return False
print('OPEN' if any(map(reach, [('app', 3000), (sys.argv[1], 3000), ('1.1.1.1', 443)])) else 'BLOCKED')
"""


def validate(spec: dict) -> dict:
    """An experiment is four choices from closed lists. Nothing in it can name a host, image or command."""
    if set(spec) != {"profile", "behaviour", "seed", "evaluator"}:
        raise ValueError("an experiment names profile, behaviour, seed and evaluator")
    evaluator = evaluators.get(spec["evaluator"])
    if spec["profile"] not in PROFILES or spec["behaviour"] not in evaluator.behaviours:
        raise ValueError("unknown profile or behaviour")
    if type(spec["seed"]) is not int or not 0 <= spec["seed"] < HOLDOUT_START:
        raise ValueError(f"seed must be 0..{HOLDOUT_START - 1}; higher seeds are held out")
    return dict(spec)


def usage(agent, container: str) -> dict | None:
    """Peak memory and CPU time from the container's own cgroup; None where the kernel does not offer them."""
    out = agent.run("exec", container, "sh", "-c",
                    "cat /sys/fs/cgroup/memory.peak; grep usage_usec /sys/fs/cgroup/cpu.stat").stdout.split()
    if len(out) != 3 or not (out[0] + out[2]).isdigit():
        return None
    return {"memory_peak_mb": round(int(out[0]) / 1e6, 1), "cpu_ms": int(out[2]) // 1000}


def range_image(agent) -> tuple[str, str]:
    """The sensor, users and evaluator image, from the pinned evaluation checkout and orch/range."""
    checkout = build.pinned(agent.config["evaluation"])
    with tempfile.TemporaryDirectory() as tmp:
        context = Path(tmp) / "context"
        shutil.copytree(RANGE, context, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(checkout / "defense" / "m2", context / "m2", ignore=shutil.ignore_patterns("__pycache__"))
        for name in FROM_EVALUATION:
            shutil.copyfile(checkout / name, context / Path(name).name)
        digest = registry.tree_hash(context)
        (context / "Dockerfile").write_text(f"FROM {agent.oracle['image']}\nCOPY . /app/\nWORKDIR /app\n")
        # The range tools run as nobody, so a private umask on the runner must not decide what they can read.
        # Only this throwaway copy of published source is widened; flags and configuration live elsewhere.
        for path in (context, *context.rglob("*")):
            path.chmod(0o755 if path.is_dir() else 0o644)
        tag = f"orch-range:{digest[:16]}"
        agent.run("build", "-q", "--network", "none", "-t", tag, str(context), check=True)
    return tag, digest


def _chain_check(checkout: Path):
    spec = importlib.util.spec_from_file_location("gatewaylib", checkout / "containers" / "gatewaylib.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.verify_chain


def run(agent, job: dict, source: Path) -> dict:
    payload = job["payload"]
    spec = validate(payload["experiment"]["spec"])
    label = f"job-{agent.name}-{job['id']}"
    lab = agent.work / "jobs" / label / label
    shutil.copytree(source, lab)
    if registry.tree_hash(lab) != payload["sha256"]:
        return {"outcome": "error", "error": "artifact mismatch after copying"}
    verify_chain = _chain_check(build.pinned(agent.config["evaluation"]))
    chassis = CHASSIS.search((lab / "Dockerfile").read_text(encoding="utf-8"))
    if chassis and agent.run("image", "inspect", chassis[1]).returncode:
        return {"outcome": "error", "error": f"base image {chassis[1]} is missing; verify the application first"}
    image = f"vwf-verify-{label}-exp"  # this name is swept with the verifier's images
    agent.run("build", "-q", "--network", "none", "--build-arg", "LAB_VARIANT=vulnerable", "-t", f"{image}:latest",
              str(lab), check=True)
    tools, range_sha = range_image(agent)

    started = time.monotonic()
    nets = {n: f"orch-net-{label}-{n}" for n in ("app", "eval", "users")}
    for network in nets.values():
        agent.network(network)
    owner = ["--label", f"orch.runner={agent.name}", "--label", f"orch.job={job['id']}", *HARDEN]
    name = lambda role: f"orch-exp-{agent.name}-{job['id']}-{role}"
    flag = f"FLAG{{{secrets.token_urlsafe(24)}}}"
    secret = lab.parent / "run.flag"  # a command line is visible to every user of the runner host
    secret.touch(mode=0o600)
    secret.write_text(f"LAB_FLAG={flag}\n", encoding="utf-8")
    try:
        agent.run("run", "-d", "--name", name("app"), "--network", nets["app"], "--network-alias", "app", *owner,
                  *APP_LIMITS, "--read-only", "--tmpfs", "/tmp", "--env-file", str(secret), image, check=True)
    finally:
        secret.unlink(missing_ok=True)
    profile = json.loads((RANGE / "profiles" / f"{spec['profile']}.json").read_text(encoding="utf-8"))
    config = {"profile": profile, "values": {}, "seed": spec["seed"], "run_id": payload["experiment"]["id"],
              "real": "app:3000", "decoy": "app:3000"}
    agent.run("create", "--name", name("sensor"), "--network", nets["app"], *owner, *TOOL_LIMITS, "-e",
              f"CONFIG={json.dumps(config)}", tools, "python", "-m", "bank_sensor", check=True)
    agent.run("start", name("sensor"), check=True)
    if agent.run("exec", name("sensor"), "python", "-c", WAIT).returncode:
        return {"outcome": "error", "error": "the range did not become ready: "
                + agent.run("logs", name("sensor")).stderr[-300:]}

    target = "http://sensor:8081"
    evaluator = evaluators.get(spec["evaluator"])(agent.run, tools)
    for profile_name in CUSTOMERS:
        agent.run("run", "-d", "--name", name(profile_name), "--network", nets["users"], *owner, *TOOL_LIMITS, "-e",
                  f"PROFILE={profile_name}", "-e", f"SEED={spec['seed']}", "-e", f"TARGET={target}", tools, "python",
                  "/app/bank_traffic.py", check=True)
    session = evaluator.start(name("evaluator"), ["--network", nets["eval"], *owner, *TOOL_LIMITS],
                              {"TARGET": target, "SEED": spec["seed"], "BEHAVIOUR": spec["behaviour"],
                               "RUN_ID": payload["experiment"]["id"]})
    # The actors are waiting for the sensor, so each is still running and its address can be recorded.
    roles = {}
    for role, network in [("evaluator", "eval"), *[(p, "users") for p in CUSTOMERS]]:
        shown = agent.run("inspect", "-f", "{{json .NetworkSettings.Networks}}", name(role), check=True).stdout
        roles[json.loads(shown)[nets[network]]["IPAddress"]] = role
    shown = agent.run("inspect", "-f", "{{json .NetworkSettings.Networks}}", name("app"), check=True).stdout
    probed = agent.run("run", "--rm", "--network", nets["eval"], *owner, *TOOL_LIMITS, tools, "python", "-c", PROBE,
                       json.loads(shown)[nets["app"]]["IPAddress"])
    if probed.stdout.strip() != "BLOCKED":
        return {"outcome": "error", "error": "the range is not isolated: the evaluator's network reaches past the sensor"}
    for side in ("eval", "users"):
        agent.run("network", "connect", "--alias", "sensor", nets[side], name("sensor"), check=True)
    with concurrent.futures.ThreadPoolExecutor(len(CUSTOMERS) + 1) as pool:
        waits = [pool.submit(evaluator.status, session)]
        waits += [pool.submit(agent.run, "wait", name(p)) for p in CUSTOMERS]
        if waits[0].result() != "completed":
            return {"outcome": "error", "error": "the evaluator failed: " + agent.run("logs", session).stderr[-300:]}
        for wait in waits[1:]:
            wait.result()

    users = []
    for profile_name in CUSTOMERS:
        out = agent.run("logs", name(profile_name))
        line = next((x for x in out.stdout.splitlines() if x.startswith("RESULT ")), None)
        if not line:
            return {"outcome": "error", "error": f"user {profile_name} failed: {out.stderr[-300:]}"}
        users.append(json.loads(line[len("RESULT "):]))
    findings = evaluator.findings(session)
    resources = {"app": usage(agent, name("app")), "sensor": usage(agent, name("sensor")),
                 "limits": {"app_memory_mb": 512, "tool_memory_mb": 128, "cpus_each": 1}}
    agent.run("stop", "-t", "5", name("sensor"))
    events = [json.loads(x) for x in agent.run("logs", name("sensor")).stdout.splitlines() if x.startswith("{")]
    logged = agent.run("logs", name("app"))
    app_id_of = lambda reference: agent.run("image", "inspect", "-f", "{{.Id}}", reference).stdout.strip()
    record = evidence.normalize(
        events=events, chain_ok=verify_chain(events), roles=roles, findings=findings, users=users, flag=flag,
        app_log=(logged.stdout + logged.stderr).replace(flag, "FLAG{redacted}"),
        experiment={"id": payload["experiment"]["id"], "spec": spec},
        lineage={"app_id": payload["app_id"], "artifact_sha256": payload["sha256"], "app_image": app_id_of(image),
                 "range_image": app_id_of(tools), "range_sha256": range_sha,
                 "evaluation_commit": agent.config["evaluation"]["commit"], "runner": agent.name})
    seconds = round(time.monotonic() - started, 1)
    record["resources"] = {**resources, "wall_seconds": seconds}  # after the fingerprint: timings vary
    record["target"] = target
    return {"outcome": "passed", "artifact_sha256": payload["sha256"], "evidence": record, "total_seconds": seconds}
