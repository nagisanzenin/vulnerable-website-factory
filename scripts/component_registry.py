#!/usr/bin/env python3
"""Recompute file hashes in assets/design-kit/registry.json after a component changes.

    component_registry.py [--check]     --check only reports components whose files differ
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "assets" / "design-kit" / "registry.json"


def digest(path: str) -> str:
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def stale(registry: dict) -> list[str]:
    return [c["id"] for c in registry["components"] if any(digest(f) != h for f, h in c["files"].items())]


def main() -> int:
    registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
    changed = stale(registry)
    if "--check" in sys.argv[1:]:
        print("out of date: " + ", ".join(changed) if changed else "registry is current")
        return 1 if changed else 0
    for component in registry["components"]:
        component["files"] = {f: digest(f) for f in component["files"]}
    REGISTRY.write_text(json.dumps(registry, indent=2) + "\n", encoding="utf-8")
    print(f"updated {len(changed)} component(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
