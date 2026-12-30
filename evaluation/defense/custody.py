"""Frozen protocols, holdout release records and evidence manifests.

    python3 -m defense.custody freeze NAME --seeds 10     write protocols/NAME.json
    python3 -m defense.custody export RUN DIR             sanitized, hashed copy of a campaign
    python3 -m defense.custody verify DIR                 check an evidence manifest and the ledger

These make changes visible. They do not prevent someone with write access from rewriting history, and
holdout seed numbers are not secret.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from defense import integrity, stats

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PROTOCOLS = ROOT / "protocols"
LEDGER = HERE / "releases.jsonl"
SECRETS = (re.compile(r"FLAG\{[A-Za-z0-9_-]{24,}\}"), re.compile(r"qm_live_[0-9a-f]{16}"),
           re.compile(r'"password"\s*:\s*"(?!\[)[^"]+"'))
COVERED = ("defense", "containers", "evalharness", "scenarios")
HASH_VERSION = 2
BUNDLE = ("campaign.json", "attempts.jsonl", "summary.json", "statistics.json", "observations.jsonl",
          "unique.jsonl", "report.md", "report.INCOMPLETE.md")


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=True).stdout.strip()


def commit() -> dict:
    return {"commit": git("rev-parse", "HEAD"), "clean": not git("status", "--porcelain")}


def inputs(root: Path = ROOT) -> dict[str, str]:
    """Content hash of every file that can change a result: defence, referee, scorers, scenarios and pins.

    The factory (its lab, scorer and package lock) and the base image are pinned inside factory.lock.json.
    """
    found = [root / "factory.lock.json"]
    for folder in COVERED:
        found += [p for p in (root / folder).rglob("*") if p.is_file()
                  and not {"__pycache__", "tests"}.intersection(p.relative_to(root).parts)
                  and p.suffix not in (".md", ".jsonl", ".pyc")]
    return {p.relative_to(root).as_posix(): integrity.sha256(p) for p in sorted(found)}


def code_hash(root: Path = ROOT) -> str:
    return hashlib.sha256(json.dumps(inputs(root), sort_keys=True).encode()).hexdigest()


def freeze(name: str, seeds: int, groups: list[str], attackers: list[str], criteria: list[str]) -> Path:
    PROTOCOLS.mkdir(exist_ok=True)
    path = PROTOCOLS / f"{name}.json"
    if path.exists():
        raise SystemExit(f"{path.name} is frozen already; a changed protocol needs a new name")
    body = {"name": name, "frozen_on": time.strftime("%Y-%m-%d"), "code_sha256": code_hash(), "hash_version": HASH_VERSION,
            "inputs": inputs(), "seeds": seeds,
            "groups": groups, "attackers": attackers, "criteria": criteria,
            "comparisons": stats.COMPARISONS, "exploratory_comparisons": stats.EXPLORATORY_COMPARISONS,
            "resamples": stats.RESAMPLES,
            "completeness": "no comparison is reported as a result unless every planned combination ran"}
    path.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
    return path


def load_protocol(path: Path) -> dict:
    protocol = json.loads(path.read_text(encoding="utf-8"))
    if protocol.get("hash_version") != HASH_VERSION:
        raise SystemExit(f"{path.name}: frozen with an older, narrower code hash; reproduce it at the commit "
                         "recorded in its campaign.json, or freeze a new protocol")
    if protocol["code_sha256"] != code_hash():
        then, now = protocol["inputs"], inputs()
        changed = sorted(n for n in {*then, *now} if then.get(n) != now.get(n))
        raise SystemExit(f"{path.name}: changed since the protocol was frozen: {', '.join(changed)}")
    return {**protocol, "sha256": integrity.sha256(path)}


def entries(ledger: Path = LEDGER) -> list[dict]:
    return [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()] if ledger.is_file() else []


def chained(entry: dict) -> str:
    return hashlib.sha256(json.dumps({k: v for k, v in entry.items() if k != "hash"}, sort_keys=True).encode()).hexdigest()


def append(entry: dict, ledger: Path = LEDGER) -> dict:
    past = entries(ledger)
    entry = {**entry, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
             "previous": past[-1]["hash"] if past else ""}
    entry["hash"] = chained(entry)
    with ledger.open("a", encoding="utf-8") as out:
        out.write(json.dumps(entry) + "\n")
    return entry


def ledger_ok(ledger: Path = LEDGER) -> bool:
    previous = ""
    for entry in entries(ledger):
        if entry["previous"] != previous or entry["hash"] != chained(entry):
            return False
        previous = entry["hash"]
    return True


def release_holdout(protocol: Path | None, who_and_why: str, start: int, count: int, ledger: Path = LEDGER) -> dict:
    """Record a release before any holdout run. Refuses without a frozen protocol, clean tree or new seeds."""
    if not who_and_why or not protocol:
        raise SystemExit("holdout needs --protocol (frozen) and --release-holdout \"who and why\"")
    loaded, state = load_protocol(protocol), commit()
    if not state["clean"]:
        raise SystemExit("holdout runs need a clean, committed working tree")
    used = {s for e in entries(ledger) if e["event"] == "release" for s in range(e["start"], e["start"] + e["count"])}
    if used & set(range(start, start + count)):
        raise SystemExit("those holdout seeds have been released before")
    return append({"event": "release", "by_and_why": who_and_why, "start": start, "count": count,
                   "protocol": loaded["name"], "protocol_sha256": loaded["sha256"], "commit": state["commit"]}, ledger)


def manifest(folder: Path, extra: dict) -> dict:
    files = {str(p.relative_to(folder)): integrity.sha256(p) for p in sorted(folder.rglob("*"))
             if p.is_file() and p.name != "manifest.json"}
    body = {**extra, "files": files}
    (folder / "manifest.json").write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
    return body


def check(folder: Path) -> list[str]:
    body = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    problems = [f"missing or changed: {n}" for n, h in body["files"].items()
                if not (folder / n).is_file() or integrity.sha256(folder / n) != h]
    problems += [f"not in the manifest: {p.relative_to(folder)}" for p in folder.rglob("*")
                 if p.is_file() and p.name != "manifest.json" and str(p.relative_to(folder)) not in body["files"]]
    return problems


def export(run: Path, destination: Path) -> dict:
    """Copy the shareable part of a campaign, refusing anything that looks like a secret."""
    destination.mkdir(parents=True, exist_ok=False)
    for name in BUNDLE:
        if (run / name).is_file():
            text = (run / name).read_text(encoding="utf-8")
            if any(pattern.search(text) for pattern in SECRETS):
                shutil.rmtree(destination)
                raise SystemExit(f"{name} holds what looks like a secret; nothing exported")
            shutil.copyfile(run / name, destination / name)
    raw = {str(p.relative_to(run)): integrity.sha256(p) for p in sorted(run.glob("runs/*/*")) if p.is_file()}
    campaign = json.loads((run / "campaign.json").read_text(encoding="utf-8"))
    return manifest(destination, {"campaign_commit": campaign.get("repository"), "raw_files_kept_outside": raw,
                                  "complete": integrity.completeness(run)["complete"]})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    f = sub.add_parser("freeze")
    f.add_argument("name")
    f.add_argument("--seeds", type=int, required=True)
    f.add_argument("--groups", default="1,2,3,4,4b,4c,4bc")
    f.add_argument("--attackers", default="direct,enumerator,explorer,patient,rotator,token")
    f.add_argument("--criterion", action="append", default=[])
    e = sub.add_parser("export")
    e.add_argument("run", type=Path)
    e.add_argument("folder", type=Path)
    v = sub.add_parser("verify")
    v.add_argument("folder", type=Path)
    args = parser.parse_args()
    if args.command == "freeze":
        print(freeze(args.name, args.seeds, args.groups.split(","), args.attackers.split(","), args.criterion))
        return 0
    if args.command == "export":
        print(f"{len(export(args.run, args.folder)['files'])} files exported")
        return 0
    problems = check(args.folder) + ([] if ledger_ok() else ["the release ledger chain is broken"])
    print("\n".join(problems) or "evidence and ledger verified")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
