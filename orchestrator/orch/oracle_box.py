#!/usr/bin/env -S python3 -I
"""Runs a lab's oracle in a throwaway container. The verifier calls this where it would call Python.

The oracle is untrusted. It gets no mounts, no host files, no route anywhere but the lab, and hard limits.
Its source and the flag arrive on stdin; a forwarder inside the container keeps the verifier's URL working.
Standalone on purpose: standard library only, nothing imported from the lab.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import selectors
import subprocess
import sys
import threading
import time
from pathlib import Path

REFUSED, FAULT = 125, 124
BASE = re.compile(r"^http://127\.0\.0\.1:(\d{1,5})$")
MAX_SOURCE = 1_000_000

INSIDE = r'''
import base64, json, pathlib, runpy, socket, socketserver, sys, threading
job = json.loads(sys.stdin.buffer.read())
for name, data in job["files"].items():
    path = pathlib.Path("/tmp/oracle", name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(base64.b64decode(data))
pathlib.Path("/tmp/flag").write_text(job["flag"])
def pipe(source, sink):
    try:
        while data := source.recv(65536):
            sink.sendall(data)
        sink.shutdown(socket.SHUT_WR)
    except OSError:
        pass
class Forward(socketserver.BaseRequestHandler):
    def handle(self):
        with socket.create_connection((job["lab"], 3000), 15) as lab:
            lab.settimeout(None)
            back = threading.Thread(target=pipe, args=(lab, self.request), daemon=True)
            back.start()
            pipe(self.request, lab)
            back.join(30)
socketserver.ThreadingTCPServer.daemon_threads = True
server = socketserver.ThreadingTCPServer(("127.0.0.1", job["port"]), Forward)
threading.Thread(target=server.serve_forever, daemon=True).start()
sys.argv = ["/tmp/oracle/oracle.py", "--base-url", "http://127.0.0.1:%d" % job["port"], "--flag-file", "/tmp/flag",
            "--expect", job["expect"]]
sys.path.insert(0, "/tmp/oracle")
runpy.run_path(sys.argv[0], run_name="__main__")
'''


def container_args(box: dict, expect: str) -> list[str]:
    limits = box["oracle"]
    memory = f"{limits['memory_mb']}m"
    labels = [x for k in ("runner", "job") for x in ("--label", f"orch.{k}={box[k]}")]
    return ["run", "-i", "--name", f"orch-oracle-{box['runner']}-{box['job']}-{expect}", *labels,
            "--network", box["network"], "--sysctl", "net.ipv6.conf.all.disable_ipv6=1",
            "--user", "65534:65534", "--read-only", "--tmpfs", "/tmp:size=16m", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges", "--memory", memory, "--memory-swap", memory, "--cpus", "1",
            "--pids-limit", "64", "--ulimit", "nofile=256:256", "--log-driver", "none",
            limits["image"], "python", "-I", "-c", INSIDE]


def parse(argv: list[str], box: dict) -> tuple[Path, int, Path, str]:
    """Accept exactly the factory verifier's call for this lab, and nothing else."""
    folder = Path(box["lab"]) / "oracle"
    if len(argv) != 7 or [argv[1], argv[3], argv[5]] != ["--base-url", "--flag-file", "--expect"] \
            or Path(argv[0]) != folder / "oracle.py" or argv[6] not in ("vulnerable", "blocked"):
        raise ValueError("not the verifier's oracle call")
    url = BASE.match(argv[2])
    if not url:
        raise ValueError("the lab must be on loopback")
    return folder, int(url[1]), Path(argv[4]), argv[6]


def sources(folder: Path) -> tuple[dict, str]:
    files, digest, total = {}, hashlib.sha256(), 0
    for path in sorted(folder.rglob("*")):
        if "__pycache__" in path.parts:
            continue
        if path.is_symlink():
            raise ValueError("the oracle folder contains links")
        if path.is_file():
            data = path.read_bytes()
            total += len(data)
            if total > MAX_SOURCE:
                raise ValueError("the oracle folder is too large")
            name = path.relative_to(folder).as_posix()
            files[name] = base64.b64encode(data).decode()
            digest.update(f"{name}\0{hashlib.sha256(data).hexdigest()}\n".encode())
    return files, digest.hexdigest()


