"""Append-only, hash-chained record of who did what. Shows edits; cannot stop someone who owns the file."""
from __future__ import annotations

import hashlib
import json
import time

FIELDS = ("at", "actor", "action", "target", "detail", "prev")


def _digest(entry: dict) -> str:
    return hashlib.sha256(json.dumps([entry[k] for k in FIELDS]).encode()).hexdigest()


def log(store, actor: str, action: str, target: str = "", detail: dict | None = None) -> None:
    with store.tx() as c:
        last = c.execute("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
        entry = {"at": time.time(), "actor": actor[:80], "action": action, "target": str(target)[:200],
                 "detail": json.dumps(detail or {})[:2000], "prev": last[0] if last else ""}
        c.execute("INSERT INTO audit(at,actor,action,target,detail,prev,hash) VALUES(?,?,?,?,?,?,?)",
                  (*(entry[k] for k in FIELDS), _digest(entry)))


def verify(store) -> bool:
    previous = ""
    for entry in store.all("SELECT * FROM audit ORDER BY seq"):
        if entry["prev"] != previous or entry["hash"] != _digest(entry):
            return False
        previous = entry["hash"]
    return True
