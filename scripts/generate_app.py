#!/usr/bin/env python3
"""Compose one synthetic application from a blueprint, for unattended generation.

A blueprint names functionality only. This script turns it into a specification, passes it through the
planner's own checks as a recorded answer (no model, no network), and composes the lab. The same blueprint
against the same commit gives byte-identical files. Nothing is built or run here.

  scripts/generate_app.py --blueprint blueprint.json --out <lab-dir>
"""

from __future__ import annotations

import argparse
import json
import random
import shlex
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import compose_app  # noqa: E402
import plan_app  # noqa: E402

COMMERCE = ("none", "variant", "tier")
BOOKING = ("none", "reservation", "job", "rental")
EXTRAS = ("settings", "activity", "notifications", "reports")
KEYS = {"family", "commerce", "booking", "documents", "extras", "seed"}
# No trigger words: requirement_errors reads this text for functionality it must find.
REQUIREMENT = "Synthetic business application composed from reviewed modules."
BANKING = ROOT / "tests" / "fixtures" / "banking" / "northgate.response.json"

FIRST = ("Alder", "Brook", "Cinder", "Dunmore", "Elm", "Foxglove", "Granite", "Hollow", "Ivy", "Juniper",
         "Kestrel", "Larch", "Mallow", "Nettle", "Orchard", "Pennant", "Quill", "Rowan", "Sorrel", "Teasel")
SECOND = ("Works", "Supply", "Yard", "Studio", "Depot", "Collective", "Trading", "Workshop", "Partners", "House")
# (categories, six item names per category). Some names carry words the product artwork varies on.
TRADES = (
    (("Fasteners", "Bench tools", "Workwear", "Storage"),
     (("Brass screw", "Coach bolt", "Wall plug", "Chain link", "Steel washer", "Cap nut"),
      ("Block plane", "Claw hammer", "Marking gauge", "Soft grip driver", "Bar clamp", "Steel rule"),
      ("Canvas apron", "Knee pad", "Work glove", "Ear defender", "Safety glasses", "Tool belt"),
      ("Stacking crate", "Parts tray", "Wall rail", "Drawer insert", "Canvas roll", "Shelf bracket"))),
    (("Paper", "Writing", "Desk", "Post"),
     (("Ledger book", "Dot grid pad", "Index cards", "Kraft sheets", "Memo block", "Tracing roll"),
      ("Fountain pen", "Fine liner", "Drafting pencil", "Ink bottle", "Highlighter set", "Grip refill"),
      ("Letter tray", "Desk mat", "Paper weight", "Lamp stem", "Cable link", "Bookend pair"),
      ("Mailing tube", "Flat mailer", "Wax seal", "Postal scale", "Parcel tape", "Address stamp"))),
    (("Seeds", "Pots", "Tools", "Watering"),
     (("Bean seed", "Kale seed", "Squash seed", "Poppy seed", "Basil seed", "Chard seed"),
      ("Clay pot", "Seed tray", "Trough planter", "Hanging basket", "Saucer set", "Grow bag"),
      ("Hand trowel", "Pruning knife", "Weeding fork", "Kneeling pad", "Dibber bar", "Twine reel"),
      ("Brass rose", "Hose tube", "Can spout", "Drip valve", "Hose link", "Rain gauge"))),
)
ROOMS = (("Studio one", "room"), ("Bench two", "bench"), ("North bay", "bay"), ("Annex", "room"))


def check(blueprint: object) -> dict:
    """Only the blueprint vocabulary is accepted; nothing else reaches the composer."""
    if blueprint == {"family": "banking"}:
        return blueprint
    ok = (isinstance(blueprint, dict) and set(blueprint) == KEYS and blueprint["family"] == "planned"
          and blueprint["commerce"] in COMMERCE and blueprint["booking"] in BOOKING
          and isinstance(blueprint["documents"], bool) and type(blueprint["seed"]) is int
          and isinstance(blueprint["extras"], list) and set(blueprint["extras"]) <= set(EXTRAS)
          and (blueprint["commerce"], blueprint["booking"]) != ("none", "none"))
    if not ok:
        raise ValueError(f"unsupported blueprint: {blueprint}")
    return blueprint


def _slug(text: str) -> str:
    return "-".join(text.lower().split())


