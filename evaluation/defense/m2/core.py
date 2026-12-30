"""Module registry, manifest and profile validation, and the lifecycle interface."""
from __future__ import annotations

import hashlib
import hmac
import json
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIELDS = {"id", "version", "objective", "config_schema", "requires", "conflicts", "families", "resources",
          "telemetry", "isolation", "tests", "frameworks", "limitations"}
MODES = ("record", "alert", "block", "divert")
RESPONSES = ("restrict", "throttle", "alert")
LEVELS = ("conceptual", "implemented")  # "independently verified" needs a reviewer and is never self-declared


def _catalog() -> dict:
    return json.loads((HERE / "catalog.json").read_text(encoding="utf-8"))


def catalog() -> dict[str, dict]:
    return {m["id"]: m for m in _catalog()["modules"]}


def not_built() -> dict[str, str]:
    return _catalog()["not_built"]


def validate(manifest: dict, sources: dict | None = None) -> None:
    if set(manifest) != FIELDS:
        raise ValueError(f"{manifest.get('id')}: unknown or missing fields {sorted(set(manifest) ^ FIELDS)}")
    for mapping in manifest["frameworks"]:
        if mapping.get("level") not in LEVELS:
            raise ValueError(f"{manifest['id']}: a mapping level must be one of {LEVELS}")
        if sources is not None and mapping["id"] not in sources.get(mapping["source"], {}).get("identifiers", {}):
            raise ValueError(f"{manifest['id']}: {mapping['id']} is not in the hashed official data")


def profiles() -> list[str]:
    return sorted(p.stem for p in (HERE / "profiles").glob("*.json"))


def load_profile(name: str) -> dict:
    return json.loads((HERE / "profiles" / f"{name}.json").read_text(encoding="utf-8"))


def resolve(profile: dict, family: str) -> list[tuple[dict, dict]]:
    """(manifest, complete configuration) for each selected module, or ValueError."""
    if set(profile) - {"name", "adapter", "mode", "modules", "signals"}:
        raise ValueError("unknown profile field")
    if profile["mode"] not in MODES or set(profile.get("signals", {}).values()) - set(RESPONSES):
        raise ValueError("unknown mode or signal response")
    known, chosen = catalog(), []
    ids = [m["id"] for m in profile["modules"]]
    if len(ids) != len(set(ids)):
        raise ValueError("a module is selected twice")
    for wanted in profile["modules"]:
        manifest = known.get(wanted["id"])
        if not manifest or manifest["version"] != wanted["version"] or family not in manifest["families"]:
            raise ValueError(f"no {wanted['id']}@{wanted['version']} for {family}")
        missing = set(manifest["requires"]) - set(ids)
        clash = set(manifest["conflicts"]) & set(ids)
        if missing or clash:
            raise ValueError(f"{wanted['id']}: requires {sorted(missing)}, conflicts {sorted(clash)}")
        schema, given = manifest["config_schema"], wanted.get("config", {})
        if set(given) - set(schema):
            raise ValueError(f"{wanted['id']}: unknown configuration {sorted(set(given) - set(schema))}")
        config = {k: given.get(k, rule["default"]) for k, rule in schema.items()}
        for key, value in config.items():
            if type(value) is not int or not schema[key]["min"] <= value <= schema[key]["max"]:
                raise ValueError(f"{wanted['id']}: {key} is out of range")
        chosen.append((manifest, config))
    if profile["mode"] == "divert" and "honeypot.replica" not in ids:
        raise ValueError("divert needs honeypot.replica")
    return chosen


def derive(seed: int, module_id: str) -> random.Random:
    """One independent, repeatable random source per module, so later polymorphism stays deterministic."""
    return random.Random(hmac.new(str(seed).encode(), module_id.encode(), hashlib.sha256).digest())


class Module:
    """Lifecycle: setup (provision), verify, the request hooks, teardown. Hooks return signal codes."""

    def __init__(self, manifest: dict, config: dict, rng: random.Random, values: dict) -> None:
        self.manifest, self.config, self.rng, self.values = manifest, config, rng, values
        self.name = f"{manifest['id']}@{manifest['version']}"
        self.pages: dict[str, tuple[str, str]] = {}  # path -> (content type, body) served by the sensor
        self.secrets: dict[str, str] = {}            # text never written to telemetry -> its label

    def setup(self, modules: dict) -> None:
        """Create synthetic content. `modules` are the others, already constructed."""

    def verify(self, adapter, fetch) -> bool:
        """A decoy must not hide a page the application really has."""
        return all(adapter.reserved(path) or fetch(path) == 404 for path in self.pages)

    def before(self, client: str, session: str, method: str, path: str, everything: str, now: float) -> list[str]:
        return []

    def after(self, client: str, method: str, path: str, status: int, now: float) -> list[str]:
        return []

    def lure(self, path: str, html: str) -> str:
        return html

    def shown(self, session: str, text: str) -> None:
        pass

    def forget(self, client: str) -> None:
        pass

    def teardown(self) -> None:
        self.pages.clear()
        self.secrets.clear()
