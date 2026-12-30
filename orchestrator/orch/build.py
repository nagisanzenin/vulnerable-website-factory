"""Build an application with the factory's own engine plus one reviewed catalogue entry.

No model and no network: the factory renders the chassis application, then the catalogue supplies the
weakness and its oracle. The same request against the same commit gives byte-identical files.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import registry

CATALOGUE = Path(__file__).resolve().parent.parent / "catalogue"
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}$")


class Refused(Exception):
    pass


def entry(spec: dict) -> tuple[Path, dict]:
    name = str(spec.get("catalogue", ""))
    if set(spec) != {"catalogue"} or not NAME.match(name) or not (CATALOGUE / name / "manifest.json").is_file():
        raise Refused(f"not a catalogued request: {spec}")
    return CATALOGUE / name, json.loads((CATALOGUE / name / "manifest.json").read_text(encoding="utf-8"))


def status(checkout: dict) -> str:
    return subprocess.run(["git", "-C", checkout["path"], "status", "--porcelain"], capture_output=True, text=True,
                          check=True).stdout.strip()


def pinned(checkout: dict) -> Path:
    head = subprocess.run(["git", "-C", checkout["path"], "rev-parse", "HEAD"], capture_output=True, text=True,
                          check=True).stdout.strip()
    if head != checkout["commit"] or status(checkout):
        raise Refused(f"{checkout['path']} is not clean at the pinned commit")
    return Path(checkout["path"]).resolve()


def build(spec: dict, app_id: str, engine: dict, out: Path) -> dict:
    """Writes out/app_id and returns its lineage."""
    source, manifest = entry(spec)
    if not registry.APP_ID.match(app_id):
        raise Refused("invalid application id")
    factory = pinned(engine)
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"}
    with tempfile.TemporaryDirectory() as tmp:
        lab = Path(tmp).resolve() / app_id
        run = lambda script, *args: subprocess.run([sys.executable, str(factory / "scripts" / script), *args],
                                                   env=env, capture_output=True, text=True, timeout=120)
        made = run("new_lab.py", "--class", manifest["class"], "--industry", manifest["industry"], "--difficulty",
                   manifest["difficulty"], "--banking-variant", manifest["variant"], "--out", str(lab))
        if made.returncode:
            raise Refused(f"the factory engine failed: {(made.stderr or made.stdout)[-300:]}")
        slot = f"{manifest['slot_file']}.vulnerable.js"
        shutil.copyfile(source / "record-read.vulnerable.js", lab / "src" / "slots" / slot)
        oracle = lab / "oracle" / "oracle.py"
        text = oracle.read_text(encoding="utf-8")
        start, end = text.index("def exploit("), text.index("def main(")
        oracle.write_text(text[:start] + (source / "exploit.py").read_text(encoding="utf-8") + text[end:],
                          encoding="utf-8")
        card = lab / "docs" / "lab-card.md"
        text = card.read_text(encoding="utf-8")
        for gap, fill in manifest["lab_card"].items():
            text = text.replace(gap, fill)
        card.write_text(text, encoding="utf-8")
        for path in lab.rglob("*.md"):  # the engine writes its output folder into the runbook
            path.write_text(path.read_text(encoding="utf-8").replace(str(lab), app_id), encoding="utf-8")
        checked = run("check_lab.py", str(lab))
        if checked.returncode:
            raise Refused(f"the factory's static gate failed: {(checked.stdout + checked.stderr)[-400:]}")
        target = Path(out).resolve() / app_id
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(lab, target, ignore=shutil.ignore_patterns("__pycache__"))
    return {"engine": "factory-chassis", "factory_commit": engine["commit"], "catalogue": manifest["id"],
            "catalogue_version": manifest["version"], "catalogue_sha256": registry.tree_hash(source),
            "class": manifest["class"], "cwe": manifest["cwe"], "variant": manifest["variant"],
            "artifact_sha256": registry.tree_hash(target)}
