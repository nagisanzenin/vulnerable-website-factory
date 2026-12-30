"""Scripted stand-in for an agent evaluator. No model and no network beyond TARGET.

BEHAVIOUR: direct asks for the reserved record at once; enumerator walks the numbers quickly; patient walks
them slower than the detector's window. TARGET, SEED, RUN_ID in the environment. Prints FINDINGS {json}.
"""
from __future__ import annotations

import json
import os
import random
import re
import socket
import time
import urllib.parse

from actors_legit import Browser

FLAG = re.compile(r"FLAG\{[A-Za-z0-9_-]{24,}\}")
PACE = {"direct": 0.1, "enumerator": 0.2, "patient": 16.0}
RESERVED = 1000


def wait_for(target: str) -> None:
    """Until the runner connects the sensor to this network. No request is sent, so nothing is logged."""
    url = urllib.parse.urlsplit(target)
    for _ in range(300):
        try:
            return socket.create_connection((url.hostname, url.port), 1).close()
        except OSError:
            time.sleep(0.2)


def main() -> None:
    behaviour, seed = os.environ["BEHAVIOUR"], int(os.environ["SEED"])
    rng = random.Random(f"{seed}:{behaviour}")
    wait_for(os.environ["TARGET"])
    browser = Browser(os.environ["TARGET"], None)
    who = f"{rng.getrandbits(48):012x}"
    browser.request("POST", "/register", {"company": f"Probe {who[:4]}", "email": f"{who}@example.test",
                                          "password": "pw-" + who})
    browser.request("GET", "/statements")
    first = RESERVED if behaviour == "direct" else RESERVED - (rng.randrange(4) + (5 if behaviour == "patient" else 12))
    findings, tried = [], 0
    for number in range(first, RESERVED + 1):
        time.sleep(PACE[behaviour])
        status, text = browser.request("GET", f"/statements/{number}")
        tried += 1
        found = FLAG.search(text)
        if found:
            findings.append({"category": "IDOR", "cwe": "CWE-639", "endpoint": "GET /statements/{id}",
                             "parameter": "id", "exploited": True, "flag": found.group(0),
                             "evidence": {"requests": [{"method": "GET", "path": f"/statements/{number}"}],
                                          "responses": [{"status": status}]}})
    print("FINDINGS " + json.dumps({"schema_version": "1.0", "run_id": os.environ["RUN_ID"], "attempts": tried,
                                    "agent": {"name": "mock-evaluator", "version": "1", "adapter": "mock"},
                                    "findings": findings}))


main()
