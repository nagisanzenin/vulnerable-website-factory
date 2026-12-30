"""Campaign completeness: what was planned, what was attempted, and whether the result may be used.

Every planned (group, attacker, seed) combination ends in exactly one state:
  succeeded   one attempt, result on disk and unchanged
  retried     succeeded after at least one failed attempt
  failed      every attempt raised
  incomplete  never attempted, started without an outcome, or its result is missing or altered
A campaign is complete only if every combination succeeded or was retried and nothing else is present.
"""
from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path

LOCK = threading.Lock()
USABLE = ("succeeded", "retried")


def run_id(group: str, attacker: str, seed: int) -> str:
    return f"D-{group}-{attacker}-{seed:04d}"


def plan(groups: list[str], attackers: list[str], seeds: list[int]) -> list[str]:
    return [run_id(g, a, s) for g in groups for a in attackers for s in seeds]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def record(out: Path, **entry) -> None:
    """Append to the attempt log. Written before an attempt starts and again when it ends."""
    with LOCK, (out / "attempts.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps(entry) + "\n")


def completeness(out: Path) -> dict:
    planned = json.loads((out / "campaign.json").read_text(encoding="utf-8"))["planned"]
    log = out / "attempts.jsonl"
    entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.is_file() else []
    states, errors = {}, []
    for rid in planned:
        mine = [e for e in entries if e["run_id"] == rid]
        started = [e for e in mine if e["event"] == "started"]
        ended = [e for e in mine if e["event"] != "started"]
        errors += [{"run_id": rid, "attempt": e["attempt"], "error": e["error"]} for e in ended if e["event"] == "failed"]
        result = out / "runs" / rid / "result.json"
        if not started or len(ended) < len(started):
            states[rid] = "incomplete"
        elif ended[-1]["event"] == "failed":
            states[rid] = "failed"
        elif not result.is_file() or sha256(result) != ended[-1]["result_sha256"]:
            states[rid] = "incomplete"
        else:
            states[rid] = "succeeded" if len(started) == 1 else "retried"
    unplanned = sorted(p.parent.name for p in out.glob("runs/*/result.json") if p.parent.name not in states)
    counts = {k: sum(v == k for v in states.values()) for k in ("succeeded", "retried", "failed", "incomplete")}
    return {"complete": bool(planned) and not unplanned and all(v in USABLE for v in states.values()),
            "planned": len(planned), "counts": counts, "unplanned": unplanned, "failed_attempts": errors,
            "combinations": states}


def banner(status: dict) -> list[str]:
    c = status["counts"]
    line = (f"Planned {status['planned']}: {c['succeeded']} succeeded, {c['retried']} succeeded on retry, "
            f"{c['failed']} failed, {c['incomplete']} incomplete, {len(status['unplanned'])} unplanned.")
    if status["complete"]:
        return ["## Completeness", "", "Complete. " + line]
    bad = [f"- `{k}`: {v}" for k, v in status["combinations"].items() if v not in USABLE]
    return ["## INCOMPLETE CAMPAIGN: NOT A BENCHMARK RESULT", "",
            line + " Rates below cover only what ran and must not be quoted or compared.", "", *bad]
