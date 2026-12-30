"""What happens to an experiment once its job reports. Kept apart so the runner API needs no planner."""
from __future__ import annotations

import hashlib
import json
import time

from . import evidence

MAX_EVIDENCE = 200_000


def record(store, payload: dict, artifact_sha256: str, body) -> None:
    """Accept a record only if it describes exactly the experiment and artifact that were approved."""
    wanted = payload["experiment"]
    if (not isinstance(body, dict) or body.get("schema") != evidence.SCHEMA or body["experiment"] != wanted
            or body["lineage"]["artifact_sha256"] != payload["sha256"]
            or artifact_sha256 != payload["sha256"] or body["lineage"]["app_id"] != payload["app_id"]):
        raise ValueError("the record does not match the approved experiment")
    if not body["integrity"]["chain_ok"] or not body["integrity"]["claim_matches_sensor"]:
        raise ValueError("the record failed its own integrity checks")
    for key in ("attack_succeeded", "attack_detected", "legitimate_users_disrupted", "legitimate_step_success"):
        body["effectiveness"][key]
    body["fingerprint"], body["evaluation"], body["users"]
    text = json.dumps(body, indent=1, sort_keys=True)
    if len(text) > MAX_EVIDENCE or "FLAG{" in text.replace("FLAG{redacted}", ""):
        raise ValueError("the record is too large or holds a flag")
    path = store.evidence / "experiments" / f"{wanted['id']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    store.run("UPDATE experiments SET state='done', evidence_path=?, evidence_sha256=?, updated=? WHERE id=?",
              str(path), hashlib.sha256(text.encode()).hexdigest(), time.time(), wanted["id"])
    store.run("INSERT OR REPLACE INTO results VALUES(?,?,?,?,?)", wanted["id"], payload["app_id"],
              wanted["spec"]["profile"], str(path), time.time())


def settle(store) -> None:
    """An experiment whose job ended without a record failed or was cancelled. It needs a new approval."""
    for row in store.all("SELECT e.id, j.state FROM experiments e JOIN jobs j ON j.id=e.job_id "
                         "WHERE e.state='approved' AND j.state IN ('failed','cancelled','succeeded')"):
        store.run("UPDATE experiments SET state=?, updated=? WHERE id=?",
                  "cancelled" if row["state"] == "cancelled" else "failed", time.time(), row["id"])
