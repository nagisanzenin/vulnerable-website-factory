"""Stands in for the docker CLI in the quality gate tests. Runs nothing: it records calls and answers them.
The behaviour is chosen by the JSON in <this file>.mode."""
import json
import pathlib
import sys
import time

here = pathlib.Path(__file__)
args = sys.argv[1:]
with here.with_suffix(".calls").open("a") as log:
    log.write(json.dumps(args) + "\n")
mode = json.loads(here.with_suffix(".mode").read_text())
env_files = here.with_suffix(".env")
IDS = {"vwf-chassis:2": "sha256:" + "d" * 64, mode["tester"]: mode["tester"]}


def mounted(target: str) -> pathlib.Path:
    return pathlib.Path(next(a for a in args if a.split(":")[-1] == target or a.endswith(f":{target}:ro")).split(":")[0])


if args[:1] == ["version"]:
    print("28.5.2")
elif args[:2] == ["image", "inspect"]:
    name = args[-1]
    if name.startswith("vwf-verify-"):
        print("sha256:" + "e" * 64)
    elif name in IDS and name not in mode.get("missing", []):
        print(IDS[name])
    else:
        sys.exit(1)
elif args[:1] == ["build"]:
    sys.exit(mode.get("build_exit", 0))
elif args[:2] == ["run", "-d"]:
    env_files.write_text("".join(pathlib.Path(args[i + 1]).read_text() for i, a in enumerate(args) if a == "--env-file"))
elif args[:1] == ["inspect"]:
    print(mode.get("shape", "network=none ports=map[] readonly=true"))
elif args[:1] == ["run"] and any("ipaddress" in a for a in args):  # the runner's isolation self-test
    print("BLOCKED")
elif args[:1] == ["logs"]:
    print("listening")
    if mode.get("leak"):
        print(env_files.read_text().split("\n")[0].split("=", 1)[1])
elif args[:1] == ["run"] and any("# isolation-probe" in a for a in args):
    print(mode.get("probe", "ISOLATED"))
elif args[:1] == ["run"] and any("check_portal.py" in a or "check_generated.py" in a for a in args):
    time.sleep(mode.get("sleep", 0))
    if mode.get("portal") is not None:
        out = mounted("/out")
        (out / "portal.json").write_text(json.dumps(mode["portal"]))
        (out / "screenshots").mkdir()
        (out / "screenshots" / "home-1280.png").write_bytes(b"png")
    print("gate output")
    sys.exit(mode.get("portal_exit", 0))
