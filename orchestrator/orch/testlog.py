"""Every test attempt, kept. A job row holds only its latest attempt; this table keeps them all, append-only.

passed, failed (the same artifact would fail again), error (the runner could not decide), aborted (cancelled,
lost or overran) and skipped (never ran). Each row is anchored in the audit chain by the hash of its evidence.
"""
from __future__ import annotations

import hashlib
import json
import time

from . import audit

TESTED = ("build", "verify", "quality", "compose", "experiment")  # jobs that are tests; local stages are not
STOPPED = ("runner lost", "worker lost", "timeout after", "cancelled")
COLUMNS = ("job_id", "attempt", "kind", "app_id", "app_version", "artifact_sha256", "seed", "config", "runner",
           "queued", "started", "finished", "outcome", "retried", "reason", "results", "evidence", "evidence_sha256")


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def outcome(ok: bool, cancelled: bool, error: str, retry: bool) -> str:
    if cancelled or (not ok and error.startswith(STOPPED)):
        return "aborted"
    return "passed" if ok else "error" if retry else "failed"


def _version(provenance: dict, report: dict) -> str:
    lineage = provenance.get("lineage") or report.get("lineage") or {}
    if lineage.get("catalogue"):
        return (f"{lineage['catalogue']} {lineage.get('catalogue_version', '')} @ "
                f"{str(lineage.get('factory_commit', ''))[:12]}")
    if "fingerprint" in provenance:
        commit = (report.get("generation") or {}).get("factory_commit") or report.get("verifier_commit")
        return f"blueprint {provenance['fingerprint'][:12]}" + (f" @ {commit[:12]}" if commit else "")
    return "unversioned"


def _gate(gate: dict) -> str:
    if "checks" not in gate:
        return "passed" if gate.get("passed") else "failed"
    if not gate["checks"]:
        return "skipped"
    failed = gate.get("failed") or []
    return f"failed ({len(failed)} of {gate['checks']})" if failed else f"passed ({gate['checks']} checks)"


def _insert(c, row: dict) -> int:
    return c.execute(f"INSERT INTO test_attempts({','.join(COLUMNS)}) VALUES({','.join('?' * len(COLUMNS))})",
                     [row.get(name) for name in COLUMNS]).lastrowid


def record(c, job, attempt: int, result: str, reason: str, retried: bool, report: dict | None) -> int | None:
    """Called inside the transaction that ends the attempt, so neither can happen without the other."""
    if job["kind"] not in TESTED:
        return None
    payload, report = json.loads(job["payload"]), report or {}
    app = c.execute("SELECT provenance FROM apps WHERE app_id=?", (payload.get("app_id"),)).fetchone()
    wanted = payload.get("experiment") or {}
    results, evidence = {}, {"report": report}
    gates = (report.get("quality") or {}).get("gates") or {}
    if gates:
        results = {name: _gate(gate) for name, gate in gates.items()}
    elif report.get("oracle"):
        results = {str(r.get("expect")): f"exit {r.get('exit')}" for r in report["oracle"]}
    exp = c.execute("SELECT evidence_path, evidence_sha256 FROM experiments WHERE id=? AND job_id=? AND "
                    "state='done'", (wanted.get("id"), job["id"])).fetchone()
    if exp:
        evidence.update(experiment_evidence=exp["evidence_path"], experiment_evidence_sha256=exp["evidence_sha256"])
        with open(exp["evidence_path"], encoding="utf-8") as f:
            results = json.load(f)["effectiveness"]
    text = json.dumps(evidence, sort_keys=True)
    ran = result != "skipped"
    return _insert(c, {
        "job_id": job["id"], "attempt": attempt, "kind": job["kind"], "app_id": payload.get("app_id"),
        "app_version": _version(json.loads(app["provenance"]) if app else {}, report),
        "artifact_sha256": report.get("artifact_sha256") or payload.get("sha256"),
        "seed": (wanted.get("spec") or payload.get("blueprint") or {}).get("seed"),
        "config": json.dumps({**payload, "timeout_s": job["timeout_s"], "max_attempts": job["max_attempts"]},
                             sort_keys=True),
        "runner": job["target"], "queued": job["created"], "started": job["started"] if ran else None,
        "finished": time.time(), "outcome": result, "retried": int(retried), "reason": reason[:500],
        "results": json.dumps(results, sort_keys=True), "evidence": text, "evidence_sha256": digest(text)})


def never_run(c, experiment, reason: str) -> int:
    """A proposal that was turned down: the test exists on record and was not run."""
    app = c.execute("SELECT provenance FROM apps WHERE app_id=?", (experiment["app_id"],)).fetchone()
    spec, text = json.loads(experiment["spec"]), json.dumps({"experiment": experiment["id"]})
    return _insert(c, {
        "attempt": 0, "kind": "experiment", "app_id": experiment["app_id"],
        "app_version": _version(json.loads(app["provenance"]) if app else {}, {}),
        "artifact_sha256": experiment["artifact_sha256"], "seed": spec.get("seed"),
        "config": json.dumps({"experiment": {"id": experiment["id"], "spec": spec}}, sort_keys=True),
        "queued": experiment["created"], "finished": time.time(), "outcome": "skipped", "retried": 0,
        "reason": reason[:500], "results": "{}", "evidence": text, "evidence_sha256": digest(text)})


def anchor(store, row_id: int | None) -> None:
    """Put the row's hash in the audit chain. After the transaction: the chain takes its own."""
    if row_id is None:
        return
    row = store.one("SELECT * FROM test_attempts WHERE id=?", row_id)
    audit.log(store, "system", "test-recorded", row["app_id"], {
        "test": row_id, "job": row["job_id"], "attempt": row["attempt"], "kind": row["kind"],
        "outcome": row["outcome"], "evidence_sha256": row["evidence_sha256"]})


def listing(store, app_id: str | None = None) -> list[dict]:
    rows = store.all("SELECT * FROM test_attempts ORDER BY id")
    return [r for r in rows if not app_id or r["app_id"] == app_id]


def shown(rows: list[dict]) -> list[dict]:
    """The columns a person reads; config and evidence stay in the database."""
    clock = lambda at: time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(at)) if at else ""
    return [{**r, "test": r["id"], "artifact": str(r["artifact_sha256"] or "")[:12], "started_utc": clock(r["started"]),
             "finished_utc": clock(r["finished"]), "evidence": r["evidence_sha256"][:12],
             "results": "; ".join(f"{k}: {v}" for k, v in json.loads(r["results"]).items())} for r in rows]


SHOWN = ["test", "job_id", "attempt", "kind", "app_id", "app_version", "artifact", "seed", "runner", "started_utc",
         "finished_utc", "outcome", "retried", "reason", "results", "evidence"]
