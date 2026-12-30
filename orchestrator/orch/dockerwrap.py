"""The only Docker the factory verifier can reach from a runner (through FACTORY_DOCKER).

Accepts exactly the calls the verifier makes and refuses everything else. A lab runs on an internal
network with no route out, with limits and no mounts; a small trusted forwarder publishes it on loopback.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
PUBLISH = re.compile(r"^127\.0\.0\.1:\d{1,5}:3000$")
FORWARD = """import asyncio, sys
async def pipe(r, w):
    try:
        while data := await r.read(65536):
            w.write(data); await w.drain()
    except OSError: pass
    finally: w.close()
async def serve(r, w):
    try: up_r, up_w = await asyncio.open_connection(sys.argv[1], 3000)
    except OSError: return w.close()
    await asyncio.gather(pipe(r, up_w), pipe(up_r, w))
async def main():
    async with await asyncio.start_server(serve, '0.0.0.0', 3000) as s: await s.serve_forever()
asyncio.run(main())
"""


class Refused(Exception):
    pass


def translate(argv: list[str], box: dict) -> list[list[str]]:
    labels = [x for k in ("runner", "job", "expires") for x in ("--label", f"orch.{k}={box[k]}")]
    match argv:
        case ["run", "-d", "--name", name, "--label", "vwf.verify=1", "-p", publish, "--env-file", env, image] if (
                NAME.match(name) and PUBLISH.match(publish) and NAME.match(image.replace(":", "-"))):
            harden = ["--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--pids-limit", str(box["pids"]),
                      "--cpus", str(box["cpus"]), "--sysctl", "net.ipv6.conf.all.disable_ipv6=1",
                      "--log-driver", "json-file", "--log-opt", "max-size=50m", "--log-opt", "max-file=2"]
            memory = ["--memory", f"{box['memory_mb']}m", "--memory-swap", f"{box['memory_mb']}m"]
            frozen = ["--read-only", "--tmpfs", "/tmp"] if box["read_only"] else []
            forwarder = f"{name}-fwd"
            return [["run", "-d", "--name", name, "--network", box["network"], *labels, *harden, *memory, *frozen,
                     "--env-file", env, image],
                    ["create", "--name", forwarder, "--network", "bridge", "-p", publish, *labels, *harden,
                     "--memory", "64m", "--read-only", "--user", "65534:65534", box["forwarder_image"],
                     "python", "-c", FORWARD, name],
                    ["network", "connect", box["network"], forwarder],
                    ["start", forwarder]]
        case ["build", *rest]:
            positional, tags, i = [], [], 0
            while i < len(rest):
                if rest[i] in ("-q", "--progress=auto"):
                    i += 1
                elif rest[i] == "-t" and i + 1 < len(rest):
                    tags.append(rest[i + 1])
                    i += 2
                elif rest[i] == "--build-arg" and i + 1 < len(rest) and rest[i + 1].startswith("LAB_VARIANT="):
                    i += 2
                elif not rest[i].startswith("-"):
                    positional.append(rest[i])
                    i += 1
                else:
                    raise Refused(f"build option {rest[i]} is not allowed")
            if positional == [box["lab"]] and len(tags) == 1 and tags[0].startswith("vwf-verify-"):
                # A lab's Dockerfile is untrusted: it gets no network. Chassis labs need none to build.
                return [["build", "--network", "none", *labels, *rest]]
        case ["image", "inspect", "-f", _, image] if not image.startswith("-"):
            return [argv]
        case ["inspect", "-f", "{{.State.Running}}", name] if NAME.match(name):
            return [argv]
        case ["info"]:  # asked only whether the daemon answers; the host's details are not handed out
            return [["version", "--format", "{{.Server.Version}}"]]
        case ["rm", "-f", "--", name] if NAME.match(name):
            return [["rm", "-f", "--", name, f"{name}-fwd"]]
        case ["logs", name] if NAME.match(name):
            return [argv]
        case ["logs", "--tail", count, name] if count.isdigit() and NAME.match(name):
            return [argv]
        case ["rmi", "-f", image] if image.startswith("vwf-verify-"):
            return [argv]
    raise Refused(f"docker {' '.join(argv[:2])} is not allowed here")


def main() -> int:
    box = json.loads(os.environ["ORCH_SANDBOX"])
    try:
        commands = translate(sys.argv[1:], box)
    except Refused as exc:
        print(f"sandbox: {exc}", file=sys.stderr)
        return 125
    for i, command in enumerate(commands):
        # Only the first command's output is the verifier's business; later ones must not add to it.
        done = subprocess.run([*box["docker"], *command], capture_output=len(commands) > 1 and i > 0)
        if done.returncode:
            if len(commands) > 1:
                sys.stderr.buffer.write(done.stderr or b"")
                name = sys.argv[4]
                subprocess.run([*box["docker"], "rm", "-f", "--", name, f"{name}-fwd"], capture_output=True)
            return done.returncode
    return 0


if __name__ == "__main__":
    sys.exit(main())