def capture(command: list[str], stdin: bytes, timeout: float, limit: int, kill) -> tuple[int, bytes, str | None]:
    """Run, keeping at most `limit` bytes of output; kill the container on either bound."""
    proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def feed() -> None:  # beside the reader: a full pipe either way must not stop the clock or the other side
        try:
            proc.stdin.write(stdin)
            proc.stdin.close()
        except (OSError, ValueError):
            pass

    feeder = threading.Thread(target=feed, daemon=True)
    feeder.start()
    out, fault, deadline = bytearray(), None, time.monotonic() + timeout
    with selectors.DefaultSelector() as ready:
        ready.register(proc.stdout, selectors.EVENT_READ)
        while True:
            if time.monotonic() > deadline:
                fault = "timeout"
                break
            if ready.select(0.2):
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    break
                out += chunk
                if len(out) > limit:
                    fault = "output limit"
                    break
    if not fault:
        try:
            proc.wait(30)
        except subprocess.TimeoutExpired:
            fault = "did not exit"
    if fault:
        # Drop the client before killing the container: while its stream goes unread, the daemon blocks "kill".
        proc.kill()
        proc.stdout.close()
        proc.wait()
        kill()
    else:
        proc.stdout.close()
    feeder.join(5)
    return proc.returncode, bytes(out[:limit]), fault


def main(argv: list[str]) -> int:
    box = json.loads(os.environ["ORCH_SANDBOX"])
    try:
        folder, port, flag_file, expect = parse(argv, box)
        files, source_digest = sources(folder)
    except (ValueError, OSError) as exc:
        print(f"oracle sandbox refused: {exc}", file=sys.stderr)
        return REFUSED
    docker = box["docker"]

    def run(*args: str) -> str:
        return subprocess.run([*docker, *args], capture_output=True, text=True, timeout=60).stdout.strip()

    name = f"orch-oracle-{box['runner']}-{box['job']}-{expect}"
    forwarders = [n for n in run("ps", "--filter", f"publish={port}", "--filter", f"label=orch.runner={box['runner']}",
                                 "--format", "{{.Names}}").split() if n.endswith("-fwd")]
    image_id = run("image", "inspect", "-f", "{{.Id}}", box["oracle"]["image"])
    started, code, out, fault = time.monotonic(), REFUSED, b"", "sandbox did not start"
    if len(forwarders) == 1:
        job = {"files": files, "flag": flag_file.read_text(encoding="utf-8"), "port": port, "expect": expect,
               "lab": forwarders[0].removesuffix("-fwd")}
        run("rm", "-f", name)
        try:
            code, out, fault = capture([*docker, *container_args(box, expect)], json.dumps(job).encode(),
                                       box["oracle"]["timeout_s"], box["oracle"]["output_bytes"],
                                       lambda: run("kill", name))
            if run("inspect", "-f", "{{.State.OOMKilled}}", name) == "true":
                fault = "memory limit"
            elif not fault and code >= 125:
                fault = "sandbox failed" if code < 128 else "killed"
        finally:
            run("rm", "-f", name)
    record = {"expect": expect, "exit": code, "fault": fault, "seconds": round(time.monotonic() - started, 1),
              "oracle_sha256": source_digest, "output_sha256": hashlib.sha256(out).hexdigest(),
              "image_id": image_id, "limits": box["oracle"]}
    evidence = Path(box["evidence"])
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence / f"{expect}.json").write_text(json.dumps(record), encoding="utf-8")
    sys.stdout.buffer.write(out)
    if fault:
        print(f"\noracle sandbox: {fault}")
        return FAULT
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
