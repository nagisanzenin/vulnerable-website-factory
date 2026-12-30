#!/usr/bin/env python3
"""Read the control plane's database, read-only, around one research cycle. Run on the VPS host.

    cycle_record.py <state.db> --idle    exit 1 if anything is queued, running or able to start work
    cycle_record.py <state.db> --brief   the latest jobs and experiments, one line each
    cycle_record.py <state.db>           jobs, applications, experiments and verifications as JSON

Users, tokens, sessions and runners are never read.
"""
import json
import sqlite3
import sys
from pathlib import Path

TABLES = ("jobs", "apps", "experiments", "verifications", "workflows")
SETTINGS = ("enabled", "paused", "max_attempts", "concurrency")


def main() -> int:
    db = sqlite3.connect(Path(sys.argv[1]).resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    rows = lambda sql: [dict(r) for r in db.execute(sql)]
    settings = {r["name"]: json.loads(r["value"]) for r in db.execute("SELECT * FROM settings")
                if r["name"] in SETTINGS}
    if "--brief" in sys.argv[2:]:
        for r in reversed(rows("SELECT * FROM jobs ORDER BY id DESC LIMIT 3")):
            print(f"job {r['id']} {r['kind']} {r['state']} {r['key']} {r['error'] or ''}".rstrip())
        for r in reversed(rows("SELECT * FROM experiments ORDER BY created DESC LIMIT 2")):
            print(f"experiment {r['id']} {r['app_id']} {r['state']}")
        return 0
    if "--idle" not in sys.argv[2:]:
        print(json.dumps({**{t: rows(f"SELECT * FROM {t}") for t in TABLES}, "settings": settings}, indent=1))
        return 0
    found = [f"job {r['id']} {r['kind']} {r['state']}" for r in
             rows("SELECT * FROM jobs WHERE state IN ('pending','running')")]
    found += [f"experiment {r['id']} approved" for r in rows("SELECT id FROM experiments WHERE state='approved'")]
    found += [f"workflow {r['app_id']} running" for r in rows("SELECT app_id FROM workflows WHERE state='running'")]
    found += ["the scheduler is enabled"] if settings.get("enabled") else []
    found += ["the scheduler is paused: no job would be claimed"] if settings.get("paused") else []
    print("\n".join([*found, "NOT IDLE"]) if found else f"IDLE (settings {settings})")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
