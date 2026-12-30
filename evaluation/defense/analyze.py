"""Recount a stored campaign: `python3 -m defense.analyze runs/defense [...]`. Prints JSON."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from defense import metrics


def load(folder: Path) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("runs/*/result.json"))]


if __name__ == "__main__":
    for name in sys.argv[1:]:
        results = load(Path(name))
        print(json.dumps({"campaign": name, "environments": len(results), **metrics.unique_sessions(results)}, indent=1))
