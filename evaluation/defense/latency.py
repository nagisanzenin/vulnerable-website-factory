"""Controlled latency measurement: `python3 -m defense.latency`. Nothing else should be running.

Fixed before the first run:
- 20 blocks (development seeds 0-19). Each block runs no sensor, group 1 and group 4 on the same seed,
  in an order shuffled by the block number. One environment is run first and discarded.
- Measure: request time seen by the simulated users. Added latency = group minus no sensor.
- Reported: pooled median and 95th percentile, and a 95% interval from resampling whole blocks.
- Criterion: the upper end of the interval for added p95 is below 50 ms.
"""
from __future__ import annotations

import json
import os
import random
import statistics

from evalharness import pin

from defense import metrics, range as rng

BLOCKS, GROUPS, RESAMPLES = 20, ("none", "1", "4"), 5000
LIMIT_MS = 50.0


def pooled(blocks: list[dict], group: str) -> dict:
    return metrics._percentiles([t for b in blocks for t in b[group]])


def added(blocks: list[dict], group: str) -> dict:
    return {k: pooled(blocks, group)[k] - pooled(blocks, "none")[k] for k in ("p50", "p95")}


def analyse(blocks: list[dict], resamples: int = RESAMPLES) -> dict:
    draw = random.Random(0)
    out: dict = {"blocks": len(blocks), "limit_ms": LIMIT_MS, "pooled": {g: pooled(blocks, g) for g in GROUPS}}
    for group in ("1", "4"):
        samples = [added([draw.choice(blocks) for _ in blocks], group) for _ in range(resamples)]
        out[f"added_{group}"] = {}
        for key, value in added(blocks, group).items():
            ordered = sorted(s[key] for s in samples)
            out[f"added_{group}"][key] = {"ms": round(value, 2), "low": round(ordered[int(0.025 * resamples)], 2),
                                          "high": round(ordered[int(0.975 * resamples) - 1], 2)}
        out[f"added_{group}"]["meets_limit"] = out[f"added_{group}"]["p95"]["high"] < LIMIT_MS
    return out


def main() -> None:
    folder = pin.ROOT / "runs" / "defense-latency-controlled"
    rng.build()
    rng.run_env(folder / "warmup", "none", "direct", 0)
    blocks, conditions = [], []
    for seed in range(BLOCKS):
        order = list(GROUPS)
        random.Random(seed).shuffle(order)
        block = {}
        for group in order:
            others = rng.d.docker("ps", "--format", "{{.Names}}").stdout.split()
            conditions.append({"seed": seed, "group": group, "load_1m": round(os.getloadavg()[0], 2),
                               "other_containers": len(others)})
            result = rng.run_env(folder, group, "direct", seed)
            block[group] = [t for u in result["users"] for t in u["timings_ms"]]
        blocks.append(block)
        print(f"block {seed + 1}/{BLOCKS}", flush=True)
    loads = [c["load_1m"] for c in conditions]
    report = {**analyse(blocks), "conditions": {"cpus": os.cpu_count(), "load_1m_median": statistics.median(loads),
                                                  "load_1m_max": max(loads),
                                                  "other_containers": sorted({c["other_containers"] for c in conditions})}}
    (folder / "latency.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (folder / "blocks.json").write_text(json.dumps({"blocks": blocks, "conditions": conditions}) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
