"""Variant identity: the same inputs always give the same id."""
from __future__ import annotations

import hashlib
import json

from .builder import TRANSFORM_VERSION
from .scenarios import FIXTURE_VERSION


def variant_id(*, baseline_commit: str, base_tree: str, scenario_id: str, condition: str, seed: int) -> str:
    inputs = [baseline_commit, base_tree, scenario_id, condition, seed, TRANSFORM_VERSION, FIXTURE_VERSION]
    return "V-" + hashlib.sha256(json.dumps(inputs).encode()).hexdigest()[:16]
