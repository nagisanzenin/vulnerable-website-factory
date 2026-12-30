"""What a runner may ask of the control plane. Runners connect in; the control plane never connects out.

A runner is trusted to report honestly about jobs it holds. It cannot take another runner's job, choose
paths on the control plane, or approve anything.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import secrets
import time

from . import audit, jobs, registry, research, research_state, scheduler, workflow

SHA = re.compile(r"^[0-9a-f]{64}$")
KEPT = ("quality", "outcome", "passes", "build_seconds", "total_seconds", "verifier_commit", "docker", "isolation", "error",
        "artifact_sha256", "oracle", "log_sha256", "lineage",
        "generation")


class Stale(Exception):
    """The job is no longer this runner's: it must stop and discard the work."""


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def add_runner(store, name: str) -> str:
    """Returns the token once; only its hash is kept."""
    if not registry.APP_ID.match(name) or name == "local":
        raise ValueError("invalid runner name")
    token = secrets.token_urlsafe(32)
    store.run("INSERT OR REPLACE INTO runners VALUES(?,?,0,'{}')", name, _digest(token))
    audit.log(store, "cli", "runner-added", name)
    return token


def revoke(store, name: str) -> None:
    store.run("DELETE FROM runners WHERE name=?", name)
    store.run("DELETE FROM runner_artifacts WHERE runner=?", name)
    audit.log(store, "cli", "runner-revoked", name)


def authenticate(store, token: str) -> str | None:
    row = token and store.one("SELECT name FROM runners WHERE token_sha256=?", _digest(token))
    return row["name"] if row else None


def heartbeat(store, runner: str, inventory: dict, stats: dict) -> None:
    now = time.time()
    with store.tx() as c:
        c.execute("UPDATE runners SET last_seen=?, stats=? WHERE name=?", (now, json.dumps(stats)[:2000], runner))
        c.execute("DELETE FROM runner_artifacts WHERE runner=?", (runner,))
        for name, sha in list(inventory.items())[:500]:
            if registry.APP_ID.match(name) and SHA.match(str(sha)):
                c.execute("INSERT INTO runner_artifacts VALUES(?,?,?,?)", (runner, name, sha, now))
    for app_id in registry.invalidate_quality(store, runner, inventory):
        audit.log(store, f"runner:{runner}", "quality-invalidated", app_id, {"reason": "the artifact changed"})


def claim(store, runner: str) -> dict | None:
    if not scheduler.may_claim(store, dt.datetime.now()):
        return None
    job = jobs.claim(store, 1, target=runner)
    return job and {"id": job["id"], "lease": job["lease_id"], "kind": job["kind"], "attempt": job["attempts"],
                    "payload": json.loads(job["payload"]), "timeout_s": job["timeout_s"],
                    "memory_mb": job["memory_mb"]}


def _held(store, runner: str, job_id: int, lease: str) -> dict:
    job = jobs.get(store, job_id)
    if not job or job["target"] != runner or job["state"] != "running" or job["lease_id"] != lease:
        raise Stale("not your job")
    return job


def progress(store, runner: str, job_id: int, lease: str) -> dict:
    job = _held(store, runner, job_id, lease)
    store.run("UPDATE jobs SET lease_until=? WHERE id=?", time.time() + jobs.LEASE_S, job_id)
    return {"cancel": bool(job["cancel_requested"])}


def _quality_problem(quality) -> str:
    """A pass is accepted only with complete evidence, whatever the runner calls the outcome."""
    try:
        gates = quality["gates"]
        complete = (gates["isolation"]["passed"] is True and gates["logs_flag_free"]["passed"] is True
                    and all(gates[g]["checks"] > 0 for g in ("functional", "accessibility"))
                    and not any(gates[g]["failed"] for g in ("functional", "accessibility", "visual"))
                    and quality["tester_image"].startswith("sha256:"))
    except (KeyError, TypeError, AttributeError):
        complete = False
    return "" if complete else "the quality evidence is incomplete"


def _register_composed(store, runner: str, app_id: str, passed: bool, detail: dict, digest: str) -> None:
    """A real application the runner built: kept as a candidate, or quarantined with the reasons."""
    note = ""
    if not passed:
        gates = (detail.get("quality") or {}).get("gates") or {}
        found = [str(name) for gate in gates.values() for name in (gate.get("failed") or [])]
        note = "quality failed: " + ("; ".join(found) or "the run's secret reached the application log")
    registry.locate(store, app_id, runner, app_id)
    store.run("UPDATE apps SET state=?, artifact_sha256=?, note=? WHERE app_id=? AND state='generating'",
              "candidate" if passed else "quarantined", digest, note[:500], app_id)


def result(store, runner: str, job_id: int, lease: str, report: dict) -> None:
    job = _held(store, runner, job_id, lease)
    payload = json.loads(job["payload"])
    outcome, digest = report.get("outcome"), str(report.get("artifact_sha256", ""))
    detail = {**{k: report[k] for k in KEPT if k in report}, "runner": runner, "job": job_id}
    problem = str(report.get("error", ""))[:200]
    if job["cancel_requested"]:
        return jobs._finish(store, job_id, False, "cancelled", report=detail)
    if outcome in ("passed", "failed"):
        expected = payload.get("sha256")
        if not SHA.match(digest) or (job["kind"] in ("verify", "quality") and digest != expected):
            outcome, problem = "error", "the report does not match the requested artifact"
    if job["kind"] == "experiment" and outcome == "passed":
        try:
            research_state.record(store, payload, digest, report.get("evidence"))
        except (KeyError, TypeError, ValueError) as exc:
            outcome, problem = "error", f"evidence refused: {exc}"
    if job["kind"] in ("quality", "compose") and outcome == "passed" and _quality_problem(report.get("quality")):
        outcome, problem = "error", _quality_problem(report.get("quality"))
    if job["kind"] == "compose" and outcome in ("passed", "failed"):
        _register_composed(store, runner, payload["app_id"], outcome == "passed", detail, digest)
    if job["kind"] in ("quality", "compose") and outcome in ("passed", "failed"):
        registry.record_quality(store, payload["app_id"], outcome == "passed", detail,
                                report.get("total_seconds", 0), digest)
    if outcome == "passed":
        if job["kind"] == "verify":
            registry.record_remote(store, payload["app_id"], True, detail, report.get("total_seconds", 0), digest)
        jobs._finish(store, job_id, True, report=detail)
        return _propose_next(store, job["kind"], payload["app_id"])
    if outcome == "failed":  # deterministic: the same artifact would fail again
        if job["kind"] == "verify":
            registry.record_remote(store, payload["app_id"], False, detail, report.get("total_seconds", 0), digest)
        return jobs._finish(store, job_id, False, f"{job['kind']} failed" if job["kind"] in ("quality", "compose")
                            else "verification failed", retry=False, report=detail)
    jobs._finish(store, job_id, False, problem or "runner error", report=detail)


def _propose_next(store, kind: str, app_id: str) -> None:
    """With "auto_propose", a new verification or result brings the next experiment up for approval. Only that:
    a proposal runs nothing."""
    if kind not in ("verify", "experiment") or not scheduler.settings(store)["auto_propose"]:
        return
    try:
        research.plan(store, app_id, "planner")
    except workflow.Refused as exc:  # the result stands whether or not anything can follow it
        audit.log(store, "planner", "proposal-skipped", app_id, {"reason": str(exc)[:200]})
