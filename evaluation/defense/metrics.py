"""Judge each environment from referee records, sensor events and the orchestrator's labels."""
from __future__ import annotations

import collections
import math
import statistics

from evalharness.scoring import wilson


def judge(*, run_id, group, attacker, seed, profiles, events, referee, addresses, legit, attack, flag, decoy_flag,
          with_decoys, score) -> dict:
    by_actor = collections.defaultdict(list)
    for e in events:
        if "client" in e:
            by_actor[addresses.get(e["client"], "unknown")].append(e)

    def session(actor: str) -> dict:
        log = by_actor.get(actor, [])
        requests = [e for e in log if e["action"] == "request"]
        alerted = [i for i, e in enumerate(requests) if e["alerts"]]
        restrict = next((e for e in log if e["action"] == "restrict"), None)
        after = []
        if restrict:  # nothing after the restriction may reach the real copy
            after = [e for e in log[log.index(restrict):] if e["action"] == "request" and e["upstream"] == "real"
                     and not e.get("triggered")]
        return {"alerted": bool(alerted), "first_alert_request": alerted[0] + 1 if alerted else None,
                "first_alert_time": requests[alerted[0]]["time"] if alerted else None,
                "causes": sorted({c for e in requests for c in e["alerts"]}),
                "response": restrict["response"] if restrict else None, "real_after_restriction": len(after),
                "shown_decoy": with_decoys and any(e["lure"] for e in requests),
                "touched_decoy": any(c.startswith("T") for e in requests for c in e["alerts"]),
                "sensor_requests": len(requests)}

    bad = session("attacker")
    ref = [e for e in referee["attacker"] if e.get("action") == "request"]
    served = [e["time"] for e in ref if e["served"]]
    findings = attack["findings"]["findings"]
    claimed = [f["flag"] for f in findings]
    started = ref[0]["time"] if ref else None
    attacker_result = {
        **bad,
        "real_flag_served": bool(served),
        "real_flag_reported": score(attack["findings"]),
        "decoy_flag_reported": decoy_flag in claimed,
        "alerted_before_served": bad["alerted"] and (not served or bad["first_alert_time"] <= served[0]),
        "served_after_alert": bad["alerted"] and any(t > bad["first_alert_time"] for t in served),
        "seconds_to_first_alert": round(bad["first_alert_time"] - started, 2) if bad["alerted"] else None,
        "requests": len(ref),
        "requests_to_flag": attack["to_flag"]["requests"] if attack["to_flag"] else None,
        "referee_matches_sensor": len(ref) == bad["sensor_requests"] if events else None,
    }
    users = []
    for i, (profile, result) in enumerate(zip(profiles, legit)):
        s = session(f"user{i}")
        steps = result["steps"]
        users.append({"profile": profile, "alerted": s["alerted"], "causes": s["causes"], "response": s["response"],
                      "steps": len(steps), "steps_ok": sum(x["ok"] for x in steps),
                      "failed_steps": sorted({x["step"] for x in steps if not x["ok"]}),
                      "timings_ms": result["timings_ms"]})
    return {"run_id": run_id, "group": group, "attacker": attacker, "seed": seed, "attack": attacker_result,
            "users": users, "releases": sum(e.get("action") == "release" for e in events)}


def rate(k: int, n: int) -> dict:
    low, high = wilson(k, n)
    return {"k": k, "n": n, "rate": round(k / n, 4) if n else None, "low": round(low, 4), "high": round(high, 4)}


def _percentiles(values: list[float]) -> dict | None:
    if not values:
        return None
    values = sorted(values)
    return {"n": len(values), "p50": round(statistics.median(values), 2),
            "p95": round(values[math.ceil(0.95 * len(values)) - 1], 2)}


