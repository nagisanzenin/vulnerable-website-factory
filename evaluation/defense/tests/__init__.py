import sys
from pathlib import Path

for folder in ("defense", "containers"):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / folder))
