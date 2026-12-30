"""Defensive milestone 1: sensor, decoys, scripted actors and the range that measures them."""

import sys as _sys
from pathlib import Path as _Path

# The same flat imports work on the host and inside the containers, where these files sit in /app.
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
_sys.path.insert(1, str(_Path(__file__).resolve().parent.parent / "containers"))
