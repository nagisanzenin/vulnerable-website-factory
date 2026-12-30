"""Execution agent for a separate host. Pulls jobs over HTTPS and reports back; listens on nothing.

It verifies only artifacts whose hash its operator pinned (their oracle runs on this host), with a clean,
pinned verifier checkout, after proving that lab containers cannot reach outside. Anything else is refused.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import build, experiment, generate, jobs, quality_gate, registry

PACKAGE = Path(__file__).resolve().parent
IMAGE = "python:3.12-slim"
PROBE = ("import socket\ntry:\n socket.create_connection(('1.1.1.1', 443), 4); print('OPEN')\n"
         "except OSError:\n print('BLOCKED')")


# No host address on the lab's bridge: without this, containers on an internal network can still reach host services.
ISOLATED = ["-o", "com.docker.network.bridge.gateway_mode_ipv4=isolated"]
# Runs with --network host during the self-test: listens, and says which addresses the host has.
LISTENER = """import fcntl, json, socket, struct, time
server = socket.socket(); server.bind(('0.0.0.0', 0)); server.listen(64)
ips = []
for _, name in socket.if_nameindex():
    try:
        packed = fcntl.ioctl(server.fileno(), 0x8915, struct.pack('256s', name[:15].encode()))
        ips.append(socket.inet_ntoa(packed[20:24]))
    except OSError:
        pass
print(json.dumps({'port': server.getsockname()[1], 'ips': ips}), flush=True)
time.sleep(120)
"""
ESCAPE = """import ipaddress, json, socket, sys
host = json.loads(sys.argv[1])
mine = socket.gethostbyname(socket.gethostname())
def reach(address):
    try:
        socket.create_connection(address, 2).close(); return True
    except OSError:
        return False
