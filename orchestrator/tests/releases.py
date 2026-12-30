"""Run code from an earlier commit, exactly as released, in its own process."""
import io
import subprocess
import sys
import tarfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEPLOYED_CONTROL_PLANE = "a3ab37b"
DEPLOYED_RUNNER = "68e2c16"
CONTROL_PLANE_RELEASE = "9044fb9"  # what the bundle holds: the deployed release plus quality only


def checkout(ref: str, into: Path) -> Path:
    folder = into / ref
    if not folder.is_dir():
        done = subprocess.run(["git", "-C", str(ROOT), "archive", ref, "orch", "catalogue"], capture_output=True)
        if done.returncode:
            raise unittest.SkipTest(f"commit {ref} is not available here")
        folder.mkdir(parents=True)
        with tarfile.open(fileobj=io.BytesIO(done.stdout)) as tar:
            tar.extractall(folder, filter="data")
    return folder


def python(tree: Path, *args: str, **kwargs) -> subprocess.CompletedProcess:
    """`cwd` is first on the path for -m and -c, so the tree's own `orch` is the one imported."""
    return subprocess.run([sys.executable, *args], cwd=tree, env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(tree),
                          "PYTHONDONTWRITEBYTECODE": "1"}, capture_output=True, text=True, timeout=90, **kwargs)
