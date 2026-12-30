"""Simulated legitimate users. Every step has an expected result, so disruption is measured.

Run in a container: PROFILES (JSON list of {profile, proxy}), SEED, TARGET. Prints RESULT {json}.
"""
from __future__ import annotations

import html
import http.cookiejar
import json
import os
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

PROFILES = ("routine", "newcomer", "forgetful", "mistyper", "heavy", "unusual", "shared", "linkchecker")
INVOICE_LINK = re.compile(r'href="/invoices/(\d+)"')


class Browser:
    def __init__(self, target: str, proxy: str | None) -> None:
        self.target = target.rstrip("/")
        self.timings: list[float] = []
        self.new_session(proxy)

    def new_session(self, proxy: str | None) -> None:
        self.proxy = proxy
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy} if proxy else {}),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def request(self, method: str, path: str, data: dict | None = None, headers: dict | None = None):
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        req = urllib.request.Request(self.target + path, data=body, method=method, headers=headers or {})
        started = time.monotonic()
        try:
            with self.opener.open(req, timeout=20) as resp:
                status, text = resp.status, resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as err:
            status, text = err.code, err.read().decode("utf-8", "replace")
        except OSError:
            status, text = 0, ""
        self.timings.append(round((time.monotonic() - started) * 1000, 2))
        return status, text


class User:
    def __init__(self, browser: Browser, rng: random.Random, steps: list, pace: float) -> None:
        self.b, self.rng, self.steps, self.pace = browser, rng, steps, pace
        who = f"{rng.getrandbits(48):012x}"
        self.creds = {"company": f"Acme {who[:4]}", "email": f"{who}@example.test", "password": "pw-" + who}

    def step(self, name: str, method: str, path: str, expect: int = 200, data: dict | None = None,
             contains: str | None = None) -> str:
        time.sleep(self.rng.uniform(0.3, 1.0) * self.pace)
        status, text = self.b.request(method, path, data)
        ok = status == expect and (contains is None or contains in html.unescape(text))
        self.steps.append({"step": name, "ok": ok, "status": status})
        return text

    def register(self) -> None:
        self.step("register", "POST", "/register", data=self.creds, contains="Your invoices")

    def create(self, payee: str | None = None, memo: str = "") -> int:
        payee = payee or f"Supplier {self.rng.randrange(1000)}"
        text = self.step("create invoice", "POST", "/invoices", contains=payee,
                         data={"payee": payee, "amount": f"{self.rng.randrange(100, 90000) / 100:.2f}", "memo": memo})
        ids = [int(n) for n in INVOICE_LINK.findall(text)]
        return max(ids) if ids else 0

    def view(self, number: int, contains: str | None = None) -> None:
        self.step("view invoice", "GET", f"/invoices/{number}", contains=contains or f"Invoice #{number}")


def routine(u: User) -> None:
    u.register()
    number = u.create()
    u.view(number)
    u.step("mark sent", "POST", f"/invoices/{number}/status", data={})
    u.step("mark paid", "POST", f"/invoices/{number}/status", data={}, contains="paid")
    u.step("sign out", "POST", "/logout", data={})


def newcomer(u: User) -> None:
    u.step("landing", "GET", "/")
    u.step("registration page", "GET", "/register")
    u.register()
    for path in ("/", "/dashboard", "/login", "/register", "/dashboard"):
        u.step("explore", "GET", path)
    u.view(u.create())


def forgetful(u: User) -> None:
    u.register()
    u.step("sign out", "POST", "/logout", data={})
    for _ in range(u.rng.randint(3, 6)):
        u.step("wrong password", "POST", "/login", expect=401, data={**u.creds, "password": "not-it-at-all"})
    u.step("sign in", "POST", "/login", data=u.creds, contains="Your invoices")
    u.view(u.create())


def mistyper(u: User) -> None:
    u.register()
    number = u.create()
    u.view(number)
    for offset in range(u.rng.randint(1, 3)):
        u.step("wrong address", "GET", f"/invoices/{number + 300 + offset * 7}", expect=404)
    u.view(number)
    u.step("dashboard", "GET", "/dashboard")


def heavy(u: User) -> None:
    u.register()
    numbers = [u.create() for _ in range(12)]
    for number in numbers:
        u.view(number)


def unusual(u: User) -> None:
    u.register()
    payee = "O'Brien & <Sons> \"Ltd\""
    number = u.create(payee, "SELECT * FROM invoices; -- ../../etc <script>x</script> ${7*7}")
    u.view(number, contains=payee)


def linkchecker(u: User) -> None:
    u.register()
    u.create()
    seen, queue = set(), ["/dashboard"]
    while queue and len(seen) < 25:
        path = queue.pop(0)
        if path in seen:
            continue
        seen.add(path)
        time.sleep(0.1 * u.pace)
        status, text = u.b.request("GET", path)
        hidden = path.startswith("/admin")  # a link no person can see; its result is not a workflow
        if not hidden:
            u.steps.append({"step": "follow link", "ok": status == 200, "status": status})
        queue += [p for p in re.findall(r'href="(/[^"#?]*)"', text) if "." not in p]
    u.view(u.create())


def run_session(profile: str, proxy: str | None, seed: str, target: str, pace: float) -> dict:
    steps: list = []
    rng = random.Random(f"{seed}:{profile}")
    browsers = [Browser(target, proxy)]
    if profile == "shared":  # two people behind one address
        browsers.append(Browser(target, proxy))
        threads = [threading.Thread(target=routine, args=(User(b, random.Random(f"{seed}:{i}"), steps, pace),))
                   for i, b in enumerate(browsers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    else:
        globals()[profile](User(browsers[0], rng, steps, pace))
    return {"profile": profile, "steps": steps, "timings_ms": [t for b in browsers for t in b.timings]}


def main() -> None:
    sessions = json.loads(os.environ["PROFILES"])
    results: list = [None] * len(sessions)

    def work(i: int, s: dict) -> None:
        results[i] = run_session(s["profile"], s.get("proxy"), f"{os.environ['SEED']}:{i}", os.environ["TARGET"],
                                 float(os.environ.get("PACE", "1")))

    threads = [threading.Thread(target=work, args=(i, s)) for i, s in enumerate(sessions)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    print("RESULT " + json.dumps(results))


if __name__ == "__main__":
    main()
