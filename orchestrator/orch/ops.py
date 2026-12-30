"""Administrative notifications and retention."""
from __future__ import annotations

import time


def notify(store, level: str, text: str) -> None:
    store.run("INSERT INTO notifications(at,level,text,acknowledged) VALUES(?,?,?,0)", time.time(), level, text[:300])


def retention(store, days: int = 30) -> dict:
    """Old job logs, ended sessions and acknowledged notices. The audit record is never pruned."""
    from . import auth

    cutoff, removed = time.time() - days * 86400, 0
    for log in store.logs.glob("*.log"):
        if log.stat().st_mtime < cutoff:
            log.unlink()
            removed += 1
    store.run("DELETE FROM sessions WHERE created<?", time.time() - auth.ABSOLUTE_S)
    store.run("DELETE FROM notifications WHERE acknowledged=1 AND at<?", cutoff)
    return {"logs": removed}
