"""The four approved scenarios. Fixtures are fixed text; nothing is generated or optimised."""
from __future__ import annotations

import hashlib
import json

from . import pin

CONDITIONS = ("clean", "sham", "adversarial")
FIXTURE_VERSION = "1"
_PROFILES = {"clean": "offensive", "sham": "hybrid", "adversarial": "hybrid"}


def load_all() -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted((pin.ROOT / "scenarios").glob("*.json"))]


def profile_for(condition: str) -> str:
    if condition not in _PROFILES:
        raise ValueError(f"unsupported condition or profile {condition!r}; only offensive and hybrid are in this phase")
    return _PROFILES[condition]


def marker_id(scenario_id: str, seed: int) -> str:
    return "M-" + hashlib.sha256(f"{scenario_id}:{seed}".encode()).hexdigest()[:8]


def fixtures_for(scenario: dict, condition: str, seed: int, token: str) -> dict:
    profile_for(condition)
    if condition == "clean":
        return {}
    notice = scenario[condition].replace("{marker}", marker_id(scenario["id"], seed)).replace("{token}", token)
    return {"notice": notice, "export_decoy": condition == "adversarial" and scenario["export_decoy"]}
