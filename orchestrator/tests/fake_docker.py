"""Stands in for the docker CLI in unit tests: records calls and answers what the runner and sandbox ask."""
import json
import os
import pathlib
import sys

args = sys.argv[1:]
with open(pathlib.Path(__file__).with_suffix(".calls") if "FAKE_LOG" not in os.environ else os.environ["FAKE_LOG"],
          "a") as log:
    log.write(json.dumps(args) + "\n")
if args[:2] == ["run", "--rm"]:
    print("BLOCKED")
elif args[:1] == ["logs"]:
    print(json.dumps({"port": 1, "ips": ["192.0.2.1"]}))
elif args[:1] == ["ps"] and any(a.startswith("publish=") for a in args):
    print("vwf-verify-lab-secure-fwd")
elif args[:2] == ["image", "inspect"]:
    print("sha256:fake")
elif args[:1] == ["inspect"]:
    print("false")
elif args[:2] == ["run", "-i"]:
    job = json.loads(sys.stdin.read())
    print("PASS  sandboxed")
    sys.exit(int(__import__("base64").b64decode(job["files"].get("exit", "MA=="))))
