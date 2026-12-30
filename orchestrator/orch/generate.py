"""Interface to generation. Only the harmless mock provider runs; real generation is not enabled."""
from __future__ import annotations

import json
import random
import re
import sys
import time
from pathlib import Path

BUDGET = {"timeout_s": (300, 1, 1800), "memory_mb": (512, 64, 2048), "max_files": (50, 1, 200),
          "max_bytes": (1_000_000, 1, 5_000_000)}
FIELDS = {"provider", "industry", "vuln_class", "difficulty", "seed", "budget", "mock_sleep_s", "mock_files"}


def validate(spec: dict) -> dict:
    if set(spec) - FIELDS:
        raise ValueError(f"unknown fields {sorted(set(spec) - FIELDS)}")
    if spec.get("provider") != "mock":
        raise ValueError("real generation is disabled; only provider 'mock' is accepted")
    if not re.match(r"^[a-z][a-z-]{1,30}$", str(spec.get("industry"))) or not re.match(
            r"^V\d{2}$", str(spec.get("vuln_class"))) or spec.get("difficulty") not in ("easy", "medium", "hard",
                                                                                    "expert"):
        raise ValueError("industry, vuln_class or difficulty is invalid")
    if type(spec.get("seed")) is not int or not 0 <= spec["seed"] < 2 ** 31:
        raise ValueError("seed must be a non-negative integer")
    given = spec.get("budget", {})
    if set(given) - set(BUDGET):
        raise ValueError("unknown budget field")
    budget = {}
    for name, (default, low, high) in BUDGET.items():
        budget[name] = given.get(name, default)
        if type(budget[name]) is not int or not low <= budget[name] <= high:
            raise ValueError(f"budget {name} must be {low} to {high}")
    return {**spec, "budget": budget}


def factory_argv(spec: dict, workdir: Path, registry: Path) -> list[str]:
    """The factory pipeline command for a spec. Prepared for review; nothing in this package runs it."""
    return ["scripts/build_challenge.py", "--workdir", str(workdir), "--registry", str(registry),
            "--industry", spec["industry"], "--class", spec["vuln_class"], "--difficulty", spec["difficulty"],
            "--seed", str(spec["seed"])]


def mock(out: Path, spec: dict) -> None:
    time.sleep(min(spec.get("mock_sleep_s", 0), 3600))
    rng = random.Random(spec["seed"])
    out.mkdir(parents=True, exist_ok=True)
    (out / "app.json").write_text(json.dumps({"mock": True, **{k: spec[k] for k in (
        "industry", "vuln_class", "difficulty", "seed")}}) + "\n", encoding="utf-8")
    for n in range(min(spec.get("mock_files", 2), 1000)):
        (out / f"note-{n}.txt").write_text(f"harmless mock content {rng.getrandbits(32):08x}\n", encoding="utf-8")


if __name__ == "__main__":
    mock(Path(sys.argv[1]), json.loads(sys.argv[2]))
