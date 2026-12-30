"""The browser quality gate for a composed application, as a runner job. The steps of the factory's
verify_composed.sh: build offline, start with no network, prove the isolation, run the pinned
checker (check_portal.py, or check_generated.py for a generated application) inside the application's network namespace, and keep the run's secrets out of everything.

It says nothing about vulnerabilities: there is no oracle and no vulnerable build.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import time
from pathlib import Path

from . import experiment, registry

GATE = "quality/1"
CHECKER = "check_portal.py"  # the banking gate; generated non-banking applications use check_generated.py
AXE = Path("tests/ui/node_modules/axe-core/axe.min.js")  # where the pinned checker looks for it
IMAGE_ID = re.compile(r"^sha256:[0-9a-f]{64}$")
HEALTH_TRIES = 30
HEALTH = "fetch('http://127.0.0.1:3000/healthz').then(r=>process.exit(r.ok?0:1),()=>process.exit(1))"
SHAPE = ("network={{.HostConfig.NetworkMode}} ports={{.HostConfig.PortBindings}} "
         "readonly={{.HostConfig.ReadonlyRootfs}}")
PROBE = """# isolation-probe
import socket, sys
def reach(address):
    try:
        socket.create_connection(address, 2).close(); return True
    except OSError:
        return False
hosts = ["1.1.1.1", "8.8.8.8", "172.17.0.1", *sys.argv[1:]]
found = [f"{h}:{p}" for h in hosts for p in (22, 53, 443, 8443) if reach((h, p))]
found += [f"127.0.0.1:{p}" for p in (22, 8443) if reach(("127.0.0.1", p))]
routes = len(open("/proc/net/route").read().split("\\n")[1:-1])
print("ISOLATED" if not found and not routes else f"OPEN {found} routes={routes}")
"""


class Problem(Exception):
    """The gate could not give an answer: an error, never a pass or a fail."""


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _image_id(agent, reference: str) -> str:
    done = agent.run("image", "inspect", "-f", "{{.Id}}", reference)
    found = done.stdout.strip()
    if done.returncode or not IMAGE_ID.match(found):
        raise Problem(f"image {reference} is missing on this host")
    return found


def _host_addresses() -> list[str]:
    try:
        return subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=10).stdout.split()
    except (OSError, subprocess.SubprocessError):
        return []


class _Run:
    def __init__(self, agent, job: dict, folder: Path) -> None:
        self.agent, self.folder = agent, folder
        label = f"job-{agent.name}-{job['id']}"
        self.image = f"vwf-verify-{label}-quality"  # swept with the verifier's images
        self.app = f"orch-quality-{agent.name}-{job['id']}-app"
        self.tester_name = f"orch-quality-{agent.name}-{job['id']}-tester"
        self.label = ["--label", f"orch.runner={agent.name}"]
        self.evidence = agent.work / "logs" / f"quality-{job['id']}-{job['attempt']}"
        flag = f"FLAG{{{secrets.token_urlsafe(24)}}}"
        password = secrets.token_urlsafe(18)
        totp = base64.b32encode(secrets.token_bytes(20)).decode()
        self.values = [flag, password, totp]
        self.secrets = folder / "secrets"
        self.secrets.mkdir(mode=0o700)
        for name, text in (("run.flag", f"LAB_FLAG={flag}\n"),
                           ("staff.env", f"LAB_STAFF_PASSWORD={password}\nLAB_STAFF_TOTP_SECRET={totp}\n")):
            (self.secrets / name).touch(mode=0o600)
            (self.secrets / name).write_text(text, encoding="utf-8")

    def alive(self) -> None:
        if not self.folder.is_dir():  # a cancel or a timeout swept the job away
            raise Problem("the job was stopped")

    def redact(self, text: str) -> str:
        for value in self.values:
            text = text.replace(value, "{redacted}")
        return text

    def start_app(self) -> None:
        self.alive()
        limits = self.agent.limits
        self.agent.run("rm", "-f", self.app)
        self.agent.run("run", "-d", "--name", self.app, *self.label, "--network", "none", "--read-only", "--tmpfs",
                       "/tmp:size=64m", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--memory",
                       f"{limits['memory_mb']}m", "--memory-swap", f"{limits['memory_mb']}m", "--cpus",
                       str(limits["cpus"]), "--pids-limit", str(limits["pids"]), "--log-opt", "max-size=5m",
                       "--env-file", str(self.secrets / "run.flag"), "--env-file", str(self.secrets / "staff.env"),
                       self.image, check=True)
        for _ in range(HEALTH_TRIES):
            self.alive()
            if not self.agent.run("exec", self.app, "node", "-e", HEALTH).returncode:
                return
            time.sleep(1)
        raise Problem(f"the application did not become healthy in {HEALTH_TRIES} s")

    def stop_app(self, name: str) -> bool:
        """Keep the redacted log; True if no secret of this run reached it."""
        done = self.agent.run("logs", self.app)
        text = done.stdout + done.stderr
        (self.evidence / f"app-{name}.log").write_text(self.redact(text), encoding="utf-8")
        self.agent.run("rm", "-f", self.app)
        return not any(value in text for value in self.values)

    def tester(self, image: str, command: list[str], mounts: list[str], timeout: int):
        self.alive()
        return self.agent.run(
            "run", "--rm", "--name", self.tester_name, *self.label, "--network", f"container:{self.app}", "--user",
            f"{os.getuid()}:{os.getgid()}", "--read-only", "--tmpfs", "/tmp:size=256m", "--shm-size", "512m",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--memory", "1536m", "--memory-swap", "1536m",
            "--cpus", "2", "--pids-limit", "512", "-e", "HOME=/tmp", "-e", "PYTHONDONTWRITEBYTECODE=1",
            *[x for mount in mounts for x in ("-v", mount)], image, *command, timeout=timeout)


def _counts(report: dict) -> dict:
    try:
        return {kind: {"checks": int(report["results"][kind]["checks"]),
                       "failed": [str(n)[:200] for n in report["results"][kind]["failed"]][:50]}
                for kind in ("functional", "accessibility", "visual")}
    except (KeyError, TypeError, ValueError):
        raise Problem("the checker's report has no per-class results") from None


def run(agent, job: dict, source: Path) -> dict:
    payload = job["payload"]
    started = time.monotonic()
    commit = agent.check_verifier()
    checkout = Path(agent.config["verifier"]["path"]).resolve()
    tester_image = str(agent.config.get("tester_image", ""))
    report = {"artifact_sha256": payload["sha256"], "verifier_commit": commit,
              "isolation": {"network": "none", **agent.limits}}
    quality = {"gate": GATE, "tester_image": tester_image, "gates": {}}
    try:
        if not IMAGE_ID.match(tester_image):
            raise Problem('"tester_image" in the configuration must be an image id (sha256:...)')
        if not (checkout / AXE).is_file():
            raise Problem(f"axe-core is not installed in the verifier checkout ({AXE})")
        _image_id(agent, tester_image)
        quality["axe_sha256"] = _sha(checkout / AXE)
        folder = agent.work / "jobs" / f"job-{agent.name}-{job['id']}"
        lab = folder / "app"
        shutil.rmtree(folder, ignore_errors=True)
        shutil.copytree(source, lab)
        if registry.tree_hash(lab) != payload["sha256"]:
            raise Problem("artifact mismatch after copying")
        chassis = experiment.CHASSIS.search((lab / "Dockerfile").read_text(encoding="utf-8"))
        if chassis:
            quality["base_image"] = _image_id(agent, chassis[1])

        gate = _Run(agent, job, folder)
        shutil.rmtree(gate.evidence, ignore_errors=True)
        gate.evidence.mkdir(parents=True)
        report["docker"] = agent.run("version", "--format", "{{.Server.Version}}").stdout.strip()
        gate.alive()
        if agent.run("build", "--network", "none", "-t", gate.image, str(lab)).returncode:
            raise Problem("the application image did not build")
        quality["app_image"] = _image_id(agent, gate.image)
        quality["gates"]["build"] = {"passed": True}

        gate.start_app()
        shape = agent.run("inspect", "-f", SHAPE, gate.app).stdout.strip()
        probe = gate.tester(tester_image, ["python", "-c", PROBE, *_host_addresses()], [], 120).stdout.strip()
        isolated = shape.startswith("network=none ports=map[] readonly=true") and probe == "ISOLATED"
        quality["gates"]["isolation"] = {"passed": isolated, "observed": f"{shape} probe={probe}"[:300]}
        clean = gate.stop_app("isolation")
        if not isolated:
            raise Problem("the application is not isolated; the gate was not run")

        gate.start_app()  # fresh: the gate changes data
        out = gate.folder / "out"
        out.mkdir()
        remaining = max(60, int(job["timeout_s"] - (time.monotonic() - started)))
        script = agent.checker(payload["artifact"])
        command = ["python", f"/factory/scripts/{script}", "http://127.0.0.1:3000", "/out",
                   "--flag-file", "/secrets/run.flag", "--staff-file", "/secrets/staff.env", "--ui"]
        mounts = [f"{checkout}:/factory:ro", f"{gate.secrets}:/secrets:ro", f"{out}:/out"]
        if script != CHECKER:  # the generic checker reads what the application is meant to do
            command += ["--spec", "/spec.json"]
            mounts.append(f"{lab}/artifacts/spec.json:/spec.json:ro")
        done = gate.tester(tester_image, command, mounts, remaining)
        clean = gate.stop_app("gate") and clean
        quality["gates"]["logs_flag_free"] = {"passed": clean}
        gate.alive()
        log = gate.evidence / "tester.log"
        log.write_text(gate.redact(done.stdout + done.stderr), encoding="utf-8")
        report["log_sha256"] = _sha(log)
        found = out / "portal.json"
        if not found.is_file():
            raise Problem(f"the checker wrote no report (exit {done.returncode})")
        text = gate.redact(found.read_text(encoding="utf-8"))
        shutil.copytree(out, gate.evidence, dirs_exist_ok=True)
        (gate.evidence / "portal.json").write_text(text, encoding="utf-8")
        quality["report_sha256"] = _sha(gate.evidence / "portal.json")
        checked = json.loads(text)
        counts = _counts(checked)
        quality["gates"].update(counts)

        failed = [n for c in counts.values() for n in c["failed"]]
        if not counts["functional"]["checks"] or not counts["accessibility"]["checks"]:
            raise Problem("the checker ran no functional or no accessibility checks")
        if failed or checked.get("failed") or not clean:
            report["outcome"] = "failed"
        elif done.returncode or checked.get("passed") is not True:
            raise Problem(f"the checker exited {done.returncode} without a failed check")
        else:
            report["outcome"] = "passed"
    except Problem as exc:
        report.update(outcome="error", error=str(exc))
    report["quality"] = quality
    report["total_seconds"] = round(time.monotonic() - started, 1)
    return report
