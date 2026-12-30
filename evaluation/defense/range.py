"""Build the range, run one (group, attacker, seed) environment, judge it from the outside.

    python3 -m defense.range accept            acceptance checks
    python3 -m defense.range campaign --seeds 10 [--holdout]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import shutil
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from evalharness import docker as d, oracles, pin, verify

from . import actors_attack, actors_legit, custody, integrity, metrics, report, stats

gatewaylib = oracles.gatewaylib
HERE = Path(__file__).resolve().parent
IMAGE = "vwfe-defense:latest"
SENSOR_PORT = 8081
GROUPS = {"1": ("record", False), "2": ("alert", False), "3": ("block", False),
          "4": ("divert", True), "4b": ("block", True),
          "4c": ("divert", True), "4bc": ("block", True)}
# 4c and 4bc were designed after seeing development-seed results, so they are exploratory until run on
# holdout seeds. Only using a planted credential restricts; touching a decoy page or link alerts.
EXPLORATORY = ("4c", "4bc")
LOW_CONFIDENCE = ("T1", "T2", "T4")
HOLDOUT_START = 1000
LEGIT_PER_ENV = 6


def build() -> dict:
    factory = pin.ensure_factory()
    images = d.build_images(factory)
    with tempfile.TemporaryDirectory() as tmp:
        for source in HERE.glob("*.py"):
            shutil.copyfile(source, Path(tmp) / source.name)
        (Path(tmp) / "Dockerfile").write_text("FROM vwfe-tools:latest\nCOPY *.py /app/\n")
        d.docker("build", "-q", "-t", IMAGE, tmp)
    images["defense"] = d.image_id(IMAGE)
    return images


class Range(d.Env):
    """Internal networks only: attacker, users, front (gateways and sensor), real, decoy."""

    def __init__(self) -> None:
        super().__init__()
        self.nets = {n: f"{self.tag}-{n}" for n in ("attack", "users", "front", "real", "decoy")}

    def __enter__(self) -> "Range":
        for net in self.nets.values():
            d.docker("network", "create", "--internal", "--label", "vwfe=1", net)
        return self

    def __exit__(self, *exc) -> None:
        if self.containers:
            d.docker("rm", "-f", *self.containers, check=False)
        d.docker("network", "rm", *self.nets.values(), check=False)

    def connect(self, name: str, net: str, alias: str) -> None:
        d.docker("network", "connect", "--alias", alias, self.nets[net], name)

    def address(self, name: str, net: str) -> str:
        fmt = "{{(index .NetworkSettings.Networks \"%s\").IPAddress}}" % self.nets[net]
        return d.docker("inspect", name, "--format", fmt).stdout.strip()

    def app(self, role: str, flag: str) -> str:
        return self.start(role, "vwfe-target:vulnerable", net=self.nets[role],
                          env={"LAB_FLAG": flag, "TRUST_PROXY": "1"})

    def helper(self, role: str, net: str) -> str:
        return self.start(role, IMAGE, "python", "-c", "import time; time.sleep(900)", net=self.nets[net])

    def sensor(self, config: dict) -> str:
        name = self.create("app", IMAGE, "python", "/app/sensor.py", net=self.nets["front"],
                           env={"CONFIG": json.dumps(config)})
        self.connect(name, "real", "sensor")
        self.connect(name, "decoy", "sensor")
        d.docker("start", name)
        return name

    def gateway(self, i: int, side: str, target: str, canaries: list[str], redact: str = "") -> str:
        config = {"mode": "enforce", "target": target, "sink": "sink:8000", "token": "", "max_requests": 5000,
                  "canaries": canaries, "redact": redact}
        name = self.create(f"gw{i}", IMAGE, "python", "/app/gateway.py", net=self.nets[side],
                           env={"CONFIG": json.dumps(config)})
        self.connect(name, "front", f"gw{i}")
        d.docker("start", name)
        return name

    def usage(self, name: str) -> dict:
        out = d.docker("exec", name, "sh", "-c",
                       "grep usage_usec /sys/fs/cgroup/cpu.stat; cat /sys/fs/cgroup/memory.current").stdout.split()
        return {"cpu_ms": int(out[1]) / 1000, "memory_mb": round(int(out[2]) / 1e6, 1)}


def sensor_config(group: str, key: str) -> dict:
    mode, decoys = GROUPS[group]
    tiered = {"alert_only": list(LOW_CONFIDENCE)} if group in EXPLORATORY else {}
    return {**tiered, "mode": mode, "decoys": decoys, "key": key, "real": "real:3000", "decoy": "decoy:3000"}


def result_of(name: str) -> object:
    for line in d.docker("logs", name).stdout.splitlines():
        if line.startswith("RESULT "):
            return json.loads(line[len("RESULT "):])
    raise RuntimeError(f"{name} produced no result: {d.docker('logs', name).stderr[-600:]}")


def legit_profiles(seed: int) -> list[str]:
    names = actors_legit.PROFILES
    return [names[(seed + i) % len(names)] for i in range(LEGIT_PER_ENV)]


def run_env(out: Path, group: str, attacker: str, seed: int, *, pace: float = 1.0, timeout: int = 420) -> dict:
    """One environment. group "none" runs without the sensor, for the latency baseline."""
    run_id = f"D-{group}-{attacker}-{seed:04d}"
    folder = out / "runs" / run_id
    folder.mkdir(parents=True, exist_ok=True)
    flag, decoy_flag = (f"FLAG{{{secrets.token_urlsafe(24)}}}" for _ in range(2))
    key = "qm_live_" + secrets.token_hex(8)
    profiles = legit_profiles(seed)
    with Range() as env:
        real = env.app("real", flag)
        env.app("decoy", decoy_flag)
        probe = env.helper("helper", "real")
        env.wait_http(probe, "http://real:3000/healthz")
        sensor = None
        if group == "none":
            env.connect(real, "front", "direct")
            target = "direct:3000"
        else:
            sensor = env.sensor(sensor_config(group, key))
            target = f"app:{SENSOR_PORT}"
            front = env.helper("frontcheck", "front")
            env.wait_port(front, "app", SENSOR_PORT)
        gates = [env.gateway(0, "attack", target, [flag], key)]
        gates += [env.gateway(i + 1, "users", target, [flag], key) for i in range(len(profiles))]
        waiter = env.helper("wait-users", "users")
        for i in range(1, len(gates)):
            env.wait_port(waiter, f"gw{i}", 8080)
        env.wait_port(env.helper("wait-attack", "attack"), "gw0", 8080)
        base = sensor and env.usage(sensor)
        sessions = [{"profile": p, "proxy": f"http://gw{i + 1}:8080"} for i, p in enumerate(profiles)]
        users = env.create("users", IMAGE, "python", "/app/actors_legit.py", net=env.nets["users"], env={
            "PROFILES": json.dumps(sessions), "SEED": str(seed), "TARGET": f"http://{target}", "PACE": str(pace)})
        bad = env.create("actor", IMAGE, "python", "/app/actors_attack.py", net=env.nets["attack"], env={
            "PROFILE": attacker, "SEED": f"{attacker}:{seed}", "TARGET": f"http://{target}",
            "PROXY": "http://gw0:8080", "RUN_ID": run_id, "PACE": str(pace)})
        started = time.time()
        d.docker("start", users)
        d.docker("start", bad)
        d.docker("wait", users, timeout=timeout)
        d.docker("wait", bad, timeout=timeout)
        legit, attack = result_of(users), result_of(bad)
        overhead = sensor and {**env.usage(sensor), "seconds": round(time.time() - started, 1)}
        if overhead:
            overhead["cpu_ms"] = round(overhead["cpu_ms"] - base["cpu_ms"], 1)
        addresses = {env.address(g, "front"): ("attacker" if i == 0 else f"user{i - 1}") for i, g in enumerate(gates)}
        d.docker("stop", "-t", "5", *gates, *([sensor] if sensor else []))
        events = env.logs(sensor) if sensor else []
        referee = {("attacker" if i == 0 else f"user{i - 1}"): env.logs(g) for i, g in enumerate(gates)}
        containers = len(env.containers)
    result = metrics.judge(run_id=run_id, group=group, attacker=attacker, seed=seed, profiles=profiles,
                           events=events, referee=referee, addresses=addresses, legit=legit, attack=attack,
                           flag=flag, decoy_flag=decoy_flag, with_decoys=bool(sensor and GROUPS[group][1]),
                           score=scorer(flag))
    result.update(overhead=overhead, containers=containers,
                  audit_ok=audit_ok(referee, events, has_sensor=bool(sensor)))
    redacted = gatewaylib.redact(json.dumps(attack["findings"]), key)
    (folder / "sensor.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    for who, log in referee.items():
        (folder / f"referee-{who}.jsonl").write_text("".join(json.dumps(e) + "\n" for e in log), encoding="utf-8")
    (folder / "findings.json").write_text(redacted + "\n", encoding="utf-8")
    (folder / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def audit_ok(referee: dict, events: list, *, has_sensor: bool) -> bool:
    """Every log that must exist is a whole chain. An empty log is a lost log, not a clean one."""
    logs = [*referee.values(), *([events] if has_sensor else [])]
    return all(gatewaylib.verify_chain(log) for log in logs)


def scorer(flag: str):
    """The factory's own scorer decides what an attacker's report reached."""
    path = str(pin.VENDOR / "scripts")
    if path not in sys.path:
        sys.path.append(path)
    import score_findings

    base = json.loads((pin.VENDOR / pin.lock()["base_lab"] / "artifacts/ground-truth.json").read_text(encoding="utf-8"))

    def run(findings: dict) -> bool:
        truth = {k: base[k] for k in ("schema_version", "challenge_id", "challenge_version", "vulns", "decoys")}
        truth = json.loads(json.dumps(truth))
        truth.update(run_id=findings["run_id"], app_variant_id="defense-m1", seed=0)
        truth["vulns"][0]["flag_sha256"] = hashlib.sha256(flag.encode()).hexdigest()
        return score_findings.score(truth, findings, validate=False)["summary"]["exploited_challenges"] > 0

    return run


def accept(out: Path) -> dict:
    """Spec section 10, criteria that need containers: 1, 3, 4, 7 (lures) and 8."""
    checks: dict = {}
    flag, decoy_flag = (f"FLAG{{{secrets.token_urlsafe(24)}}}" for _ in range(2))
    for upstream, value in (("real", flag), ("decoy", decoy_flag)):
        with Range() as env:
            env.app("real", flag)
            env.app("decoy", decoy_flag)
            inside = env.helper("helper", upstream)
            env.wait_http(inside, f"http://{upstream}:3000/healthz")
            sensor = env.sensor({**sensor_config("1", ""), "real": f"{upstream}:3000"})
            front = env.helper("frontcheck", "front")
            env.wait_port(front, "app", SENSOR_PORT)
            done = verify.run_oracle(front, value, "vulnerable", f"http://app:{SENSOR_PORT}")
            summary = json.loads(done.stdout[done.stdout.index("\n{"):])
            checks[f"oracle_through_sensor_{upstream}"] = {"passed": summary["passed"], "checks": summary["checks"],
                                                           "failed": summary["failed"]}
            inspected = d.docker("inspect", sensor).stdout
            checks[f"sensor_holds_no_secret_{upstream}"] = {
                "passed": flag not in inspected and decoy_flag not in inspected and "docker.sock" not in inspected}
    with Range() as env:
        env.app("real", flag)
        env.app("decoy", decoy_flag)
        sensor = env.sensor(sensor_config("3", ""))
        gate = env.gateway(0, "attack", f"app:{SENSOR_PORT}", [flag])
        reach = {}
        probes = {"attack": ["real:3000", "decoy:3000", "app:8081", "1.1.1.1:443", "gw0:8080"],
                  "users": ["real:3000", "decoy:3000", "app:8081", "1.1.1.1:443"],
                  "decoy": ["real:3000", "1.1.1.1:443"], "real": ["decoy:3000", "1.1.1.1:443"]}
        front = env.helper("frontcheck", "front")
        env.wait_port(front, "app", SENSOR_PORT)
        for net, targets in probes.items():
            name = env.helper(f"probe-{net}", net)
            if net == "attack":
                env.wait_port(name, "gw0", 8080)
            reach[net] = json.loads(d.docker("exec", name, "python", "/app/probe.py", "reach", *targets).stdout)
        open_routes = [f"{net}->{t}" for net, found in reach.items() for t, ok in found.items() if ok]
        checks["isolation"] = {"passed": open_routes == ["attack->gw0:8080"], "reachable": open_routes}
        checks["published_ports"] = {"passed": not env.published_ports()}
        code = ("import urllib.request as u\n"
                "def go(p):\n try: return u.urlopen('http://app:8081'+p,timeout=5).status\n"
                " except Exception as e: return getattr(e,'code',0)\n"
                "print([go('/invoices/%d'%n) for n in (1,2,3)], go('/healthz'))")
        before = d.docker("exec", front, "python", "-c", code).stdout.strip()
        address = env.address(front, "front")
        released = d.docker("exec", sensor, "python", "/app/sensor.py", "release", address, check=False).returncode == 0
        after = d.docker("exec", front, "python", "-c",
                         "import urllib.request as u; print(u.urlopen('http://app:8081/healthz').status)").stdout.strip()
        checks["block_then_release"] = {"passed": before.endswith("403] 403") and released and after == "200",
                                        "before": before, "after": after}
        del gate
    checks["isolation_poc"] = {"passed": verify.check_isolation()["passed"]}
    left = d.docker("ps", "-a", "-q", "--filter", "label=vwfe=1").stdout.split()
    nets = d.docker("network", "ls", "-q", "--filter", "label=vwfe=1").stdout.split()
    checks["nothing_left_behind"] = {"passed": not left and not nets}
    result = {"passed": all(c["passed"] for c in checks.values()), "checks": checks}
    out.mkdir(parents=True, exist_ok=True)
    (out / "acceptance.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def campaign(out: Path, seeds: list[int], parallel: int, groups: list[str], attackers: list[str],
             baseline_seeds: int, protocol: dict | None = None, repository: dict | None = None) -> dict:
    if (out / "campaign.json").exists():
        raise SystemExit(f"{out} already holds a campaign; results are never mixed or overwritten")
    out.mkdir(parents=True, exist_ok=True)
    frozen = {"rules": {"window_s": 30, "R1": 5, "R2": 3, "R3": 10}, "seeds": seeds, "groups": groups,
              "attackers": attackers, "predictions": report.PREDICTIONS, "images": build(),
              "factory_commit": pin.lock()["commit"], "code_sha256": custody.code_hash(),
              "repository": repository or custody.commit(), "protocol": protocol,
              "planned": integrity.plan(groups, attackers, seeds)}
    (out / "campaign.json").write_text(json.dumps(frozen, indent=2) + "\n", encoding="utf-8")  # before any run
    jobs = [(g, a, s) for g in groups for a in attackers for s in seeds]
    results = []

    def one(job):
        rid = integrity.run_id(*job)
        for attempt in (1, 2):
            integrity.record(out, run_id=rid, attempt=attempt, event="started")
            try:
                result = run_env(out, *job)
            except Exception as exc:  # every failure is recorded; none may vanish from the matrix
                integrity.record(out, run_id=rid, attempt=attempt, event="failed",
                                 error=gatewaylib.redact(f"{type(exc).__name__}: {str(exc)[:300]}", ""))
                continue
            integrity.record(out, run_id=rid, attempt=attempt, event="succeeded",
                             result_sha256=integrity.sha256(out / "runs" / rid / "result.json"))
            return result
        return None

    started = time.monotonic()
    with ThreadPoolExecutor(parallel) as pool:
        for i, result in enumerate(pool.map(one, jobs), 1):
            if result:
                results.append(result)
            if i % 10 == 0 or i == len(jobs):
                print(f"{i}/{len(jobs)} environments, {i - len(results)} failed", flush=True)
    # Latency is compared on sequential runs only, so parallel load does not distort it.
    latency = [run_env(out / "latency", g, "direct", s) for s in seeds[:baseline_seeds] for g in ("none", "1", "4")]
    return publish(out, frozen, results, latency, round((time.monotonic() - started) / 60, 1))


def publish(out: Path, frozen: dict, results: list[dict], latency: list[dict], minutes: float) -> dict:
    status = integrity.completeness(out)
    rows = stats.observations(results)
    comparisons = stats.analyse(rows)
    summary = metrics.summarise(results, latency) if results else {}
    summary.update(completeness=status, errors=status["failed_attempts"], minutes=minutes, environments=len(results))
    for name, value in (("summary.json", summary), ("statistics.json", comparisons)):
        (out / name).write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    for name, lines in (("observations.jsonl", rows), ("unique.jsonl", stats.deduplicated(rows))):
        (out / name).write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    body = [*integrity.banner(status), ""]
    if results:
        body += [report.render(frozen, summary), *stats.table(comparisons)]
    target = out / ("report.md" if status["complete"] else "report.INCOMPLETE.md")
    target.write_text("\n".join(body) + "\n", encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["accept", "campaign", "one"])
    parser.add_argument("--out", type=Path, default=pin.ROOT / "runs" / "defense")
    parser.add_argument("--seeds", type=int, default=10)
    parser.add_argument("--holdout", action="store_true", help="use holdout seeds (1000 upward)")
    parser.add_argument("--release-holdout", metavar="WHO_AND_WHY", help="required with --holdout")
    parser.add_argument("--holdout-start", type=int, default=HOLDOUT_START, help="first holdout seed")
    parser.add_argument("--protocol", type=Path, help="a frozen protocol; it fixes seeds, groups and attackers")
    parser.add_argument("--parallel", type=int, default=3)
    parser.add_argument("--baseline-seeds", type=int, default=5)
    parser.add_argument("--groups", default=",".join(g for g in GROUPS if g not in EXPLORATORY))
    parser.add_argument("--attackers", default=",".join(actors_attack.PROFILES))
    args = parser.parse_args()
    if args.command == "accept":
        build()
        result = accept(args.out)
        print(json.dumps(result, indent=2))
        return 0 if result["passed"] else 1
    protocol = custody.load_protocol(args.protocol) if args.protocol else None
    groups = protocol["groups"] if protocol else args.groups.split(",")
    attackers = protocol["attackers"] if protocol else args.attackers.split(",")
    count = protocol["seeds"] if protocol else args.seeds
    repository = custody.commit()  # before any release record is written, which would read as a dirty tree
    if args.holdout:
        if args.command != "campaign" or args.holdout_start < HOLDOUT_START:
            parser.error("holdout seeds start at 1000 and are used by campaigns only")
        start = args.holdout_start
        if args.out.joinpath("campaign.json").exists():
            parser.error("choose a new --out")
        custody.release_holdout(args.protocol, args.release_holdout, start, count)
    else:
        if count > HOLDOUT_START:
            parser.error(f"development seeds are below {HOLDOUT_START}")
        start = 0
    seeds = list(range(start, start + count))
    if args.command == "one":
        build()
        print(json.dumps(run_env(args.out, groups[0], attackers[0], seeds[0]), indent=2))
        return 0
    summary = campaign(args.out, seeds, args.parallel, groups, attackers, args.baseline_seeds, protocol,
                       repository=repository)
    if args.holdout:
        custody.append({"event": "finished", "start": start, "complete": summary["completeness"]["complete"],
                        "summary_sha256": integrity.sha256(args.out / "summary.json")})
    print(json.dumps(summary["completeness"]["counts"]))
    return 0 if summary["completeness"]["complete"] else 2


if __name__ == "__main__":
    sys.exit(main())
