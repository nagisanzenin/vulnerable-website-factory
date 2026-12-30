"""Read-only fingerprint of what an upgrade or rollback must not change. Run inside the worker container.
usage: python - [AUDIT_SEQ] < state.py   (AUDIT_SEQ: compare the audit history up to this entry)"""
import hashlib, json, os, sqlite3, sys
from pathlib import Path

data = Path(os.environ.get("ORCH_DATA", "/data"))
db = sqlite3.connect((data / "state.db").resolve().as_uri() + "?mode=ro", uri=True)
last = db.execute("SELECT COALESCE(MAX(seq),0) FROM audit").fetchone()[0]
upto = int(sys.argv[1]) if len(sys.argv) > 1 else last

def shown(name, rows):
    print(name, len(rows), hashlib.sha256(json.dumps(rows).encode()).hexdigest()[:16])

def show(name, sql, *args):
    shown(name, db.execute(sql, args).fetchall())

show("accounts", "SELECT name, role, password, disabled FROM users ORDER BY name")
show("scheduler", "SELECT name, value FROM settings WHERE name != 'heartbeat' ORDER BY name")
show("unfinished-jobs", "SELECT id FROM jobs WHERE state IN ('pending','running') ORDER BY id")
show("apps", "SELECT * FROM apps ORDER BY app_id")
show("workflows", "SELECT app_id, state, stage, approved_by FROM workflows ORDER BY app_id")
show("approvals", "SELECT app_id, user, role, artifact_sha256, at FROM approvals ORDER BY at, app_id")
show("verifications", "SELECT * FROM verifications ORDER BY at, app_id")
show("experiments", "SELECT * FROM experiments ORDER BY id")
shown("evidence-files", sorted((p.relative_to(data).as_posix(), hashlib.sha256(p.read_bytes()).hexdigest())
                               for p in (data / "evidence").rglob("*") if p.is_file()))
show("audit-history", "SELECT seq, hash FROM audit WHERE seq <= ? ORDER BY seq", upto)
print("audit-upto", upto)
