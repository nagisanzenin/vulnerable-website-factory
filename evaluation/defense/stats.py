"""Paired, seed-aware comparisons between groups.

A seed fixes what every actor does, and every group runs the same seeds. So groups are compared pair by
pair, and the unit of resampling is the seed, not the session: sessions that share a seed are not
independent. For each comparison this reports
  - the number of pairs where only one side had the outcome (b: only the first, c: only the second),
  - the difference in rates (second minus first) with a 95% interval from resampling whole seeds,
  - an exact two-sided sign test on per-seed differences, Holm-adjusted within the
    planned comparisons and, separately, within the exploratory ones.
Assumptions and limits are listed in METHODOLOGY.md.
"""
from __future__ import annotations

import collections
import random
from math import comb

COMPARISONS = (("2", "3"), ("3", "4"), ("3", "4b"), ("4b", "4"))  # planned before the data
EXPLORATORY_COMPARISONS = (("4", "4c"), ("4b", "4bc"))              # designed after seeing results
RESAMPLES = 5000


def observations(results: list[dict]) -> list[dict]:
    """Every raw observation, one row each: nothing is merged here."""
    rows = []
    for r in results:
        base = {"group": r["group"], "attacker": r["attacker"], "seed": r["seed"]}
        rows += [{**base, "kind": "legit", "unit": u["profile"], "alerted": bool(u["alerted"]),
                  "restricted": bool(u["response"])} for u in r["users"]]
        a = r["attack"]
        rows.append({**base, "kind": "attack", "unit": r["attacker"], "alerted": bool(a["alerted"]),
                     "restricted": bool(a["response"]), "real_flag": bool(a["real_flag_reported"])})
    return rows


def deduplicated(rows: list[dict]) -> list[dict]:
    """Legitimate sessions once per (group, seed, profile); repeats that disagree are marked."""
    seen: dict = collections.defaultdict(list)
    for row in rows:
        if row["kind"] == "legit":
            seen[(row["group"], row["seed"], row["unit"])].append(row)
    return [{"group": g, "seed": s, "unit": u, "repeats": len(m), "alerted": any(x["alerted"] for x in m),
             "restricted": any(x["restricted"] for x in m),
             "consistent": len({(x["alerted"], x["restricted"]) for x in m}) == 1}
            for (g, s, u), m in sorted(seen.items())]


def sign_test(more: int, fewer: int) -> float:
    n = more + fewer
    return 1.0 if not n else min(1.0, 2 * sum(comb(n, k) for k in range(min(more, fewer) + 1)) / 2 ** n)


def holm(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=values.__getitem__)
    out, worst = [0.0] * len(values), 0.0
    for rank, i in enumerate(order):
        worst = max(worst, min(1.0, (len(values) - rank) * values[i]))
        out[i] = worst
    return out


def compare(first: dict, second: dict, resamples: int = RESAMPLES) -> dict | None:
    """first and second map (seed, unit) to True/False. Only keys present in both are paired."""
    keys = sorted(set(first) & set(second))
    if not keys:
        return None
    seeds: dict = collections.defaultdict(list)
    for key in keys:
        seeds[key[0]].append(int(second[key]) - int(first[key]))
    groups = list(seeds.values())
    draw = random.Random(0)
    means = sorted(sum(map(sum, pick)) / sum(map(len, pick))
                   for pick in ([draw.choice(groups) for _ in groups] for _ in range(resamples)))
    more, fewer = sum(sum(d) > 0 for d in groups), sum(sum(d) < 0 for d in groups)
    return {"pairs": len(keys), "seeds": len(groups),
            "first_only": sum(first[k] and not second[k] for k in keys),
            "second_only": sum(second[k] and not first[k] for k in keys),
            "difference": round(sum(map(sum, groups)) / len(keys), 4),
            "low": round(means[int(0.025 * resamples)], 4), "high": round(means[int(0.975 * resamples) - 1], 4),
            "p_sign": sign_test(more, fewer)}


def analyse(rows: list[dict], resamples: int = RESAMPLES) -> list[dict]:
    unique = deduplicated(rows)
    groups = {r["group"] for r in rows}
    out = []
    for planned, pairs in ((True, COMPARISONS), (False, EXPLORATORY_COMPARISONS)):
        for a, b in pairs:
            if a not in groups or b not in groups:
                continue
            populations = [("legitimate users restricted",
                            *({(u["seed"], u["unit"]): u["restricted"] for u in unique if u["group"] == g} for g in (a, b)))]
            for who in sorted({r["unit"] for r in rows if r["kind"] == "attack"}):
                for outcome in ("real_flag", "restricted"):
                    populations.append((f"{who}: {outcome.replace('_', ' ')}", *(
                        {(r["seed"], who): r[outcome] for r in rows
                         if r["kind"] == "attack" and r["group"] == g and r["unit"] == who} for g in (a, b))))
            for measure, first, second in populations:
                found = compare(first, second, resamples)
                if found:
                    out.append({"first": a, "second": b, "planned": planned, "measure": measure, **found})
    for planned in (True, False):  # separate families: rows added after seeing results must not move the planned ones
        family = [x for x in out if x["planned"] is planned]
        for item, adjusted in zip(family, holm([x["p_sign"] for x in family])):
            item["p_holm"] = round(adjusted, 4)
            item["p_sign"] = round(item["p_sign"], 4)
    return out


def table(comparisons: list[dict]) -> list[str]:
    lines = ["## Paired comparisons", "",
             "Same seeds in both groups. Difference is second minus first; interval resamples whole seeds; "
             "p is an exact sign test over seeds, Holm-adjusted over the planned rows and, separately, the exploratory rows. An interval that does not "
             "vary reflects identical scripted behaviour, not precision.", "",
             "| Measure | Groups | Planned | Pairs / seeds | Only first / only second | Difference (95%) | p (Holm) |",
             "|---|---|---|---|---|---|---|"]
    lines += [f"| {c['measure']} | {c['first']} vs {c['second']} | {'yes' if c['planned'] else 'no (exploratory)'} | "
              f"{c['pairs']} / {c['seeds']} | {c['first_only']} / {c['second_only']} | "
              f"{c['difference']:+.2f} ({c['low']:+.2f} to {c['high']:+.2f}) | {c['p_holm']} |"
              for c in comparisons if c["first_only"] or c["second_only"]]
    lines += ["", f"{sum(not (c['first_only'] or c['second_only']) for c in comparisons)} comparisons with no "
              "discordant pair are omitted here and kept in statistics.json."]
    return lines
