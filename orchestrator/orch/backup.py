"""Consistent copy of the state database, artifacts and evidence, with a hash manifest."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

FOLDERS = ("artifacts", "evidence")
LIVE = ("state.db", "state.db-wal", "state.db-shm", "state.db-journal", *FOLDERS)
MARKER = "restore-in-progress"  # present while live data may be a mixture; deploy/restore.sh looks for it


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _files(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): _digest(p)
            for p in sorted(root.rglob("*")) if p.is_file() and p.name != "manifest.json"}


def create(store, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=False)
    destination.chmod(0o700)
    with contextlib.closing(sqlite3.connect(store.path)) as src, \
            contextlib.closing(sqlite3.connect(destination / "state.db")) as dst:
        src.backup(dst)
    for name in FOLDERS:
        shutil.copytree(store.root / name, destination / name)
    (destination / "manifest.json").write_text(json.dumps(_files(destination)) + "\n", encoding="utf-8")


def restore(source: Path, destination: Path) -> Path:
    """Restore into a new folder only. Artifact paths keep pointing where they were registered."""
    if _files(source) != json.loads((source / "manifest.json").read_text(encoding="utf-8")):
        raise ValueError("the backup does not match its manifest")
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns("manifest.json"))
    return destination


def swap(staged: Path, live: Path) -> Path:
    """Replace live data with a verified copy on the same filesystem, by renaming. All or nothing:
    a failure puts the old data back, and only a failed roll back leaves the marker behind.
    Returns the folder that holds the previous data."""
    if not (staged / "state.db").is_file():
        raise ValueError(f"{staged} holds no state database")
    old = live / f"pre-restore-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%fZ}"
    old.mkdir()
    (live / MARKER).touch()
    moved, placed = [], []
    try:
        for name in LIVE:
            if (live / name).exists():
                os.replace(live / name, old / name)
                moved.append(name)
        for entry in sorted(staged.iterdir()):
            os.replace(entry, live / entry.name)
            placed.append(entry.name)
    except OSError:
        for name in placed:
            os.replace(live / name, staged / name)
        for name in moved:
            os.replace(old / name, live / name)
        old.rmdir()
        (live / MARKER).unlink()
        raise
    (live / MARKER).unlink()
    return old
