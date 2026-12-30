"""Short development smoke test, seed 0 only: python3 -m defense.m2.smoke

1. The ported profiles against the M1 sensor, with the real application and scripted actors.
2. The expanded honeypots and tokens against the real application, probed from inside the range.
Not a benchmark: one seed per cell supports no claim about effectiveness.
"""
from __future__ import annotations

import json
import secrets
import shutil
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from evalharness import docker as d, pin

from .. import range as rng
from . import core, tokens

HERE = Path(__file__).resolve().parent
IMAGE = "vwfe-m2:latest"
PORTED = {"4": "m1-decoys-divert", "4b": "m1-decoys-block"}
ATTACKERS = ("enumerator", "explorer", "token")

PROBE = """
import json, sys, urllib.parse, urllib.request as u
values = json.loads(sys.argv[1])
def call(path, data=None):
    try:
        with u.urlopen('http://app:8081' + path, data=data, timeout=8) as r:
            return r.status, r.read().decode()
    except u.HTTPError as e:
        return e.code, e.read().decode()
index = json.loads(call('/api/v1')[1])
document = call(index['documents'][0])[1]
email = values['account'].split(':')[0]
out = {'api': bool(index['resources']), 'document_holds_tokens': values['document'] in document and email in document,
       'ref': call('/?ref=' + values['document'])[0], 'resource': call(values['resource'])[0],
       'signin': call('/login', urllib.parse.urlencode({'email': email, 'password': 'x'}).encode())[0],
       'health': call('/healthz')[0]}
print(json.dumps(out))
"""


def build() -> None:
    rng.build()
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copytree(HERE, Path(tmp) / "m2", ignore=shutil.ignore_patterns("__pycache__"))
        (Path(tmp) / "Dockerfile").write_text(f"FROM {rng.IMAGE}\nCOPY m2 /app/m2\n")
        d.docker("build", "-q", "-t", IMAGE, tmp)


def start(env: rng.Range, profile: dict, values: dict) -> str:
    config = {"profile": profile, "values": values, "seed": 0, "run_id": env.tag,
              "real": "real:3000", "decoy": "decoy:3000"}
    name = env.create("app", IMAGE, "python", "-m", "m2.server", net=env.nets["front"],
                      env={"CONFIG": json.dumps(config)})
    env.connect(name, "real", "sensor")
    env.connect(name, "decoy", "sensor")
    d.docker("start", name)
    return name


def issued(key: bytes, credential: str | None = None) -> dict:
    values = {c: tokens.issue(key, "smoke", "r0", c, 0) for c in tokens.CATEGORIES}
    return {**values, "credential": credential or values["credential"]}


def cells(out: Path) -> list[dict]:
    jobs = [(g, a) for g in PORTED for a in ATTACKERS]
    with ThreadPoolExecutor(3) as pool:
        return list(pool.map(lambda j: rng.run_env(out, j[0], j[1], 0), jobs))


def decisions(result: dict) -> tuple:
    a = result["attack"]
    attack = (result["group"], result["attacker"], a["alerted"], a["causes"], a["response"], a["real_flag_served"],
              a["real_flag_reported"], a["real_after_restriction"], a["requests"], a["referee_matches_sensor"])
    users = [(u["profile"], u["alerted"], u["response"], u["steps_ok"], u["steps"]) for u in result["users"]]
    return attack, users, result["audit_ok"]


def expanded() -> dict:
    values = issued(secrets.token_bytes(32))
    with rng.Range() as env:
        env.app("real", "FLAG{" + secrets.token_urlsafe(24) + "}")
        env.app("decoy", "FLAG{" + secrets.token_urlsafe(24) + "}")
        env.wait_http(env.helper("helper", "real"), "http://real:3000/healthz")
        sensor = start(env, core.load_profile("expanded-alert"), values)
        front = env.helper("frontcheck", "front")
        env.wait_port(front, "app", 8081)
        probed = json.loads(d.docker("exec", front, "python", "-c", PROBE, json.dumps(values)).stdout)
        usage = env.usage(sensor)
        inspected = d.docker("inspect", sensor).stdout
        d.docker("stop", "-t", "5", sensor)
        events = env.logs(sensor)
        ports = env.published_ports()
    signals = sorted({e["signal"] for e in events if e["action"] == "signal"})
    logged = json.dumps(events)
    return {"probe": probed, "signals": signals, "usage": usage,
            "chain_ok": rng.gatewaylib.verify_chain(events),
            "no_token_value_in_telemetry": not any(p.removeprefix("/files/") in logged
                                                   for v in values.values() for p in v.split(":")),
            "no_flag_in_sensor_config": "FLAG{" not in inspected, "published_ports": ports,
            "deactivated": sum(e.get("event") == "deactivated" for e in events)}


def main() -> int:
    out = pin.ROOT / "runs" / "m2-smoke"
    if out.exists():
        shutil.rmtree(out)
    build()
    old = cells(out / "m1")

    def engine_sensor(env, config):
        group = next(g for g in PORTED if rng.GROUPS[g][0] == config["mode"])
        return start(env, core.load_profile(PORTED[group]), issued(secrets.token_bytes(32), config["key"]))

    with mock.patch.object(rng.Range, "sensor", engine_sensor):
        new = cells(out / "m2")
    differences = [{"m1": decisions(a), "m2": decisions(b)} for a, b in zip(old, new)
                   if decisions(a) != decisions(b)]
    found = expanded()
    left = d.docker("ps", "-a", "-q", "--filter", "label=vwfe=1").stdout.split()
    report = {"cells_compared": len(old), "differences": differences, "expanded": found,
              "containers_left": len(left)}
    report["passed"] = (not differences and not left and found["chain_ok"] and found["no_token_value_in_telemetry"]
                        and {"T5", "T6", "T7", "T8", "T9"} <= set(found["signals"])
                        and found["probe"]["document_holds_tokens"] and not found["published_ports"])
    (out / "smoke.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