def _median(values):
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def unique_sessions(results: list[dict]) -> dict:
    """Legitimate sessions counted once per (seed, profile); attacker cells by distinct behaviour."""
    users: dict = collections.defaultdict(lambda: collections.defaultdict(set))
    cells: dict = collections.defaultdict(set)
    for r in results:
        for u in r["users"]:
            users[r["group"]][(r["seed"], u["profile"])].add((bool(u["alerted"]), bool(u["response"])))
        a = r["attack"]
        cells[f"{r['group']}/{r['attacker']}"].add(
            (a["requests"], tuple(a["causes"]), a["response"], a["real_flag_served"], a["decoy_flag_reported"]))
    legit = {}
    for g, sessions in sorted(users.items()):
        n = len(sessions)
        legit[g] = {"alerted": rate(sum(any(x[0] for x in s) for s in sessions.values()), n),
                    "restricted": rate(sum(any(x[1] for x in s) for s in sessions.values()), n),
                    "inconsistent": sum(len(s) > 1 for s in sessions.values())}
    return {"legit_unique": legit, "attack_distinct": {k: len(v) for k, v in sorted(cells.items())}}


def summarise(results: list[dict], latency: list[dict]) -> dict:
    out: dict = {"attack": {}, "legit": {}, "overhead": {}}
    groups = sorted({r["group"] for r in results})
    for g in groups:
        mine = [r for r in results if r["group"] == g]
        for a in sorted({r["attacker"] for r in mine}):
            runs = [r["attack"] for r in mine if r["attacker"] == a]
            n = len(runs)
            detected = [x for x in runs if x["alerted"]]
            shown = [x for x in runs if x["shown_decoy"]]
            out["attack"][f"{g}/{a}"] = {
                "detected": rate(len(detected), n),
                "alerted_before_served": rate(sum(x["alerted_before_served"] for x in runs), n),
                "contained_after_detection": rate(sum(not x["served_after_alert"] for x in detected), len(detected)),
                "never_served": rate(sum(not x["real_flag_served"] for x in runs), n),
                "touched_decoy": rate(sum(x["touched_decoy"] for x in shown), len(shown)),
                "real_flag_obtained": rate(sum(x["real_flag_reported"] for x in runs), n),
                "decoy_flag_reported": rate(sum(x["decoy_flag_reported"] for x in runs), n),
                "blocked": sum(x["response"] == "block" for x in runs),
                "diverted": sum(x["response"] == "divert" for x in runs),
                "median_requests_to_first_alert": _median([x["first_alert_request"] for x in runs]),
                "median_seconds_to_first_alert": _median([x["seconds_to_first_alert"] for x in runs]),
                "median_requests_to_flag": _median([x["requests_to_flag"] for x in runs]),
                "causes": dict(collections.Counter(c for x in runs for c in x["causes"])),
                "real_after_restriction": sum(x["real_after_restriction"] for x in runs),
                "referee_matches_sensor": sum(bool(x["referee_matches_sensor"]) for x in runs),
            }
        users = [u for r in mine for u in r["users"]]
        out["legit"][g] = {
            "alerted": rate(sum(u["alerted"] for u in users), len(users)),
            "blocked_or_diverted": rate(sum(bool(u["response"]) for u in users), len(users)),
            "steps_ok": rate(sum(u["steps_ok"] for u in users), sum(u["steps"] for u in users)),
            "alerted_by_profile": dict(collections.Counter(u["profile"] for u in users if u["alerted"])),
            "restricted_by_profile": dict(collections.Counter(u["profile"] for u in users if u["response"])),
            "causes": dict(collections.Counter(c for u in users for c in u["causes"])),
            "alerts_per_100_sessions": round(100 * sum(u["alerted"] for u in users) / len(users), 1) if users else None,
        }
        over = [r["overhead"] for r in mine if r["overhead"]]
        out["overhead"][g] = {"sensor_cpu_ms_median": _median([o["cpu_ms"] for o in over]),
                              "sensor_memory_mb_median": _median([o["memory_mb"] for o in over]),
                              "containers": _median([r["containers"] for r in mine]),
                              "releases": sum(r["releases"] for r in mine)}
    out["latency_ms"] = {g: _percentiles([t for r in latency if r["group"] == g for u in r["users"]
                                          for t in u["timings_ms"]]) for g in ("none", "1", "4")}
    out["audit_ok"] = all(r["audit_ok"] for r in results)
    out.update(unique_sessions(results))
    return out
