"""Score an application specification against the quality rubric.

Two answers are kept apart. "specified": the specification says the application has it. "checked": every
check named for it passed in a recorded gate run that had no failure. A specification never makes
anything checked, and a gate written by the application's author is not independent verification.

Run: python3 -m orch.quality SPEC.json [--evidence portal.json]
     python3 -m orch.quality --replay RESPONSE.json --requirement FILE --factory CHECKOUT
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

RUBRIC = Path(__file__).with_name("rubric.json")


def load_rubric() -> dict:
    return json.loads(RUBRIC.read_text(encoding="utf-8"))


def normalize(spec: dict) -> dict:
    """A factory planner specification names routes and modules; derive what it actually states."""
    if "routes" not in spec:
        return spec
    modules = spec.get("modules") or []
    machine = (spec.get("workflow") or {}).get("lifecycle_machine")
    flows = [name for module, name in (("checkout", "checkout"), ("scheduling", "reservations")) if module in modules]
    approvals = [{"name": a["id"], "approver": a["approver"]} for a in spec.get("approvals") or []]
    return {**spec, "pages": sorted({r["path"] for r in spec["routes"] if r.get("method") == "GET"}),
            "workflows": flows + ([machine] if machine else []) + approvals}


def _holds(rule: dict, spec: dict) -> bool:
    (kind, arg), = rule.items()
    if kind == "min":
        value = spec.get(arg[0])
        return isinstance(value, list) and len({json.dumps(v, sort_keys=True) for v in value}) >= arg[1]
    if kind == "has":
        value = spec.get(arg[0])
        return value.get(arg[1]) is True if isinstance(value, dict) else isinstance(value, list) and arg[1] in value
    if kind == "set":
        return bool(spec.get(arg[0]))
    if kind == "any":
        return any(_holds({k: v}, spec) for k, v in arg)
    if kind == "approval":
        return any(isinstance(w, dict) and w.get("approver") for w in spec.get("workflows") or [])
    raise ValueError(f"unknown rule {kind!r}")


def _passed(evidence: dict | None) -> list[str]:
    """Names of checks that passed, and only from a run in which nothing failed."""
    if not evidence or evidence.get("passed") is not True or evidence.get("failed"):
        return []
    return [name for group in (evidence.get("results") or {}).values() for name in group.get("passed", [])]


def evaluate(rubric: dict, spec: dict, evidence: dict | None = None) -> dict:
    spec, names = normalize(spec), _passed(evidence)
    rows = [{"id": c["id"], "area": c["area"], "tier": c["tier"], "title": c["title"],
             "specified": None if c["spec"] is None else _holds(c["spec"], spec),
             "checked": bool(c["checks"]) and all(any(re.search(p, n) for n in names) for p in c["checks"])}
            for c in rubric["criteria"]]

    def reached(column: str) -> str | None:
        top = None
        for tier in rubric["tiers"]:  # cumulative: a tier needs everything below it
            own = [r[column] for r in rows if r["tier"] == tier and r[column] is not None]
            if not own or not all(own):
                break
            top = tier
        return top

    return {"tier_specified": reached("specified"), "tier_checked": reached("checked"),
            "independently_verified": "no independent review is recorded", "criteria": rows}


def replay(factory: Path, requirement: Path, response: Path) -> tuple[dict, dict | None]:
    """Run the factory's own planner with a recorded answer in place of a model. It plans and validates only."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "planned"
        agent = f"cp {shlex.quote(str(Path(response).resolve()))} {{workdir}}/plan.json"
        done = subprocess.run(
            [sys.executable, str(Path(factory) / "scripts" / "plan_app.py"), "--requirement-file",
             str(Path(requirement).resolve()), "--out", str(out), "--agent-cmd", agent, "--corrections", "0"],
            capture_output=True, text=True, timeout=120, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        spec_file = out / "spec.json"
        if done.returncode == 0 and spec_file.is_file():
            return {"status": "planned"}, json.loads(spec_file.read_text(encoding="utf-8"))
        return {"status": "refused", "error": (done.stderr + done.stdout).strip()[:2000]}, None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("spec", nargs="?", type=Path)
    parser.add_argument("--evidence", type=Path, help="a gate report with named checks")
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--requirement", type=Path)
    parser.add_argument("--factory", type=Path)
    args = parser.parse_args(argv)
    read = lambda path: json.loads(path.read_text(encoding="utf-8")) if path else None
    if args.replay:
        result, spec = replay(args.factory, args.requirement, args.replay)
        if spec is None:
            print(json.dumps(result, indent=2))
            return 1
    else:
        spec = read(args.spec)
    print(json.dumps(evaluate(load_rubric(), spec, read(args.evidence)), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
