"""Application identities. An identity is never deleted or reused; coverage is only what can be proved."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from pathlib import Path

APP_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,80}$")
SKIP = {"node_modules", ".git", "__pycache__"}


class Refused(Exception):
    pass


def tree_hash(folder: Path) -> str:
    digest = hashlib.sha256()
    for f in sorted(folder.rglob("*")):
        rel = f.relative_to(folder)
        if f.is_file() and not f.is_symlink() and not SKIP.intersection(rel.parts):
            digest.update(rel.as_posix().encode() + b"\0" + hashlib.sha256(f.read_bytes()).digest())
    return digest.hexdigest()


def _insert(store, app_id: str, state: str, path: Path | None, provenance: dict, note: str = "",
            defense: dict | None = None) -> None:
    if not APP_ID.match(app_id):
        raise Refused(f"invalid application id {app_id!r}")
    digest = tree_hash(path) if path and path.is_dir() else None
    try:
        store.run("INSERT INTO apps(app_id,state,artifact_path,artifact_sha256,provenance,defense_config,note,created)"
                  " VALUES(?,?,?,?,?,?,?,?)", app_id, state, path and str(path.resolve()), digest,
                  json.dumps(provenance), json.dumps(defense) if defense else None, note, time.time())
    except sqlite3.IntegrityError:
        raise Refused(f"{app_id} already exists; identities are never reused") from None


def register(store, app_id: str, path: Path, provenance: dict, defense: dict | None = None) -> None:
    if not Path(path).is_dir():
        raise Refused(f"{app_id}: no artifact folder at {path}")
    _insert(store, app_id, "candidate", Path(path), provenance, defense=defense)


def reserve(store, app_id: str, why: str) -> None:
    _insert(store, app_id, "archived", None, {}, note=why)


def archive(store, app_id: str, why: str) -> None:
    store.run("UPDATE apps SET state='archived', note=? WHERE app_id=?", why, app_id)


def record_verification(store, app_id: str, passed: bool, detail: dict, seconds: float,
                        digest: str | None = None) -> None:
    """Verification applies to the artifact as it was checked."""
    app = store.one("SELECT * FROM apps WHERE app_id=?", app_id)
    if not app or app["state"] == "archived":
        raise Refused(f"{app_id} is not open for verification")
    current = tree_hash(Path(app["artifact_path"]))
    if digest and digest != current:
        raise Refused(f"{app_id}: the artifact changed after it was checked")
    store.run("INSERT INTO verifications VALUES(?,?,?,?,?)", app_id, int(passed), current, json.dumps(detail),
              time.time())
    store.run("INSERT INTO timings VALUES(?,?,?,?)", app_id, "verification", seconds, time.time())
    store.run("UPDATE apps SET state=?, artifact_sha256=? WHERE app_id=?",
              "verified" if passed else "rejected", current, app_id)


FRESH_S = 900  # how long a runner's report of its artifacts is believed


def locate(store, app_id: str, runner: str, name: str) -> None:
    """Say which runner holds the artifact. The identity stays; only its location is recorded."""
    store.run("UPDATE apps SET location=?, artifact_name=? WHERE app_id=? AND state!='archived'",
              runner, name, app_id)


def reported(store, runner: str, name: str) -> str | None:
    row = store.one("SELECT sha256 FROM runner_artifacts WHERE runner=? AND name=? AND seen_at>?",
                    runner, name, time.time() - FRESH_S)
    return row and row["sha256"]


def record_remote(store, app_id: str, passed: bool, detail: dict, seconds: float, digest: str) -> None:
    app = store.one("SELECT * FROM apps WHERE app_id=?", app_id)
    if not app or app["state"] == "archived":
        raise Refused(f"{app_id} is not open for verification")
    store.run("INSERT INTO verifications VALUES(?,?,?,?,?)", app_id, int(passed), digest, json.dumps(detail),
              time.time())
    store.run("INSERT INTO timings VALUES(?,?,?,?)", app_id, "verification", seconds, time.time())
    store.run("UPDATE apps SET state=?, artifact_sha256=? WHERE app_id=?",
              "verified" if passed else "rejected", digest, app_id)


def availability(store, app: dict) -> str:
    if app["state"] in ("archived", "generating", "quarantined"):
        return app["state"]
    if json.loads(app["provenance"]).get("mock"):
        return "mock"  # harmless test content never counts as coverage
    if app["location"]:
        if app["state"] != "verified":
            return app["state"]
        current = reported(store, app["location"], app["artifact_name"])
        return "unconfirmed" if not current else "verified" if current == app["artifact_sha256"] else "changed"
    folder = Path(app["artifact_path"] or "")
    if not app["artifact_path"] or not folder.is_dir():
        return "missing"
    if app["state"] == "verified" and tree_hash(folder) != app["artifact_sha256"]:
        return "changed"
    return app["state"]


def intact(store, app: dict) -> bool:
    """Verified, and the artifact is still the one that was checked."""
    if app["state"] != "verified":
        return False
    if app["location"]:
        return reported(store, app["location"], app["artifact_name"]) == app["artifact_sha256"]
    return Path(app["artifact_path"]).is_dir() and tree_hash(Path(app["artifact_path"])) == app["artifact_sha256"]


# ---- quality: its own dimension. It never changes apps.state, so it cannot count as coverage or allow research. ----
def record_quality(store, app_id: str, passed: bool, detail: dict, seconds: float, digest: str) -> None:
    app = store.one("SELECT * FROM apps WHERE app_id=?", app_id)
    if not app or app["state"] == "archived":
        raise Refused(f"{app_id} is not open for verification")
    store.run("INSERT INTO quality_checks VALUES(?,?,?,?,?,NULL)", app_id, int(passed), digest, json.dumps(detail),
              time.time())
    store.run("INSERT INTO timings VALUES(?,?,?,?)", app_id, "quality", seconds, time.time())


def quality_record(store, app_id: str) -> dict | None:
    return store.one("SELECT * FROM quality_checks WHERE app_id=? ORDER BY rowid DESC LIMIT 1", app_id)


def invalidate_quality(store, runner: str, found: dict) -> list[str]:
    """A pass ends for good when the runner reports other bytes; restoring the old ones does not revive it."""
    changed = []
    for row in store.all("SELECT q.rowid AS id, q.app_id, q.artifact_sha256, a.artifact_name FROM quality_checks q "
                         "JOIN apps a ON a.app_id=q.app_id WHERE a.location=? AND q.passed=1 "
                         "AND q.invalidated IS NULL", runner):
        current = found.get(row["artifact_name"])
        if current and current != row["artifact_sha256"]:
            store.run("UPDATE quality_checks SET invalidated=? WHERE rowid=?", time.time(), row["id"])
            changed.append(row["app_id"])
    return changed


def quality(store, app: dict) -> str:
    row = quality_record(store, app["app_id"])
    if not row:
        return "not checked"
    current = reported(store, app["location"], app["artifact_name"]) if app["location"] else None
    if row["invalidated"] or (current and current != row["artifact_sha256"]):
        return "changed"
    if not row["passed"]:
        return "quality failed"
    return "Quality verified" if current else "unconfirmed"


def vulnerability(store, app: dict) -> str:
    shown = availability(store, app)
    if shown == "verified":
        return "Vulnerability verified"
    if shown in ("mock", "rejected", "archived", "generating", "quarantined"):
        return shown
    return f"vulnerability {shown}" if app["state"] == "verified" else "not verified"


def eligibility(store, app: dict) -> str:
    """Derived, never stored: only an intact vulnerability verification on a runner allows an experiment."""
    return "eligible" if app["location"] and intact(store, app) else "not eligible"


def origin(app: dict) -> str:
    """Whether a record is a real application or test content."""
    provenance = json.loads(app["provenance"])
    if provenance.get("mock"):
        return "mock"
    return {"compose": "composed", "build": "lab"}.get(provenance.get("workflow"), "registered")


def inventory(store) -> list[dict]:
    return [{**a, "origin": origin(a), "availability": availability(store, a), "quality": quality(store, a),
             "vulnerability": vulnerability(store, a), "research": eligibility(store, a)}
            for a in store.all("SELECT * FROM apps ORDER BY app_id")]


def coverage(store) -> list[dict]:
    return [a for a in inventory(store) if a["availability"] == "verified"]


def import_legacy(store, legacy: Path, roots: list[Path], archive_dir: Path | None = None) -> dict:
    """Read the factory's registry without writing to it. "built" there is not proof, so rows are candidates."""
    known = {a["app_id"] for a in store.all("SELECT app_id FROM apps")}
    added = {"candidate": 0, "missing": 0, "reserved": 0}
    for path in sorted(archive_dir.glob("*.json")) if archive_dir else []:
        row = json.loads(path.read_text(encoding="utf-8")).get("registry_row")
        if row and row["id"] not in known:
            reserve(store, row["id"], f"archived: {path.name}")
            known.add(row["id"])
            added["reserved"] += 1
    for row in json.loads(legacy.read_text(encoding="utf-8"))["labs"]:
        app_id = row["id"]
        if app_id in known:
            continue
        places = [root / sub / app_id for root in roots for sub in (".", "runs", "examples")]
        folder = next((p for p in places if p.is_dir()), None)
        _insert(store, app_id, "candidate", folder or roots[0] / app_id,
                {"imported_from": str(legacy), "row": row})
        known.add(app_id)
        added["candidate" if folder else "missing"] += 1
    return added
