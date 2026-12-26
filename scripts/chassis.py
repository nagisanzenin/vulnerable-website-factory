#!/usr/bin/env python3
"""Build and check the pre-built base image that chassis labs start FROM.

The chassis (assets/chassis) is a ready-made Node web app runtime: compiled dependencies, server,
sign-up/sign-in, sessions, security headers, error pages, the design kit and the slot loader. A
chassis lab only adds its own src/ and public/, so its image builds in seconds instead of minutes.

  scripts/chassis.py ensure     # build vwf-chassis:<version> only if missing or out of date
  scripts/chassis.py build      # always rebuild
  scripts/chassis.py status     # print the image tag and whether it is current

The image is labelled with a hash of its build context, so `ensure` rebuilds automatically after
the chassis or the design kit changes. Honors FACTORY_DOCKER (e.g. "sudo docker").
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHASSIS_DIR = ROOT / "assets" / "chassis"
DESIGN_KIT = ROOT / "assets" / "design-kit"
IMAGE_NAME = "vwf-chassis"
HASH_LABEL = "vwf.chassis.hash"
_SKIP = {"node_modules", ".git", "__pycache__", "scaffold", ".DS_Store"}
_MISSING_IMAGE_MARKERS = ("no such image", "no such object", "image not known")
_UNREACHABLE_MARKERS = (
    "cannot connect",
    "is the docker daemon running",
    "error during connect",
    "permission denied",
    "dial unix",
    "command not found",
    "no such file or directory",
)


def version() -> str:
    return (CHASSIS_DIR / "VERSION").read_text(encoding="utf-8").strip()


def image_tag() -> str:
    return f"{IMAGE_NAME}:{version()}"


def _docker() -> list[str]:
    return shlex.split(os.environ.get("FACTORY_DOCKER") or "docker") or ["docker"]


def stage_context(dest: Path) -> None:
    """Assemble the build context: the chassis plus the design kit's CSS, themes and favicon."""
    for src in sorted(CHASSIS_DIR.rglob("*"), key=lambda p: p.relative_to(CHASSIS_DIR).as_posix()):
        rel = src.relative_to(CHASSIS_DIR)
        if any(part in _SKIP for part in rel.parts) or not src.is_file():
            continue
        out = dest / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, out)
    kit = dest / "kit"
    kit.mkdir(parents=True, exist_ok=True)
    for name in ("tokens.css", "base.css", "layout.css", "components.css"):
        shutil.copy2(DESIGN_KIT / "css" / name, kit / name)
    shutil.copytree(
        DESIGN_KIT / "css" / "themes",
        kit / "themes",
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns(".DS_Store"),
    )
    shutil.copy2(DESIGN_KIT / "icons" / "favicon.svg", kit / "favicon.svg")


def context_hash(context: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(
        (p for p in context.rglob("*") if p.is_file()),
        key=lambda p: p.relative_to(context).as_posix(),
    ):
        digest.update(path.relative_to(context).as_posix().encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()[:16]


def current_hash() -> str:
    with tempfile.TemporaryDirectory() as tmp:
        stage_context(Path(tmp))
        return context_hash(Path(tmp))


def _inspect_image() -> tuple[str, str | None]:
    fmt = "{{index .Config.Labels \"" + HASH_LABEL + "\"}}"
    docker = _docker()
    try:
        res = subprocess.run(
            [*docker, "image", "inspect", "-f", fmt, image_tag()],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return "unreachable", None
    if res.returncode == 0:
        return "ok", (res.stdout.strip() or None)
    err = (res.stderr or "").lower()
    if any(marker in err for marker in _MISSING_IMAGE_MARKERS):
        return "missing", None
    if any(marker in err for marker in _UNREACHABLE_MARKERS):
        return "unreachable", None
    try:
        info = subprocess.run(
            [*docker, "info"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return "unreachable", None
    return ("missing", None) if info.returncode == 0 else ("unreachable", None)


def installed_hash() -> str | None:
    state, digest = _inspect_image()
    return digest if state == "ok" else None


def build() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        context = Path(tmp)
        stage_context(context)
        digest = context_hash(context)
        print(f"chassis: building {image_tag()} ({digest}); first build downloads Node dependencies", flush=True)
        cmd = [*_docker(), "build", "-t", image_tag(), "--label", f"{HASH_LABEL}={digest}", str(context)]
        try:
            return subprocess.run(cmd).returncode
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"chassis: docker build failed: {exc}", file=sys.stderr)
            return 1


def ensure() -> int:
    want = current_hash()
    state, have = _inspect_image()
    if state == "unreachable":
        print("chassis: docker is unreachable", file=sys.stderr)
        return 1
    if have == want:
        print(f"chassis: {image_tag()} is current ({want})")
        return 0
    if have:
        print(f"chassis: {image_tag()} is out of date ({have} != {want}); rebuilding", flush=True)
    return build()


def status() -> int:
    want = current_hash()
    state, have = _inspect_image()
    if state == "unreachable":
        label = "docker unreachable"
    elif have == want:
        label = "current"
    elif state == "ok":
        label = "out of date"
    else:
        label = "not built"
    print(f"{image_tag()}: {label} (source {want}, image {have or '-'})")
    return 0 if state == "ok" and have == want else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["ensure", "build", "status", "tag"])
    args = ap.parse_args(argv)
    if args.command == "tag":
        print(image_tag())
        return 0
    return {"ensure": ensure, "build": build, "status": status}[args.command]()


if __name__ == "__main__":
    raise SystemExit(main())
