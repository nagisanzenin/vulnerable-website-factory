"""What each generated application does. The control plane picks it; the factory on the runner composes it.

A fingerprint covers functionality only. The seed picks names, data and palette, so two applications that
differ only by seed are the same application and are never both generated.
"""
from __future__ import annotations

import hashlib
import itertools
import json

BANKING = {"family": "banking"}  # one configuration only: its pinned checker knows Northgate's roles and accounts
EXTRAS = ("settings", "activity", "notifications", "reports")


def every() -> list[dict]:
    """Banking first, then every core behaviour once per combination of optional modules."""
    cores = [(commerce, booking, documents) for documents, booking, commerce in itertools.product(
        (False, True), ("none", "reservation", "job", "rental"), ("variant", "none", "tier"))
        if (commerce, booking) != ("none", "none")]
    subsets = [[e for bit, e in enumerate(EXTRAS) if mask >> bit & 1] for mask in range(16)]
    subsets.sort(key=lambda s: -len(s))
    found = [BANKING]
    for offset in range(len(subsets)):
        for index, (commerce, booking, documents) in enumerate(cores):
            found.append({"family": "planned", "commerce": commerce, "booking": booking, "documents": documents,
                          "extras": subsets[(offset + index) % len(subsets)], "seed": len(found)})
    return found


def fingerprint(blueprint: dict) -> str:
    functional = {k: v for k, v in blueprint.items() if k != "seed"}
    return hashlib.sha256(json.dumps(functional, sort_keys=True).encode()).hexdigest()


def next_unused(used: set) -> dict | None:
    return next((b for b in every() if fingerprint(b) not in used), None)
