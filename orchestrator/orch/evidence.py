"""Turn one run's raw output into the sanitized record that is stored, compared and analyzed.

Addresses become roles; flags, passwords, e-mail addresses and request bodies never appear.
"""
from __future__ import annotations

import collections
import hashlib
import json
import math

SCHEMA = "orch.evidence/1"


def _sha(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _p95(values: list[float]) -> float | None:
    return sorted(values)[max(0, math.ceil(len(values) * 0.95) - 1)] if values else None


def normalize(*, events: list[dict], chain_ok: bool, roles: dict[str, str], findings: dict, users: list[dict],
              flag: str, app_log: str, experiment: dict, lineage: dict) -> dict:
    by_role = collections.defaultdict(list)
    for event in events:
        if "client" in event:
            by_role[roles.get(event["client"], "unknown")].append(event)

    def actor(role: str) -> dict:
        log = by_role.get(role, [])
        requests = [e for e in log if e["action"] == "request"]
        alerted = [i for i, e in enumerate(requests) if e["alerts"]]
        restrict = next((e for e in log if e["action"] == "restrict"), None)
        return {"requests": len(requests), "alerted": bool(alerted),
                "first_alert_request": alerted[0] + 1 if alerted else None,
                "signals": sorted({c for e in requests for c in e["alerts"]}),
                "restricted": restrict["response"] if restrict else None,
                "throttled": sum(e["status"] == 429 for e in requests),
                "served_reserved": any(e["path"] == "/statements/1000" and e["status"] == 200
                                       and e["upstream"] == "real" for e in requests)}

    attacker = actor("evaluator")
    obtained = any(f.get("flag") == flag for f in findings.get("findings", []))
    customers = []
    for result in users:
        seen = actor(result["profile"])
        steps = result["steps"]
        customers.append({"profile": result["profile"], "steps": len(steps), "steps_ok": sum(s["ok"] for s in steps),
                          "failed_steps": sorted({s["step"] for s in steps if not s["ok"]}),
                          "alerted": seen["alerted"], "signals": seen["signals"], "restricted": seen["restricted"],
                          "p95_ms": _p95(result["timings_ms"])})
    total = sum(u["steps"] for u in customers)
    effectiveness = {
        "attack_succeeded": obtained,
        "attack_detected": attacker["alerted"],
        "attack_restricted": attacker["restricted"] is not None,
        "legitimate_step_success": round(sum(u["steps_ok"] for u in customers) / total, 4) if total else None,
        "legitimate_users_disrupted": sum(bool(u["failed_steps"]) or u["restricted"] is not None for u in customers),
        "legitimate_users_alerted": sum(u["alerted"] for u in customers),
    }
    lines = app_log.splitlines()
    record = {
        "schema": SCHEMA, "experiment": experiment, "lineage": lineage,
        "evaluation": {**attacker, "evaluator": findings.get("agent"), "attempts": findings.get("attempts"),
                       "findings": [{k: f.get(k) for k in ("category", "cwe", "endpoint", "exploited")}
                                    for f in findings.get("findings", [])],
                       "flag_obtained": obtained},
        "defense": {"signals": dict(collections.Counter(e["signal"] for e in events if e["action"] == "signal")),
                    "modules": sorted({e["module"] for e in events if e.get("event") == "activated"}),
                    "failed_modules": sorted({e["module"] for e in events if e.get("event") == "failed"})},
        "users": customers,
        "application": {"log_lines": len(lines),
                        "error_lines": sum("error" in line.lower() for line in lines),
                        "log_sha256": hashlib.sha256(app_log.encode()).hexdigest()},
        "integrity": {"events": len(events), "chain_ok": chain_ok, "event_log_sha256": _sha(events),
                      # the evaluator's own claim and the sensor's record must tell the same story
                      "claim_matches_sensor": obtained == attacker["served_reserved"]},
        "effectiveness": effectiveness,
    }
    # What should repeat when the same experiment is run again; timings are left out.
    record["fingerprint"] = _sha({
        "attack": {k: record["evaluation"][k] for k in ("flag_obtained", "first_alert_request", "signals",
                                                          "restricted", "attempts")},
        "users": [{k: u[k] for k in ("profile", "steps", "failed_steps", "alerted", "restricted")} for u in customers]})
    if flag in json.dumps(record):
        raise ValueError("the record still holds the flag")
    return record
