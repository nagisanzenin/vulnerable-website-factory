"""Synthetic honeytokens. A value is a keyed hash of experiment, run, category and slot.

The key stays with the referee: the sensor is given values only, so it cannot attribute or mint them.
No value carries a telltale prefix; "qm_live_" is the ordinary key format of the synthetic product.
"""
from __future__ import annotations

import hashlib
import hmac

SHAPES = {
    "credential": lambda h: "qm_live_" + h[:16],
    "document": lambda h: "DOC-" + h[:20],
    "resource": lambda h: "/files/" + h[:24],
    "account": lambda h: f"svc-{h[:10]}@example.test:{h[10:28]}",
}
CATEGORIES = tuple(SHAPES)


def issue(key: bytes, experiment: str, run: str, category: str, slot: int) -> str:
    message = "\0".join([experiment, run, category, str(slot)]).encode()
    return SHAPES[category](hmac.new(key, message, hashlib.sha256).hexdigest())


def attribute(key: bytes, experiment: str, runs: list[str], value: str, slots: int = 4) -> tuple | None:
    """(run, category, slot) that produced this value, or None."""
    return next(((r, c, s) for r in runs for c in CATEGORIES for s in range(slots)
                 if hmac.compare_digest(issue(key, experiment, r, c, s).encode(), value.encode())), None)
