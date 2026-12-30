"""Daily targets, windows, maintenance, pause and concurrency. Disabled until someone enables it."""
from __future__ import annotations

import datetime as dt
import itertools
import json
import re
import shutil

from . import blueprint, ops, workflow

DEFAULTS = {"enabled": False, "paused": False, "daily_target": 0, "window": ["00:00", "24:00"],
            "maintenance": [], "concurrency": 1, "daily_job_limit": 50, "max_attempts": 3,
            "min_free_disk_mb": 1024, "runner": "",
            "auto_propose": False}
CLOCK = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$|^24:00$")


def settings(store) -> dict:
    return {**DEFAULTS, **{r["name"]: json.loads(r["value"]) for r in store.all("SELECT * FROM settings")
                           if r["name"] in DEFAULTS}}


def _span(value) -> bool:
    return isinstance(value, list) and len(value) == 2 and all(isinstance(v, str) and CLOCK.match(v) for v in value)


def configure(store, **changes) -> None:
    checks = {"enabled": lambda v: isinstance(v, bool), "paused": lambda v: isinstance(v, bool),
              "daily_target": lambda v: type(v) is int and 0 <= v <= 500,
              "concurrency": lambda v: type(v) is int and 1 <= v <= 8, "window": _span,
              "daily_job_limit": lambda v: type(v) is int and 1 <= v <= 10000,
              "min_free_disk_mb": lambda v: type(v) is int and 1 <= v <= 100_000_000,
              "max_attempts": lambda v: type(v) is int and 1 <= v <= 5,
              "maintenance": lambda v: isinstance(v, list) and all(_span(x) for x in v),
              "runner": lambda v: isinstance(v, str) and len(v) <= 80,
              "auto_propose": lambda v: isinstance(v, bool)}
    for name, value in changes.items():
        if name not in checks or not checks[name](value):
            raise ValueError(f"bad setting {name}={value!r}")
    for name, value in changes.items():
        store.run("INSERT OR REPLACE INTO settings VALUES(?,?)", name, json.dumps(value))


def _inside(now: dt.datetime, span: list[str]) -> bool:
    clock, (start, end) = now.strftime("%H:%M"), span
    return start <= clock < end if start <= end else clock >= start or clock < end


def may_run(store, now: dt.datetime) -> bool:
    """Pause and maintenance stop new work of every kind; running jobs finish."""
    s = settings(store)
    return (not s["paused"] and not any(_inside(now, span) for span in s["maintenance"])
            and not low_disk(store, s))


def low_disk(store, s: dict) -> bool:
    """True below the threshold; one unacknowledged notice is raised while it lasts."""
    free = shutil.disk_usage(store.root).free // (1 << 20)
    if free >= s["min_free_disk_mb"]:
        return False
    if not store.one("SELECT 1 FROM notifications WHERE acknowledged=0 AND text LIKE 'free disk%'"):
        ops.notify(store, "error", f"free disk is {free} MB, below {s['min_free_disk_mb']} MB: no new work starts")
    return True


def may_claim(store, now: dt.datetime) -> bool:
    """May another attempt start? Counts today's attempts, retries included."""
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    used = store.one("SELECT COALESCE(SUM(attempts),0) AS n FROM jobs WHERE started>=?", midnight)["n"]
    return may_run(store, now) and used < settings(store)["daily_job_limit"]


def _once(store, text: str) -> None:
    if not store.one("SELECT 1 FROM notifications WHERE acknowledged=0 AND text=?", text):
        ops.notify(store, "error", text)


def tick(store, now: dt.datetime) -> list[str]:
    """Queue today's real applications, each with functionality no application has had before."""
    s = settings(store)
    if not s["enabled"] or not may_run(store, now) or not _inside(now, s["window"]):
        return []
    prefix = f"app-{now:%Y%m%d}-"
    done = store.one("SELECT COUNT(*) AS n FROM workflows WHERE app_id LIKE ?", prefix + "%")["n"]
    taken = {r["app_id"] for r in store.all("SELECT app_id FROM workflows UNION SELECT app_id FROM apps")}
    free = (f"{prefix}{n:03d}" for n in itertools.count(1) if f"{prefix}{n:03d}" not in taken)
    wanted = list(itertools.islice(free, max(0, s["daily_target"] - done)))  # someone may have used one of today's ids
    if wanted and not store.one("SELECT 1 FROM runners WHERE name=?", s["runner"]):
        _once(store, "nothing is generated: set the scheduler's runner to a registered runner")
        return []
    created = []
    for app_id in wanted:
        if not blueprint.next_unused(used(store)):
            _once(store, "nothing is generated: every supported application configuration has been used")
            break
        workflow.start(store, app_id, {"kind": "compose", "scheduled": True})
        created.append(app_id)
    return created


def used(store) -> set:
    """Fingerprints already taken, whatever became of the application."""
    return {p["fingerprint"] for p in (json.loads(a["provenance"]) for a in store.all("SELECT provenance FROM apps"))
            if "fingerprint" in p}


def production(store, now: dt.datetime) -> dict:
    """Today's scheduled applications and the totals of real generation."""
    s = settings(store)
    prefix = f"app-{now:%Y%m%d}-"
    apps = [a for a in store.all("SELECT app_id, state, provenance FROM apps")
            if json.loads(a["provenance"]).get("workflow") == "compose"]
    passed = {r["app_id"] for r in store.all("SELECT app_id FROM quality_checks WHERE passed=1 AND invalidated IS NULL")}
    today = [a for a in apps if a["app_id"].startswith(prefix)]
    return {"date": f"{now:%Y-%m-%d}", "enabled": s["enabled"], "daily_target": s["daily_target"],
            "created": len(today), "passed": sum(a["app_id"] in passed for a in today),
            "quarantined": sum(a["state"] == "quarantined" for a in today),
            "in_progress": sum(a["state"] == "generating" for a in today),
            "total_passed": sum(a["app_id"] in passed for a in apps),
            "total_quarantined": sum(a["state"] == "quarantined" for a in apps),
            "unused_blueprints": sum(blueprint.fingerprint(b) not in used(store) for b in blueprint.every())}
