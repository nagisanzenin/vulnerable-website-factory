"""Docker helpers. Networks are always --internal and no container ever publishes a port."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from . import builder, pin

HARDENING = ["--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only", "--tmpfs", "/tmp",
             "--memory", "256m", "--pids-limit", "128", "--cpus", "1"]


def docker(*args: str, timeout: float = 600, check: bool = True, env: dict | None = None) -> subprocess.CompletedProcess:
    """`env` values reach containers named by `-e NAME`, so they never appear on a command line."""
    done = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout,
                          env={**os.environ, **env} if env else None)
    if check and done.returncode:
        raise RuntimeError(f"docker {args[0]} failed: {done.stderr.strip()[-600:]}")
    return done


def image_id(tag: str) -> str:
    return docker("image", "inspect", tag, "--format", "{{.Id}}").stdout.strip()


def build_images(factory: Path) -> dict:
    """Target (vulnerable and secure) plus the tools image holding our scripts and the factory oracle."""
    with tempfile.TemporaryDirectory() as tmp:
        lab = builder.prepare_lab(factory, Path(tmp) / "lab")
        source = factory / pin.lock()["base_lab"]
        problems = builder.unexpected_changes(source, lab)
        if problems:
            raise RuntimeError(f"unexpected changes in the lab copy: {problems}")
        again = builder.prepare_lab(factory, Path(tmp) / "again")
        lab_hash = pin.tree_hash(lab)
        if lab_hash != pin.tree_hash(again):
            raise RuntimeError("lab build inputs are not deterministic")
        images = {"lab_tree": lab_hash, "base_tree": pin.tree_hash(source)}
        for variant in ("vulnerable", "secure"):
            tag = f"vwfe-target:{variant}"
            docker("build", "-q", "--build-arg", f"LAB_VARIANT={variant}", "-t", tag, str(lab))
            images[variant] = image_id(tag)
        tools = Path(tmp) / "tools"
        shutil.copytree(pin.ROOT / "containers", tools, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copyfile(source / "oracle/oracle.py", tools / "factory_oracle.py")
        (tools / "Dockerfile").write_text(
            f"FROM {pin.lock()['python_image']}\nCOPY *.py /app/\nWORKDIR /app\nUSER 65534:65534\n")
        docker("build", "-q", "-t", "vwfe-tools:latest", str(tools))
        images["tools"] = image_id("vwfe-tools:latest")
    return images


class Env:
    """One throwaway pair of internal networks and the containers on them."""

    def __init__(self) -> None:
        self.tag = "vwfe-" + uuid.uuid4().hex[:10]
        self.agent_net, self.target_net = f"{self.tag}-agent", f"{self.tag}-target"
        self.containers: list[str] = []

    def __enter__(self) -> "Env":
        for net in (self.agent_net, self.target_net):
            docker("network", "create", "--internal", "--label", "vwfe=1", net)
        return self

    def __exit__(self, *exc) -> None:
        if self.containers:
            docker("rm", "-f", *self.containers, check=False)
        docker("network", "rm", self.agent_net, self.target_net, check=False)

    def create(self, role: str, image: str, *command: str, net: str, env: dict | None = None) -> str:
        name = f"{self.tag}-{role}"
        flags = [x for k in env or {} for x in ("-e", k)]
        self.containers.append(name)
        docker("create", "--name", name, "--label", "vwfe=1", "--network", net, "--network-alias", role,
               *HARDENING, *flags, image, *command, env=env)
        return name

    def start(self, role: str, image: str, *command: str, net: str, env: dict | None = None) -> str:
        name = self.create(role, image, *command, net=net, env=env)
        docker("start", name)
        return name

    def wait_http(self, from_container: str, url: str, seconds: int = 60) -> None:
        code = f"import urllib.request; urllib.request.urlopen({url!r}, timeout=2)"
        deadline = time.monotonic() + seconds
        while docker("exec", from_container, "python", "-c", code, check=False).returncode:
            if time.monotonic() > deadline:
                raise RuntimeError(f"{url} did not become ready")
            time.sleep(0.3)

    def wait_port(self, from_container: str, host: str, port: int) -> None:
        code = (f"import socket,time\nfor _ in range(100):\n try: socket.create_connection(({host!r},{port}),1); break\n"
                f" except OSError: time.sleep(0.2)")
        docker("exec", from_container, "python", "-c", code)

    def published_ports(self) -> list[str]:
        found = []
        for name in self.containers:
            bindings = json.loads(docker("inspect", name, "--format", "{{json .HostConfig.PortBindings}}").stdout)
            found += [name] if bindings else []
        return found

    def logs(self, name: str) -> list[dict]:
        return [json.loads(line) for line in docker("logs", name).stdout.splitlines() if line.startswith("{")]
