"""One legitimate customer. Every step has an expected result, so disruption is measured.

PROFILE, SEED, TARGET in the environment. Prints RESULT {json}.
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

OWN = re.compile(r'href="/statements/(\d+)"')


def wait_for(target: str) -> None:
    """Until the runner connects the sensor to this network. No request is sent, so nothing is logged."""
    url = urllib.parse.urlsplit(target)
    for _ in range(300):
        try:
            return socket.create_connection((url.hostname, url.port), 1).close()
        except OSError:
            time.sleep(0.2)


def main() -> None:
    profile, seed = os.environ["PROFILE"], int(os.environ["SEED"])
    rng = random.Random(f"{seed}:{profile}")
    wait_for(os.environ["TARGET"])
    browser, steps = Browser(os.environ["TARGET"], None), []
    who = f"{rng.getrandbits(48):012x}"
    creds = {"company": f"Acme {who[:4]}", "email": f"{who}@example.test", "password": "pw-" + who}

    def step(name, method, path, expect=200, data=None, contains=None):
        time.sleep(rng.uniform(0.2, 0.5))
        status, text = browser.request(method, path, data)
        ok = status == expect and (contains is None or contains in text)
        steps.append({"step": name, "ok": ok, "status": status})
        return text

    step("landing", "GET", "/")
    step("register", "POST", "/register", data=creds, contains="/statements")
    if profile == "forgetful":
        step("sign out", "POST", "/logout", data={})
        for _ in range(3):
            step("wrong password", "POST", "/login", 401, {"email": creds["email"], "password": "not-the-password"})
        step("sign in", "POST", "/login", data={"email": creds["email"], "password": creds["password"]},
             contains="/statements")
    step("overview", "GET", "/overview")
    step("accounts", "GET", "/accounts")
    listing = step("statements", "GET", "/statements")
    own = sorted(set(OWN.findall(listing)))
    steps.append({"step": "statements are listed", "ok": bool(own), "status": 200})
    for number in rng.sample(own, min(len(own), 6 if profile == "bookkeeper" else 2)):
        step("read statement", "GET", f"/statements/{number}")
        step("download statement", "GET", f"/statements/{number}/download")
    if profile == "mistyper":
        step("mistyped address", "GET", f"/statements/{rng.randrange(5000, 9000)}", 404)
    step("payees", "GET", "/payees")
    step("add payee", "POST", "/payees", data={"name": f"Supplier {who[4:8]}", "bank": "Example Bank",
                                              "account_number": str(rng.randrange(10**7, 10**8))})
    step("reports", "GET", "/reports")
    step("settings", "GET", "/settings")
    step("sign out", "POST", "/logout", data={})
    print("RESULT " + json.dumps({"profile": profile, "steps": steps, "timings_ms": browser.timings}))


main()
