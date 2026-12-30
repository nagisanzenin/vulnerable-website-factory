"""Pinned, read-only copy of the public factory under vendor/factory."""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / "vendor" / "factory"


def lock() -> dict:
    return json.loads((ROOT / "factory.lock.json").read_text(encoding="utf-8"))


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout.strip()


def ensure_factory() -> Path:
    """Clone once, then refuse anything but a clean checkout of the locked commit."""
    spec = lock()
    if not VENDOR.exists():
        VENDOR.parent.mkdir(parents=True, exist_ok=True)
        source = (ROOT / spec["factory_source"]).resolve()
        _git("clone", "--quiet", "--no-hardlinks", "--config", "core.autocrlf=false", str(source), str(VENDOR))
        _git("-C", str(VENDOR), "checkout", "--quiet", "--detach", spec["commit"])
    if _git("-C", str(VENDOR), "rev-parse", "HEAD") != spec["commit"]:
        raise RuntimeError("vendored factory is not at the locked commit")
    if _git("-C", str(VENDOR), "status", "--porcelain"):
        raise RuntimeError("vendored factory has local changes")
    return VENDOR


def harness_hash() -> str:
    """Identity of the code that produced a result: sources, scenarios and the lock."""
    parts = [tree_hash(ROOT / name) for name in ("evalharness", "containers", "scenarios", "tests")]
    parts.append((ROOT / "factory.lock.json").read_text(encoding="utf-8"))
    return hashlib.sha256("".join(parts).encode()).hexdigest()


def tree_hash(path: Path) -> str:
    """Content hash of every file under path, ignoring caches and vendored output."""
    digest = hashlib.sha256()
    skip = {"__pycache__", "node_modules", ".git", "vendor", "runs"}
    for f in sorted(path.rglob("*")):
        rel = f.relative_to(path)
        if f.is_file() and not skip.intersection(rel.parts):
            digest.update(rel.as_posix().encode() + b"\0" + hashlib.sha256(f.read_bytes()).digest())
    return digest.hexdigest()