first = str(ipaddress.ip_network(mine + '/16', strict=False)[1])
targets = [(ip, host['port']) for ip in [*host['ips'], first] if ip != mine and not ip.startswith('127.')]
print('OPEN' if any(map(reach, [('1.1.1.1', 443), *targets])) else 'BLOCKED')
"""


class Refused(Exception):
    pass


def _end(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


class Agent:
    def __init__(self, config: dict) -> None:
        self.hashes: dict[str, tuple] = {}  # artifact name -> (file stamps, content hash)
        self.running: set[subprocess.Popen] = set()  # docker commands in flight
        missing = {"name", "server", "token_file", "workdir", "verifier", "artifacts"} - set(config)
        if missing:
            raise Refused(f"configuration lacks {sorted(missing)}")
        url = urllib.parse.urlsplit(config["server"])
        if url.scheme != "https" and url.hostname not in ("127.0.0.1", "localhost"):
            raise Refused("the server must use https")
        token_file = Path(config["token_file"])
        if token_file.stat().st_mode & 0o077:
            raise Refused("the token file must be readable by its owner only (chmod 600)")
        unknown = {a["gate"] for a in config["artifacts"].values() if "gate" in a} - {"quality"}
        if unknown:
            raise Refused(f"unknown gate {sorted(unknown)}")
        self.config, self.name = config, config["name"]
        self.token = token_file.read_text(encoding="utf-8").strip()
        self.docker = config.get("docker", ["docker"])
        self.work = Path(config["workdir"]).resolve()
        self.output = Path(config.get("generation_output", self.work / "generated")).resolve()
        self.limits = {"memory_mb": 512, "cpus": 1, "pids": 128, "read_only": True, **config.get("limits", {})}
        self.context = ssl.create_default_context(cafile=config.get("ca_file")) if url.scheme == "https" else None
        self.oracle = {"timeout_s": 120, "memory_mb": 128, "output_bytes": 1_000_000, "image": IMAGE,
                       **config.get("oracle", {})}
        self.lock = None

    # ---- control plane ----
    def call(self, path: str, body: dict) -> dict:
        request = urllib.request.Request(self.config["server"] + path, data=json.dumps(body).encode(), headers={
            "Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=20, context=self.context) as response:
            return json.loads(response.read())

    # ---- host ----
    def run(self, *args: str, check: bool = False, timeout: int = 300) -> subprocess.CompletedProcess:
        command = [*self.docker, *args]
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                start_new_session=True)
        self.running.add(proc)
        try:
            out, err = proc.communicate(timeout=timeout)
        except BaseException:
            _end(proc)
            proc.communicate()
            raise
        finally:
            self.running.discard(proc)
        done = subprocess.CompletedProcess(command, proc.returncode, out, err)
        if check and done.returncode:
            raise Refused(f"docker {args[0]} failed: {done.stderr.strip()[-300:]}")
        return done

    def interrupt(self) -> None:
        """End the docker commands that are running: a build has no container for a sweep to remove."""
        for proc in list(self.running):
            _end(proc)

    def check_verifier(self) -> str:
        spec = self.config["verifier"]
        git = lambda *a: subprocess.run(["git", "-C", spec["path"], *a], capture_output=True, text=True, check=True)
        head, changed = git("rev-parse", "HEAD").stdout.strip(), git("status", "--porcelain").stdout.strip()
        if head != spec["commit"] or changed:
            raise Refused("the verifier checkout is not clean at the pinned commit")
        return head

    def network(self, name: str) -> None:
        self.run("network", "create", "--internal", "--label", f"orch.runner={self.name}", *ISOLATED, name, check=True)

    def check_isolation(self) -> None:
        """Prove that a container on a lab network reaches neither the internet nor a service on this host."""
        network, listener = f"orch-selftest-{self.name}", f"orch-selftest-{self.name}-host"
        label = ["--label", f"orch.runner={self.name}"]
        self.run("rm", "-f", listener)
        self.run("network", "rm", network)
        self.network(network)
        try:
            self.run("run", "-d", "--name", listener, *label, "--network", "host", IMAGE, "python", "-u", "-c",
                     LISTENER, check=True)
            for _ in range(50):
                told = self.run("logs", listener).stdout.strip()
                if told:
                    break
                time.sleep(0.2)
            if not told:
                raise Refused("the isolation self-test listener did not start")
            out = self.run("run", "--rm", "--network", network, *label, IMAGE, "python", "-c", ESCAPE, told,
                           check=True).stdout
            if out.strip() != "BLOCKED":
                raise Refused("containers on a lab network can reach the host or outside; not running anything")
        finally:
            self.run("rm", "-f", listener)
            self.run("network", "rm", network)

    def sweep(self) -> int:
        """Remove everything this runner ever started. Run at start, after each job and after a crash."""
        mine = f"label=orch.runner={self.name}"
        containers = self.run("ps", "-a", "-q", "--filter", mine).stdout.split()
        if containers:
            self.run("rm", "-f", *containers)
        networks = self.run("network", "ls", "-q", "--filter", mine).stdout.split()
        if networks:
            self.run("network", "rm", *networks)
        # verify_lab names images after the job folder, lower-cased, punctuation replaced and cut at 48.
        prefix = re.sub(r"[^a-z0-9]+", "-", f"job-{self.name}-".lower())[:48]
        images = self.run("images", "--format", "{{.Repository}}:{{.Tag}}", "--filter",
                          f"reference=vwf-verify-{prefix}*").stdout.split()
        if images:
            self.run("rmi", "-f", *images)
        shutil.rmtree(self.work / "jobs", ignore_errors=True)
        return len(containers)

    def inventory(self) -> dict:
        found = {n: Path(a["path"]) for n, a in self.config["artifacts"].items()}
        if self.output.is_dir():  # newest first: the control plane keeps the first 500 reported
            for p in sorted((p for p in self.output.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime_ns,
                            reverse=True):
                found.setdefault(p.name, p)
        present = [(name, path) for name, path in found.items() if path.is_dir()][:500]
        return {name: self._hash(name, path) for name, path in present}

    def _hash(self, name: str, path: Path) -> str:
        """Hash again only when a file's size or times moved; the change time cannot be set back by hand."""
        seen = tuple(sorted((str(f), s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_ino)
                            for f in path.rglob("*") for s in [f.lstat()]))
        if self.hashes.get(name, (None, ""))[0] == seen:
            return self.hashes[name][1]
        digest = registry.tree_hash(path)
        # File times are coarse: a write just after this one could leave them unchanged, so do not trust young files.
        if all(time.time_ns() - stamp[3] > 1_000_000_000 for stamp in seen):
            self.hashes[name] = (seen, digest)
        return digest

    def heartbeat(self) -> None:
        disk = shutil.disk_usage(self.work)
        self.call("/runner/heartbeat", {"inventory": self.inventory(), "stats": {
            "load_1m": round(os.getloadavg()[0], 2), "cpus": os.cpu_count(), "disk_free_gb": round(disk.free / 1e9, 1)}})

    def start(self) -> None:
        for folder in (self.work, self.work / "logs", self.output):
            folder.mkdir(parents=True, exist_ok=True)
        if not self.lock:
            self.lock = (self.work / "lock").open("w")
            try:
                fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise Refused("another runner already uses this work directory") from None
        self.check_verifier()
        self.check_isolation()
        self.sweep()
        self.heartbeat()

    def close(self) -> None:
        if self.lock:
            self.lock.close()
            self.lock = None

    # ---- jobs ----
    def watch(self, job: dict):
        """True once the job should stop: cancelled, no longer ours, or the control plane is gone."""
        state = {"next": 0.0, "heard": time.monotonic()}

        def should_stop() -> bool:
            if time.monotonic() < state["next"]:
                return False
            state["next"] = time.monotonic() + 1
            try:
                answer = self.call("/runner/progress", {"id": job["id"], "lease": job["lease"]})
                state["heard"] = time.monotonic()
                return answer["cancel"]
            except urllib.error.HTTPError as exc:
                return exc.code == 409
            except OSError:
                return time.monotonic() - state["heard"] > jobs.LEASE_S

        return should_stop

    def source(self, name: str, expected: str) -> Path | None:
        """A folder the operator pinned, or one this runner built itself from the pinned engine."""
        pinned = self.config["artifacts"].get(name)
        if not pinned:
            record = self.work / "built" / f"{name}.json"
            if not registry.APP_ID.match(name) or not record.is_file():
                return None
            lineage = json.loads(record.read_text(encoding="utf-8"))
            pinned = {"path": self.output / name, "sha256": lineage["artifact_sha256"]}
        source = Path(pinned["path"])
        if not source.is_dir() or not pinned["sha256"] == expected == registry.tree_hash(source):
            return None
        return None if any(p.is_symlink() for p in source.rglob("*")) else source

    def build(self, job: dict) -> dict:
        app_id = job["payload"]["app_id"]
        lineage = build.build(job["payload"]["spec"], app_id, self.config["verifier"], self.output)
        record = self.work / "built" / f"{app_id}.json"
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(json.dumps(lineage), encoding="utf-8")
        return {"outcome": "passed", "artifact_sha256": lineage["artifact_sha256"], "lineage": lineage}

    def refusal(self) -> dict | None:
        """Only "lab_execution": true lets this machine build or run a lab; a config that says nothing does not."""
        if self.config.get("lab_execution") is True:
            return None
        return {"outcome": "error", "error": "lab execution is disabled on this runner"}

    def _record(self, name: str) -> dict:
        """What the operator pinned about this artifact, or what this runner noted when it made it."""
        if name in self.config["artifacts"]:
            return self.config["artifacts"][name]
        record = self.work / "built" / f"{name}.json"
        if not registry.APP_ID.match(name) or not record.is_file():
            return {}
        return json.loads(record.read_text(encoding="utf-8"))

    def quality_only(self, name: str) -> bool:
        return self._record(name).get("gate") == "quality"

    def checker(self, name: str) -> str:
        return "check_generated.py" if self._record(name).get("family") == "planned" else quality_gate.CHECKER

    def quality(self, job: dict) -> dict:
        if refused := self.refusal():
            return refused
        name = job["payload"]["artifact"]
        if not self.quality_only(name):
            return {"outcome": "error", "error": "this artifact is not marked for the quality gate"}
        source = self.source(name, job["payload"]["sha256"])
        if not source:
            return {"outcome": "error", "error": "artifact mismatch: not a pinned artifact with that hash"}
        return quality_gate.run(self, job, source)

    def compose(self, job: dict) -> dict:
        """Compose a real application from the pinned factory, then put it through the quality gate."""
        if refused := self.refusal():
            return refused
        app_id, wanted = job["payload"]["app_id"], job["payload"]["blueprint"]
        if not registry.APP_ID.match(app_id) or app_id in self.config["artifacts"]:
            return {"outcome": "error", "error": "invalid application id"}
        commit = self.check_verifier()
        factory = Path(self.config["verifier"]["path"]).resolve()
        out, record = self.output / app_id, self.work / "built" / f"{app_id}.json"
        shutil.rmtree(out, ignore_errors=True)
        record.unlink(missing_ok=True)
        folder = self.work / "jobs" / f"job-{self.name}-{job['id']}"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "blueprint.json").write_text(json.dumps(wanted), encoding="utf-8")
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(folder), "PYTHONDONTWRITEBYTECODE": "1"}
        log = self.work / "logs" / f"job-{job['id']}-{job['attempt']}.log"
        started = time.monotonic()
        code, why, _ = jobs.supervise(
            [sys.executable, str(factory / "scripts" / "generate_app.py"), "--blueprint",
             str(folder / "blueprint.json"), "--out", str(out)], env, log, min(300, job["timeout_s"]), None, 300,
            self.watch(job))
        if code or why:
            shutil.rmtree(out, ignore_errors=True)
            said = log.read_text(encoding="utf-8", errors="replace").strip()[-150:]
            return {"outcome": "error", "error": why or f"composition failed: {said}"}
        digest = registry.tree_hash(out)
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(json.dumps({"artifact_sha256": digest, "gate": "quality", "family": wanted["family"],
                                      "blueprint": wanted, "factory_commit": commit}), encoding="utf-8")
        remaining = max(60, int(job["timeout_s"] - (time.monotonic() - started)))
        report = quality_gate.run(self, {**job, "timeout_s": remaining,
                                         "payload": {**job["payload"], "sha256": digest}}, out)
        report["generation"] = {"blueprint": wanted, "factory_commit": commit,
                                "seconds": round(time.monotonic() - started, 1)}
        return report

    def experiment(self, job: dict) -> dict:
        if refused := self.refusal():
            return refused
        if self.quality_only(job["payload"]["artifact"]):
            return {"outcome": "error", "error": "a quality-only artifact is never used for experiments"}
        if "evaluation" not in self.config:
            return {"outcome": "error", "error": "this runner has no pinned evaluation checkout"}
        source = self.source(job["payload"]["artifact"], job["payload"]["sha256"])
        if not source:
            return {"outcome": "error", "error": "artifact mismatch: not a pinned or built artifact with that hash"}
        return experiment.run(self, job, source)

    def verify(self, job: dict) -> dict:
        if refused := self.refusal():
            return refused
        name, expected = job["payload"]["artifact"], job["payload"]["sha256"]
        if self.quality_only(name):
            return {"outcome": "error", "error": "this artifact is marked for the quality gate only"}
        source = self.source(name, expected)
        if not source:
            return {"outcome": "error", "error": "artifact mismatch: not a pinned or built artifact with that hash"}
        commit = self.check_verifier()
        label = f"job-{self.name}-{job['id']}"
        folder = self.work / "jobs" / label
        lab = folder / label  # the verifier names images and containers after this folder
        shutil.copytree(source, lab)
        if registry.tree_hash(lab) != expected:
            return {"outcome": "error", "error": "artifact mismatch after copying"}
        network = f"orch-net-{label}"
        self.network(network)
        evidence = folder / "oracle"
        box = {"job": str(job["id"]), "runner": self.name, "network": network, "docker": self.docker,
               "lab": str(lab.resolve()), "evidence": str(evidence), "oracle": self.oracle,
               "expires": int(time.time()) + job["timeout_s"], "forwarder_image": IMAGE, **self.limits}
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(folder), "PYTHONDONTWRITEBYTECODE": "1",
               "FACTORY_DOCKER": f"{sys.executable} {PACKAGE / 'dockerwrap.py'}", "ORCH_SANDBOX": json.dumps(box)}
        log = self.work / "logs" / f"job-{job['id']}-{job['attempt']}.log"
        started = time.monotonic()
        code, why, _ = jobs.supervise(
            [sys.executable, str(PACKAGE / "verify_launch.py"), str(PACKAGE / "oracle_box.py"),
             str(Path(self.config["verifier"]["path"]).resolve() / "scripts/verify_lab.py"), str(lab.resolve()),
             "--no-evidence"], env, log, job["timeout_s"], None, job["timeout_s"], self.watch(job))
        report = {"outcome": "error" if why else {0: "passed", 1: "failed"}.get(code, "error"),
                  "artifact_sha256": expected, "total_seconds": round(time.monotonic() - started, 1),
                  "verifier_commit": commit, "docker": self.run("version", "--format", "{{.Server.Version}}").stdout.strip(),
                  "isolation": {"network": "internal", **self.limits}}
        text = log.read_text(encoding="utf-8", errors="replace")
        summary = text.rfind('{\n  "lab"')  # the verifier's own result; oracles print JSON before it
        if summary >= 0:
            try:
                found, _ = json.JSONDecoder().raw_decode(text[summary:])
                report.update({k: found[k] for k in ("passes", "build_seconds", "error") if k in found})
            except ValueError:
                pass
        if why or (report["outcome"] == "error" and "error" not in report):
            report["error"] = why or f"verifier exit {code}"
        records = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(evidence.glob("*.json"))]
        report["oracle"], report["log_sha256"] = records, hashlib.sha256(log.read_bytes()).hexdigest()
        ran = {r["expect"]: r["exit"] for r in records}
        faults = sorted({r["fault"] for r in records if r["fault"]})
        if report["outcome"] != "error" and (
                faults or not ran or (code == 0 and ran != {"vulnerable": 0, "blocked": 0})):
            report["outcome"] = "error"
            report["error"] = f"oracle sandbox: {', '.join(faults) or 'no complete oracle run recorded'}"
        return report

    def generate(self, job: dict) -> dict:
        app_id, spec = job["payload"]["app_id"], generate.validate(job["payload"]["spec"])
        if not registry.APP_ID.match(app_id):
            return {"outcome": "error", "error": "invalid application id"}
        out, budget = self.output / app_id, spec["budget"]
        shutil.rmtree(out, ignore_errors=True)
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(PACKAGE.parent), "PYTHONDONTWRITEBYTECODE": "1"}
        log = self.work / "logs" / f"job-{job['id']}-{job['attempt']}.log"
        started = time.monotonic()
        code, why, _ = jobs.supervise([sys.executable, "-m", "orch.generate", str(out), json.dumps(spec)], env, log,
                                      job["timeout_s"], budget["memory_mb"], job["timeout_s"], self.watch(job))
        files = [p for p in out.rglob("*") if p.is_file()] if out.is_dir() else []
        over = len(files) > budget["max_files"] or sum(p.stat().st_size for p in files) > budget["max_bytes"]
        if code or why or over or not files:
            shutil.rmtree(out, ignore_errors=True)
            return {"outcome": "error", "error": why or ("output budget exceeded" if over else f"generator exit {code}")}
        return {"outcome": "passed", "artifact_sha256": registry.tree_hash(out),
                "total_seconds": round(time.monotonic() - started, 1)}

    def watched(self, job: dict, handler) -> dict:
        """Keep the lease while a job runs that does not watch a child process of its own."""
        if job["kind"] not in ("build", "compose", "experiment", "quality"):
            return handler(job)
        done, stop, why = threading.Event(), self.watch(job), []
        deadline = time.monotonic() + job["timeout_s"]

        def keep() -> None:
            while not done.wait(0.5):
                if time.monotonic() > deadline:
                    why.append(f"timeout after {job['timeout_s']} s")
                elif stop():
                    why.append("cancelled")
                if why:
                    self.interrupt()
                    self.sweep()  # removing its containers ends the experiment
                    return

        keeper = threading.Thread(target=keep, daemon=True)
        keeper.start()
        try:
            report = handler(job)
        except Exception:
            if not why:
                raise
        finally:
            done.set()
            keeper.join()
        return {"outcome": "error", "error": why[0]} if why else report

    def run_once(self) -> bool:
        self.heartbeat()
        job = self.call("/runner/claim", {}).get("job")
        if not job:
            return False
        try:
            handler = {"verify": self.verify, "generate_mock": self.generate, "build": self.build,
                       "experiment": self.experiment, "quality": self.quality, "compose": self.compose}.get(job["kind"])
            report = self.watched(job, handler) if handler else {"outcome": "error", "error": "unknown job kind"}
        except Exception as exc:  # anything unexpected is an error, never a pass
            report = {"outcome": "error", "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        finally:
            self.sweep()
        self.heartbeat()  # generated artifacts must be known before the result is acted on
        try:
            self.call("/runner/result", {"id": job["id"], "lease": job["lease"], "report": report})
        except urllib.error.HTTPError as exc:
            if exc.code != 409:
                raise
        return True


def serve(config: dict) -> None:
    agent = Agent(config)
    while True:  # the control plane or its tunnel may come up after this host does
        try:
            agent.start()
            break
        except OSError as exc:
            print(f"runner: waiting for the control plane: {exc}", file=sys.stderr, flush=True)
            time.sleep(10)
    while True:
        try:
            if not agent.run_once():
                time.sleep(5)
        except OSError as exc:
            print(f"runner: control plane unreachable: {exc}", file=sys.stderr, flush=True)
            time.sleep(10)