def _catalog(rng: random.Random, tier: bool) -> dict:
    categories, names = rng.choice(TRADES)
    rows = []
    for category, items in zip(categories, names, strict=True):
        for name in items:
            price = rng.randrange(250, 9000, 25)
            row = {"category": _slug(category), "slug": _slug(name), "name": name,
                   "summary": f"{name} held in {category.lower()} stock.",
                   "description": f"{name} from the {category.lower()} range, sold from shared stock.",
                   "price_cents": price, "stock": rng.randrange(5, 60), "image": "/mark.svg"}
            if tier:
                row["tiers"] = [{"min_qty": 5, "unit_cents": price * 9 // 10}]
            rows.append(row)
    return {"categories": [{"slug": _slug(c), "name": c, "blurb": f"{c} for the trade counter."} for c in categories],
            "products": rows}


def specification(blueprint: dict) -> dict:
    """The planner's answer for this blueprint, before the planner's own completion and checks."""
    rng = random.Random(blueprint["seed"])
    product = f"{rng.choice(FIRST)} {rng.choice(SECOND)}"
    commerce, booking = blueprint["commerce"], blueprint["booking"]
    modules = ["auth", "chart", *[m for m in EXTRAS if m in blueprint["extras"]]]
    config, dataset, workflow, acceptance = {}, {}, {}, ["An account sees only its own records."]
    if commerce != "none":
        modules += ["listing", "catalog", "pricing", "inventory", "cart", "checkout", "orders"]
        config = {"listing": {"page_size": 8}, "catalog": {"pricing_mode": commerce, "stock_mode": "product"},
                  "pricing": {"mode": commerce}, "inventory": {"mode": "product"}}
        dataset.update(_catalog(rng, commerce == "tier"))
        acceptance.append("Checkout writes an order and lowers shared stock.")
    if booking != "none":
        modules += ["lifecycle", "scheduling"]
        rooms = rng.sample(ROOMS, 2)
        dataset["resources"] = [{"name": name, "kind": kind, "location": "Ground floor"} for name, kind in rooms]
        dataset["slots"] = [{"resource": name, "starts_at": f"2030-07-{day:02d} 10:00",
                             "ends_at": f"2030-07-{day:02d} 12:00"} for name, _ in rooms for day in (2, 3, 4)]
        acceptance.append("A reserved time is closed to other accounts.")
        if booking != "reservation":
            workflow["lifecycle_machine"] = booking
            acceptance.append(f"A {booking} moves only through allowed states.")
    if blueprint["documents"]:
        modules.append("documents")
        dataset["documents"] = [
            {"title": title, "reference": f"DOC-{rng.randrange(1000, 9999)}", "issued_at": "2030-06-01 09:00",
             "body": f"{title} for this account, issued by {product}."}
            for title in ("Account terms", "Welcome letter")]
        acceptance.append("A document downloads only for its own account.")
    theme = "commerce" if commerce != "none" else rng.choice(("saas", "civic"))
    return {"purpose": f"Synthetic application for {product}.",
            "identity": {"product": product, "tagline": f"Accounts and records for {product}", "cookie": "app.sid",
                         "home": "/dashboard"},
            "branding": {"theme": theme, "layout": rng.choice(("rail", "stack", "split")), "mark": product[0]},
            "modules": modules, "config": config, "workflow": workflow, "dataset": dataset,
            "acceptance": acceptance, "routes": [], "navigation": []}


def generate(blueprint: object, out: Path) -> Path:
    """Write the composed lab to out, with the specification it was checked against in artifacts/spec.json."""
    check(blueprint)
    if blueprint == {"family": "banking"}:
        spec = json.loads(BANKING.read_text(encoding="utf-8"))["spec"]
        requirement = (BANKING.parent / "northgate.requirement.txt").read_text(encoding="utf-8").strip()
    else:
        spec, requirement = specification(blueprint), REQUIREMENT
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp).resolve()
        answer = work / "answer.json"
        answer.write_text(json.dumps({"status": "planned", "limitations": [], "spec": spec}), encoding="utf-8")
        result = plan_app.plan(requirement, work / "planned", agent_cmd=f"cp {shlex.quote(str(answer))} "
                               "{workdir}/plan.json", corrections=0, access="roles" in spec)
        if result["status"] != "planned":
            raise ValueError(f"the planner refused the specification: {result.get('errors') or result}")
        planned = Path(result["spec"])
        compose_app.compose(planned, out)
        checked = json.loads(planned.read_text(encoding="utf-8"))
        checked.pop("presentation", None)  # a temporary path
        (out / "artifacts" / "spec.json").write_text(json.dumps(checked, indent=2, sort_keys=True) + "\n",
                                                     encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blueprint", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        generate(json.loads(args.blueprint.read_text(encoding="utf-8")), args.out.resolve())
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    print(f"OK  {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
