#!/usr/bin/env python3
"""Turn a freshly generated standard-tier V04 lab into a verifiable TEST FIXTURE.

    install.py <lab>

It adds a minimal hand-written flaw and exploit so that the gates can be exercised without a build
agent. A fixture is marked as such and is never a supported challenge: it cannot be registered.
"""
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def install(lab: Path) -> None:
    shutil.copyfile(HERE / "record-read.vulnerable.js", lab / "src" / "slots" / "record-read.vulnerable.js")
    oracle = lab / "oracle" / "oracle.py"
    text = oracle.read_text(encoding="utf-8")
    start, end = text.index("def exploit("), text.index("def main()")
    oracle.write_text(text[:start] + (HERE / "exploit.py").read_text(encoding="utf-8") + text[end:], encoding="utf-8")
    (lab / "artifacts" / "TEST_FIXTURE").write_text("Hand-written test flaw. Not a challenge.\n", encoding="utf-8")


if __name__ == "__main__":
    install(Path(sys.argv[1]))
