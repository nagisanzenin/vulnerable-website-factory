"""The research report for one application: everything the control plane holds about it, as Markdown."""
from __future__ import annotations

import json
import time

from . import research, registry, testlog

LIMITS = """## What is simulated
- The evaluator is a scripted mock and the legitimate users are four scripts. No real agent was connected.
- Weaknesses come from a reviewed catalogue; no model generates application code.
- `planner` recommendations are fixed rules. `model` recommendations were imported by hand.
- This is a research prototype and is not production-ready.
"""


def _table(rows: list[dict], columns: list[str]) -> str:
    cell = lambda v: str("" if v is None else v).replace("|", "\\|").replace("\n", " ")
    head = "| " + " | ".join(columns) + " |\n|" + "---|" * len(columns) + "\n"
    return head + "".join("| " + " | ".join(cell(r.get(c)) for c in columns) + " |\n" for r in rows) if rows \
        else "none\n"


def facts(store, row: dict, found: dict) -> dict:
    """One finished experiment as flat columns, shared with the dashboard."""
    got, seen, used = found["effectiveness"], found["evaluation"], found.get("resources") or {}
    side = lambda name, key: (used.get(name) or {}).get(key)
    return {**json.loads(row["spec"]), "id": row["id"], "app_id": row["app_id"],
            "attack": "succeeded" if got["attack_succeeded"] else "stopped",
            "detected": "yes" if got["attack_detected"] else "no",
            "users_disrupted": got["legitimate_users_disrupted"], "step_success": got["legitimate_step_success"],
            "requests": seen.get("requests"), "throttled": seen.get("throttled"), "restricted": seen.get("restricted"),
            "signals": " ".join(f"{k}x{v}" for k, v in found["defense"]["signals"].items()),
            "app_log_lines": found["application"]["log_lines"], "app_errors": found["application"]["error_lines"],
            "wall_s": used.get("wall_seconds"), "app_peak_mb": side("app", "memory_peak_mb"),
            "app_cpu_ms": side("app", "cpu_ms"), "sensor_peak_mb": side("sensor", "memory_peak_mb"),
            "sensor_cpu_ms": side("sensor", "cpu_ms"), "evidence": row["evidence_sha256"][:12]}


def verifications(store, app_id: str | None = None) -> list[dict]:
    out = []
    for row in store.all("SELECT * FROM verifications ORDER BY at"):
        if app_id and row["app_id"] != app_id:
            continue
        detail = json.loads(row["detail"])
        oracle = " ".join(f"{r.get('expect')}:exit {r.get('exit')}" for r in detail.get("oracle", []))
        out.append({"app_id": row["app_id"], "result": "passed" if row["passed"] else "failed",
                    "oracle_runs": oracle, "seconds": detail.get("total_seconds"),
                    "artifact": row["artifact_sha256"][:12]})
    return out


def quality_checks(store, app_id: str) -> list[dict]:
    out = []
    for row in store.all("SELECT * FROM quality_checks WHERE app_id=? ORDER BY rowid", app_id):
        quality = json.loads(row["detail"]).get("quality") or {}
        counts = {g: f"{v.get('checks')} run, {len(v.get('failed', []))} failed"
                  for g, v in quality.get("gates", {}).items() if "checks" in v}
        out.append({"result": "passed" if row["passed"] else "failed", "artifact": row["artifact_sha256"][:12],
                    "tester_image": quality.get("tester_image"), **counts,
                    "invalidated": "yes" if row["invalidated"] else ""})
    return out


def render(store, app_id: str) -> str:
    app = store.one("SELECT * FROM apps WHERE app_id=?", app_id)
    if not app:
        raise research.Refused(f"no application {app_id}")
    lineage = json.loads(app["provenance"]).get("lineage", {})
    rows = research.listing(store, app_id)
    done = [r for r in rows if r["state"] == "done"]
    verdicts = research.reproductions(store, app_id)
    found = [{**facts(store, r, research.evidence_of(store, r)), "reproduced": verdicts[r["id"]]} for r in done]
    waiting = [{**json.loads(r["spec"]), "id": r["id"], "source": r["source"], "from": r["parent"],
                "hypothesis": r["hypothesis"]} for r in rows if r["state"] == "proposed"]
    history = [{**json.loads(r["spec"]), "id": r["id"], "from": r["parent"], "source": r["source"],
                "state": r["state"], "approved_by": r["approved_by"], "hypothesis": r["hypothesis"]} for r in rows]
    parts = [
        f"# Research report: {app_id}\nGenerated {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}. "
        "Synthetic application in an isolated range.\n",
        "## Application\n" + _table([{"item": k, "value": v} for k, v in [
            *[(n, f(store, app)) for n, f in (("quality", registry.quality), ("vulnerability", registry.vulnerability),
                                              ("research", registry.eligibility))], ("runner", app["location"]), ("artifact sha256", app["artifact_sha256"]),
            *sorted(lineage.items())]], ["item", "value"]),
        "## Verification\n" + _table(verifications(store, app_id), ["result", "oracle_runs", "seconds", "artifact"]),
        "## Quality checks\n" + _table(quality_checks(store, app_id), ["result", "artifact", "tester_image",
                                        "functional", "accessibility", "visual", "invalidated"]),
        "## Results\n" + _table(found, ["id", "profile", "behaviour", "seed", "attack", "detected", "users_disrupted",
                                        "step_success", "signals", "reproduced", "evidence"]),
        "## Telemetry and resources\n" + _table(found, ["id", "requests", "throttled", "restricted", "app_log_lines",
                                                        "app_errors", "wall_s", "app_peak_mb", "app_cpu_ms",
                                                        "sensor_peak_mb", "sensor_cpu_ms"]),
        "## History\n" + _table(history, ["id", "from", "source", "profile", "behaviour", "seed", "state",
                                          "approved_by", "hypothesis"]),
        "## Against the baseline\n" + _table(research.against_baseline(store, app_id),
                                             ["id", "baseline", "changed", "outcome", "verdict", "same_artifact"]),
        "## Test history\nEvery attempt, including skipped and aborted. Evaluator: scripted mock, not an AI agent.\n\n"
        + _table(testlog.shown(testlog.listing(store, app_id)), testlog.SHOWN),
        "## Awaiting approval\n" + _table(waiting, ["id", "source", "from", "profile", "behaviour", "seed",
                                                    "hypothesis"]),
        LIMITS,
    ]
    return "\n".join(parts)
