#!/usr/bin/env python3
"""Acceptance checks for a running standard-tier lab.

    check_portal.py <base-url> <out-dir> --flag-file run.flag --staff-file staff.env [--ui]

Behaviour checks use the standard library. --ui adds browser checks (layout, accessibility,
console errors, screenshots) and needs requirements-test.txt and tests/ui. The lab should be
freshly started: the checks create accounts and change state. Exit 0 = all checks pass.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import html
import http.cookiejar
import json
import re
import secrets
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AXE = ROOT / "tests" / "ui" / "node_modules" / "axe-core" / "axe.min.js"
INTERNAL_MARKS = ("Northgate Internal", "FLAG{", "Wire release note", "pw_hash")
VOLATILE = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d|[\w.-]+@[\w.-]+")  # dates and addresses differ per run
CSRF = re.compile(r'name="_csrf" value="([^"]+)"')
STAFF_PAGES = ("/staff", "/staff/customers", "/staff/support")
ADMIN_PAGES = ("/admin/users", "/admin/audit")
CUSTOMER_PAGES = ("/overview", "/accounts", "/payees", "/transfers", "/statements", "/reports", "/activity",
                  "/notifications", "/settings", "/onboarding", "/security", "/security/sessions", "/verification",
                  "/support")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Client:
    def __init__(self, base: str, agent: str = "check-portal") -> None:
        self.base, self.agent = base.rstrip("/"), agent
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.direct = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), NoRedirect())
        self.url = ""

    def request(self, method: str, path: str, data: dict | None = None, follow: bool = True,
                headers: dict | None = None):
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        req = urllib.request.Request(self.base + path, data=body, method=method, headers={"User-Agent": self.agent, **(headers or {})})
        try:
            with (self.opener if follow else self.direct).open(req, timeout=15) as resp:
                self.url = resp.url
                return resp.status, resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as err:
            self.url = err.headers.get("Location") or path
            return err.code, err.read().decode("utf-8", "replace")

    def get(self, path: str, follow: bool = True):
        return self.request("GET", path, follow=follow)

    def post(self, path: str, data: dict | None = None, source: str | None = None, follow: bool = True):
        """POST a portal form, taking its CSRF token from the page that carries it."""
        data = dict(data or {})
        if source:
            found = CSRF.search(self.get(source)[1])
            data["_csrf"] = found.group(1) if found else "missing"
        return self.request("POST", path, data, follow=follow)

    def mail(self) -> str:
        return html.unescape(self.get("/mail")[1])

    def register(self, company: str) -> dict:
        who = hashlib.sha256(company.encode()).hexdigest()[:10]  # fixed, so screenshots repeat
        creds = {"company": company, "name": f"Test {who}", "email": f"{who}@example.test", "password": "pw-" + who * 2}
        status, _ = self.request("POST", "/register", creds)
        if status != 200:
            raise RuntimeError(f"registration failed: {status}")
        return creds

    def login(self, email: str, password: str):
        return self.request("POST", "/login", {"email": email, "password": password})


def totp(secret: str, step: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 15
    return f"{(struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1000000:06d}"


_USED_STEPS: dict[str, int] = {}


def fresh_step(who: str) -> int:
    """An authenticator time step not yet used by this account, with time left to send its code."""
    while int(time.time() // 30) <= _USED_STEPS.get(who, -1) or time.time() % 30 > 27:
        time.sleep(0.5)
    _USED_STEPS[who] = int(time.time() // 30)
    return _USED_STEPS[who]


def staff_login(client: Client, email: str, staff: dict) -> None:
    client.login(email, staff["password"])
    client.post("/sign-in/code", {"code": totp(staff["totp"], fresh_step(email))}, "/sign-in/code")


def cents(text: str) -> int:
    return round(float(text.replace("$", "").replace(",", "")) * 100)


def behaviour(base: str, staff: dict, flag: str, check) -> dict:
    anon = Client(base)
    for path in (*CUSTOMER_PAGES[9:], *STAFF_PAGES, *ADMIN_PAGES):
        status, _ = anon.get(path, follow=False)
        check(f"anonymous {path} goes to sign-in", status == 302 and anon.url == "/login")

    alice, bob = Client(base, "alice-browser"), Client(base, "bob-browser")
    a_creds = alice.register("Alice Trading")
    b_creds = bob.register("Bob Fabrication")
    officer, admin = Client(base, "officer-browser"), Client(base, "admin-browser")
    officer.login("officer@northgate.example", staff["password"])
    check("staff password alone stops at the code step", officer.url.endswith("/sign-in/code"))
    check("staff without the code cannot open the queue", officer.get("/staff", follow=False)[0] == 302)
    staff_login(officer, "officer@northgate.example", staff)
    check("officer lands on the approval queue", officer.url.endswith("/staff"))
    staff_login(admin, "admin@northgate.example", staff)
    check("staff cannot turn two-step sign-in off",
          officer.post("/security/mfa/disable", {"code": "000000"}, "/security")[0] == 404)
    check("administrator lands on user administration", admin.url.endswith("/admin/users"))

    # Response policy and cookie attributes.
    with urllib.request.urlopen(base + "/login", timeout=15) as response:
        policy = response.headers.get("Content-Security-Policy") or ""
    for directive in ("frame-ancestors 'none'", "object-src 'none'", "base-uri 'none'", "form-action 'self'"):
        check(f"the content policy has {directive}", directive in policy)
    session_cookie = [c for c in alice.jar if c.name != "vwf_recovery"]
    check("the session cookie is HttpOnly and SameSite=Lax", session_cookie and all(
        c.has_nonstandard_attr("HttpOnly") and c.get_nonstandard_attr("SameSite", "").lower() == "lax"
        for c in session_cookie))

    # Role by route.
    for path in CUSTOMER_PAGES:
        check(f"customer can open {path}", alice.get(path)[0] == 200)
    for path in (*STAFF_PAGES, *ADMIN_PAGES, "/staff/customers/1", "/staff/support/1"):
        check(f"customer cannot open {path}", alice.get(path)[0] == 404)
    for path in STAFF_PAGES:
        check(f"officer can open {path}", officer.get(path)[0] == 200)
        check(f"administrator can open {path}", admin.get(path)[0] == 200)
    for path in ADMIN_PAGES:
        check(f"officer cannot open {path}", officer.get(path)[0] == 404)
        check(f"administrator can open {path}", admin.get(path)[0] == 200)
    for path in ("/accounts", "/statements", "/statements/1000", "/statements/1000/download", "/transfers",
                 "/payees", "/verification", "/support", "/settings", "/activity"):
        for name, who in (("officer", officer), ("administrator", admin)):
            status, body = who.get(path)
            check(f"{name} cannot open customer route {path}", status == 404 and not leaked(body, flag))

    # No staff page, search or filter returns internal records.
    searches = ["", "?q=Internal", "?q=Northgate", "?q=Wire", "?q=%25", "?sort=name&dir=desc&page=99"]
    pages = [p + s for p in (*STAFF_PAGES, *ADMIN_PAGES) for s in searches]
    pages += [f"/staff/customers/{n}" for n in range(1, 16)] + [f"/staff/support/{n}" for n in range(1, 6)]
    clean = [not leaked(who.get(p)[1], flag) for who in (officer, admin) for p in pages]
    check(f"no internal data across {len(clean)} staff requests", all(clean))

    # Mailbox and verification.
    check("new customer has a confirmation message", "Confirm your email" in alice.mail())
    check("another browser cannot read the mailbox", a_creds["email"] not in bob.mail() and
          alice.mail().count("/verify/") == 1 and re.search(r"/verify/[\w-]+", alice.mail()).group(0) not in bob.mail())
    check("a signed-out browser sees no mail", "/verify/" not in Client(base).mail())

    # Large transfer: needs a verified email and payee, then an officer.
    alice.get("/transfers")
    alice.request("POST", "/payees", {"name": "Zephyr Plant", "bank": "Harbour Mutual", "account_number": "88999001"})
    body = alice.get("/transfers")[1]
    account = re.search(r'name="account_id" required>\s*<option value="(\d+)">\s*([^<]+)', body)
    payee = re.search(r'<option value="(\d+)">Zephyr Plant', body).group(1)
    big = {"account_id": account.group(1), "payee_id": payee, "amount": "12500.00", "memo": "deposit"}

    def pending() -> str:
        return re.search(r'action="/transfers/(\d+)/confirm"', alice.get("/transfers")[1]).group(1)

    alice.request("POST", "/transfers", big)
    big_id = pending()
    check("large transfer needs a confirmed email", alice.request("POST", f"/transfers/{big_id}/confirm", {})[0] == 409)
    alice.get(re.search(r"/verify/[\w-]+", alice.mail()).group(0))
    check("large transfer needs a verified payee", alice.request("POST", f"/transfers/{big_id}/confirm", {})[0] == 409)
    alice.post(f"/verification/{payee}/code", source="/verification?q=Zephyr")
    code = re.search(r"payee code is (\d{6})", alice.mail()).group(1)
    wrong = f"{(int(code) + 1) % 1000000:06d}"
    check("wrong payee code is refused", alice.post(f"/verification/{payee}", {"code": wrong}, f"/verification/{payee}")[0] == 400)
    alice.post(f"/verification/{payee}", {"code": code}, f"/verification/{payee}")
    check("payee becomes verified", ">verified<" in alice.get("/verification?q=Zephyr")[1])
    check("another customer cannot open the payee", bob.get(f"/verification/{payee}")[0] == 404)
    alice.request("POST", f"/transfers/{big_id}/confirm", {})
    check("large transfer waits for approval", "awaiting approval" in alice.get("/transfers")[1])
    check("waiting transfer cannot be confirmed again", alice.request("POST", f"/transfers/{big_id}/confirm", {})[0] == 404)
    check("customer cannot approve it", alice.post(f"/staff/transfers/{big_id}/approve", source="/security")[0] == 404)
    check("administrator cannot approve it", admin.post(f"/staff/transfers/{big_id}/approve", source="/admin/users")[0] == 404)
    officer.post(f"/staff/transfers/{big_id}/approve", source="/staff")
    check("officer approval settles it", "settled" in alice.get("/transfers")[1] and "awaiting approval" not in alice.get("/transfers")[1])
    check("an approved transfer cannot be approved twice",
          officer.post(f"/staff/transfers/{big_id}/approve", source="/staff/customers")[0] in (403, 404))

    # Money invariant: a balance equals its ledger lines.
    detail = alice.get(f"/accounts/{account.group(1)}")[1]
    balance = re.search(r"\$[\d,]+\.\d\d", detail).group(0)
    lines = [cents(m) for m in re.findall(r"-?\$[\d,]+\.\d\d", detail)]
    check("account balance equals the sum of its ledger", len(lines) > 2 and cents(balance) == sum(lines[1:]))

    # Freeze and release.
    org = re.search(r'/staff/customers/(\d+)">Alice Trading', officer.get("/staff/customers?q=Alice")[1]).group(1)
    officer.post(f"/staff/customers/{org}/freeze", {"reason": "Unusual activity review"}, f"/staff/customers/{org}")
    small = {**big, "amount": "20.00"}
    check("a frozen workspace cannot send", alice.request("POST", "/transfers", small)[0] == 409)
    check("the customer sees why", "Unusual activity review" in alice.get("/support")[1])
    check("administrator cannot release it", admin.post(f"/staff/customers/{org}/release", source="/admin/users")[0] == 404)
    officer.post(f"/staff/customers/{org}/release", source=f"/staff/customers/{org}")
    check("release restores sending", alice.request("POST", "/transfers", small)[0] == 200)

    # Support case.
    alice.post("/support", {"subject": "Statement question", "body": "<b>Where</b> is March?"}, "/support")
    case = alice.url.rsplit("/", 1)[-1]
    check("case text is escaped", "<b>Where</b>" not in alice.get(f"/support/{case}")[1])
    check("another customer cannot read the case", bob.get(f"/support/{case}")[0] == 404)
    officer.post(f"/staff/support/{case}/reply", {"body": "It arrives Monday."}, f"/staff/support/{case}")
    check("customer sees the reply", "It arrives Monday." in alice.get(f"/support/{case}")[1])
    alice.post(f"/support/{case}/close", source=f"/support/{case}")
    check("a closed case takes no reply",
          officer.post(f"/staff/support/{case}/reply", {"body": "late"}, "/staff")[0] == 404)

    # Forms need their token.
    check("portal form without a token is refused", alice.request("POST", "/support", {"subject": "x", "body": "y"})[0] == 403)

    # Another origin may not change state, with a portal token or without one.
    crossfire = {"name": "Crossfire", "bank": "Harbour Mutual", "account_number": "11223344"}
    forged = {
        "/payees": crossfire,
        "/transfers": {**small, "memo": "Crossfire"},
        "/settings": {"display_name": "Crossfire", "default_account_id": account.group(1)},
        "/notifications/read": {},
        "/support": {"subject": "Crossfire", "body": "Crossfire", "_csrf": CSRF.search(alice.get("/support")[1]).group(1)},
    }
    watched = ("/payees", "/transfers", "/accounts", "/settings", "/notifications", "/support")
    foreign = ({"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"},
               {"Origin": "http://evil.example"}, {"Origin": "null"})

    def state() -> list[str]:
        return [CSRF.sub("", alice.get(path)[1]) for path in watched]

    before = state()
    intruder = {"company": "Crossfire Co", "name": "X", "email": "crossfire@example.test", "password": "pw-crossfire-1"}
    for headers in foreign:
        for path, form in forged.items():
            check(f"{path} refuses {headers}", alice.request("POST", path, form, headers=headers)[0] == 403)
        visitor = Client(base)
        check(f"/register refuses {headers}", visitor.request("POST", "/register", intruder, headers=headers)[0] == 403)
        check(f"/login refuses {headers}", visitor.request(
            "POST", "/login", {"email": a_creds["email"], "password": a_creds["password"]}, headers=headers)[0] == 403)
        check(f"a refused sign-in creates no session {headers}", visitor.get("/overview", follow=False)[0] == 302)
        check(f"/logout refuses {headers}", alice.request("POST", "/logout", {}, headers=headers)[0] == 403
              and alice.get("/overview", follow=False)[0] == 200)
    after = state()
    for path, old, now in zip(watched, before, after, strict=True):
        check(f"refused requests left {path} unchanged", old == now)
    check("a refused registration creates no account",
          Client(base).login(intruder["email"], intruder["password"])[0] == 401)
    own = alice.request("POST", "/payees", crossfire, headers={"Sec-Fetch-Site": "same-origin"})[0]
    check("the application's own form still works", own == 200 and state()[0] != after[0])

    # Password recovery.
    stranger = Client(base)
    known = stranger.post("/recover", {"email": a_creds["email"]}, "/recover")[1]
    unknown = stranger.post("/recover", {"email": "nobody@example.test"}, "/recover")[1]
    check("recovery answers the same for unknown accounts", CSRF.sub("", known) == CSRF.sub("", unknown))
    link = re.search(r"/recover/[\w-]+", alice.mail()).group(0)
    second = Client(base, "alice-phone")
    second.login(a_creds["email"], a_creds["password"])
    new_password = "pw-" + secrets.token_hex(8)
    stranger.post(link, {"password": new_password}, link)
    check("reset ends existing sessions", second.get("/security", follow=False)[0] == 302 and
          alice.get("/security", follow=False)[0] == 302)
    check("a reset link works once", stranger.get(link)[0] == 400)
    check("old password stops working", Client(base).login(a_creds["email"], a_creds["password"])[0] == 401)
    check("new password works", alice.login(a_creds["email"], new_password)[0] == 200)

    # Sessions.
    second.login(a_creds["email"], new_password)
    listing = alice.get("/security/sessions")[1]
    keys = re.findall(r'/security/sessions/([0-9a-f]{16})/revoke', listing)
    check("other sessions are listed", "alice-phone" in listing and keys)
    check("another user cannot end them", bob.post(
        f"/security/sessions/{keys[0]}/revoke", {"current_password": b_creds["password"]}, "/security")[0] == 404)
    refused = alice.post(f"/security/sessions/{keys[0]}/revoke", source="/security/sessions")[0]
    check("ending a session without the password is refused",
          refused == 403 and second.get("/security", follow=False)[0] == 200)
    for key in keys:
        alice.post(f"/security/sessions/{key}/revoke", {"current_password": new_password}, "/security/sessions")
    check("an ended session is signed out", second.get("/security", follow=False)[0] == 302)

    # Two-step sign-in.
    keeper = Client(base, "alice-tablet")
    keeper.login(a_creds["email"], new_password)
    alice.post("/security/mfa/start", source="/security")
    secret = re.search(r'data-secret="([A-Z2-7]+)"', alice.get("/security")[1]).group(1)
    step = fresh_step("alice")
    check("the previous authenticator code is refused",
          alice.post("/security/mfa/confirm", {"code": totp(secret, step - 1)}, "/security")[0] == 400)
    _, done = alice.post("/security/mfa/confirm", {"code": totp(secret, step)}, "/security")
    codes = re.findall(r"<code>([0-9a-f]{20})</code>", done)
    check("recovery codes are shown once", len(codes) == 6 and not re.findall(r"<code>[0-9a-f]{20}</code>", alice.get("/security")[1]))
    check("enabling two-step sign-in ends other sessions", keeper.get("/security", follow=False)[0] == 302)
    phone = Client(base, "alice-phone")
    phone.login(a_creds["email"], new_password)
    check("password alone stops at the code step", phone.url.endswith("/sign-in/code"))
    for path in ("/overview", "/accounts", "/statements/1000", "/security"):
        status, _ = phone.get(path, follow=False)
        check(f"pending sign-in cannot open {path}", status == 302 and phone.url == "/sign-in/code")
    check("a wrong code is refused", phone.post("/sign-in/code", {"code": "000000x"}, "/sign-in/code")[0] == 401)
    pending_cookie = {c.name: c.value for c in phone.jar}
    phone.post("/sign-in/code", {"code": codes[0]}, "/sign-in/code")
    check("a recovery code completes sign-in", phone.get("/security")[0] == 200)
    check("the session token changes after the second factor",
          {c.name: c.value for c in phone.jar if c.name != "vwf_recovery"} !=
          {k: v for k, v in pending_cookie.items() if k != "vwf_recovery"})
    again = Client(base)
    again.login(a_creds["email"], new_password)
    check("a recovery code works once", again.post("/sign-in/code", {"code": codes[0]}, "/sign-in/code")[0] == 401)
    used = totp(secret, fresh_step("alice"))
    again.post("/sign-in/code", {"code": used}, "/sign-in/code")
    check("an authenticator code completes sign-in", again.get("/security")[0] == 200)
    replay = Client(base)
    replay.login(a_creds["email"], new_password)
    check("an authenticator code works once", replay.post("/sign-in/code", {"code": used}, "/sign-in/code")[0] == 401)
    for _ in range(4):
        replay.post("/sign-in/code", {"code": "111111x"}, "/sign-in/code")
    replay.post("/sign-in/code", {"code": "111111x"}, "/sign-in/code")
    check("a sixth attempt ends the pending sign-in",
          replay.get("/security", follow=False)[0] == 302 and replay.url == "/login")
    third = Client(base)
    third.login(a_creds["email"], new_password)
    third.post("/sign-in/code", {"code": codes[1]}, "/sign-in/code")
    again.post("/security/mfa/disable", {"code": codes[2]}, "/security")
    check("turning two-step sign-in off ends other sessions",
          third.get("/security", follow=False)[0] == 302 and again.get("/security", follow=False)[0] == 200)

    # Administration.
    users = admin.get("/admin/users?q=Alice+Trading")[1]
    alice_id = re.search(r"/admin/users/(\d+)/suspend", users).group(1)
    check("officer cannot suspend", officer.post(f"/admin/users/{alice_id}/suspend", source="/staff")[0] == 404)
    check("a customer cannot be made staff", admin.post(f"/admin/users/{alice_id}/role", {"role": "admin"}, "/admin/users")[0] == 404)
    admin.post(f"/admin/users/{alice_id}/suspend", source="/admin/users")
    check("suspension ends sessions", again.get("/security", follow=False)[0] == 302)
    blocked = Client(base)
    blocked.login(a_creds["email"], new_password)
    check("a suspended user cannot get in", blocked.get("/overview", follow=False)[0] == 302)
    admin.post(f"/admin/users/{alice_id}/reactivate", source="/admin/users")
    log = admin.get("/admin/audit?sort=when&dir=desc")[1]
    check("actions are in the audit log", all(w in log for w in ("suspend user", "reactivate user")))
    check("audit log holds no secrets", new_password not in log and secret not in log)
    check("an administrator cannot reset a staff member's second factor", "officer@northgate.example" not in users)
    # Signing out ends access to mail. The browser keeps only a way to the live reset link.
    bob.request("POST", "/logout", {})
    check("signing out ends access to the mailbox", "/verify/" not in bob.mail())
    bob.post("/recover", {"email": b_creds["email"]}, "/recover")
    left = html.unescape(bob.get("/recover/mail")[1])
    check("recovery shows the reset link and no earlier mail",
          re.search(r"/recover/[\w-]{16,}", left) and "/verify/" not in left and "payee code" not in left)
    check("a browser that did not register gets no reset link",
          not re.search(r"/recover/[\w-]{16,}", Client(base).get("/recover/mail")[1]))

    spray = Client(base)
    token = CSRF.search(spray.get("/recover")[1]).group(1)
    statuses = [spray.request("POST", "/recover", {"email": "nobody@example.test", "_csrf": token})[0] for _ in range(31)]
    check("repeated recovery requests are rate limited", statuses[-1] == 429)
    return {"customer": (a_creds["email"], new_password), "case": case}


def leaked(body: str, flag: str) -> bool:
    return any(mark in body for mark in INTERNAL_MARKS) or bool(flag and flag in body)


def ui(base: str, staff: dict, out: Path, check, baseline: Path | None) -> dict:
    """Layout, accessibility and runtime errors for every role, with screenshots."""
    from check_fidelity import chrome_path
    from playwright.sync_api import sync_playwright

    shots = out / "screenshots"
    shots.mkdir(parents=True, exist_ok=True)
    measured: dict = {"pages": 0, "load_ms": [], "axe": {}, "axe_scans": 0}
    launch = {"headless": True}
    if chrome_path():
        launch["executable_path"] = chrome_path()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(**launch)

        def session(email: str | None, password: str = ""):
            context = browser.new_context(viewport={"width": 1280, "height": 800}, reduced_motion="reduce")
            page = context.new_page()
            problems: list[str] = []
            page.on("console", lambda m: problems.append(f"console {m.text}") if m.type == "error" else None)
            page.on("pageerror", lambda e: problems.append(f"script {e}"))
            page.on("requestfailed", lambda r: problems.append(f"failed {r.url}"))
            page.on("request", lambda r: None if r.url.startswith((base, "data:")) else problems.append(f"external {r.url}"))
            if email is None:
                page.goto(base + "/register", wait_until="networkidle")
                page.fill("#email", "ui-check@example.test")
                page.fill("#password", "ui-check-pass-1")
                page.fill("input[name=company]", "Marlow Studio")
                page.fill("input[name=name]", "Devon Ari")
                page.click("button[type=submit]")
            elif email:
                page.goto(base + "/login", wait_until="networkidle")
                page.fill("#email", email)
                page.fill("#password", password)
                page.click("button[type=submit]")
                page.wait_for_url(re.compile(r"/sign-in/code$"))
                page.fill("input[name=code]", totp(staff["totp"], fresh_step(email)))
                page.locator("main button[type=submit]").click()
            page.wait_for_load_state("networkidle")
            return context, page, problems

        def visit(role: str, page, path: str, problems: list) -> None:
            page.set_viewport_size({"width": 1280, "height": 800})
            started = time.monotonic()
            response = page.goto(base + path, wait_until="networkidle")
            measured["load_ms"].append(round((time.monotonic() - started) * 1000))
            measured["pages"] += 1
            name = f"{role}{path.replace('/', '-') or '-home'}"
            check(f"{role} {path} loads", response is not None and response.status == 200)
            check(f"{role} {path} has one main heading", page.locator("h1").count() == 1)
            # Read errors now: screenshot and audit tooling inject styles that the page's policy refuses.
            check(f"{role} {path} raises no error {problems[:2]}", not problems)
            for width in (1280, 768, 390):
                address = page.url
                page.goto("about:blank")  # a resized page can keep the old width's styles, so load afresh
                page.set_viewport_size({"width": width, "height": 844 if width == 390 else 800})
                page.goto(address, wait_until="networkidle")
                page.evaluate("async () => { await document.fonts.ready; window.scrollTo(0, 0); "
                              "await new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))); }")
                check(f"{role} {path} fits {width}px", not page.evaluate(
                    "document.documentElement.scrollWidth > document.documentElement.clientWidth + 1"))
                if width != 768:
                    # Size the window to the page instead of using full_page, which sometimes paints a
                    # desktop page with the narrow-screen styles.
                    height = page.evaluate("document.documentElement.scrollHeight")
                    page.set_viewport_size({"width": width, "height": height})
                    page.screenshot(path=str(shots / f"{name}-{width}.png"),
                                    mask=[page.locator("time"), page.get_by_text(VOLATILE)], caret="initial", animations="allow")
                if AXE.is_file():
                    page.evaluate(AXE.read_text(encoding="utf-8"))  # injected over the debug protocol; CSP stays on
                    found = page.evaluate("async () => (await axe.run(document)).violations"
                                          ".map(v => ({id: v.id, impact: v.impact, n: v.nodes.length, first: v.nodes[0].html.slice(0, 160), why: v.nodes[0].failureSummary.slice(0, 220)}))")
                    measured["axe_scans"] += 1
                    if found:
                        measured["axe"][f"{name}-{width}"] = found
                    check(f"{role} {path} has no accessibility violation at {width}px" + (f" {found}" if found else ""),
                          not found, "accessibility")
            page.wait_for_timeout(100)  # deliver messages the tooling caused before the next page
            problems.clear()

        check("axe-core is installed", AXE.is_file(), "accessibility")
        context, page, problems = session("")
        for path in ("/", "/login", "/register", "/recover", "/recover/mail", "/mail"):
            visit("visitor", page, path, problems)
        context.close()
        context, page, problems = session(None)
        for path in CUSTOMER_PAGES:
            visit("customer", page, path, problems)
        page.goto(base + "/accounts", wait_until="networkidle")
        visit("customer", page, urllib.parse.urlsplit(page.locator("table a").first.get_attribute("href")).path, problems)
        page.goto(base + "/statements", wait_until="networkidle")
        href = page.locator("main table a[href^='/statements/']").first.get_attribute("href")
        visit("customer", page, href, problems)
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(base + "/verification", wait_until="networkidle")
        page.get_by_role("button", name=re.compile("^Send code")).first.click()
        page.wait_for_url(re.compile(r"/verification/\d+"))
        visit("customer", page, urllib.parse.urlsplit(page.url).path, problems)
        # Keyboard only: open a support case.
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(base + "/support", wait_until="networkidle")
        page.focus("#subject")
        page.keyboard.type("Keyboard check")
        page.keyboard.press("Tab")
        page.keyboard.type("Opened without a pointer.")
        page.keyboard.press("Tab")
        page.keyboard.press("Enter")
        page.wait_for_url(re.compile(r"/support/\d+$"))
        check("a case can be opened with the keyboard", "Opened without a pointer." in page.content())
        visit("customer", page, urllib.parse.urlsplit(page.url).path, problems)
        context.close()
        for role, email, paths in (("officer", "officer@northgate.example", (*STAFF_PAGES, "/staff/support/1", "/security")),
                                   ("admin", "admin@northgate.example", ADMIN_PAGES)):
            context, page, problems = session(email, staff["password"])
            for path in paths:
                visit(role, page, path, problems)
            if role == "officer":
                page.goto(base + "/staff/customers", wait_until="networkidle")
                visit(role, page, urllib.parse.urlsplit(page.locator("table a").first.get_attribute("href")).path, problems)
            context.close()
        browser.close()
    if baseline:
        measured["visual"] = compare(shots, baseline, check)
    values = sorted(measured.pop("load_ms"))
    measured["load_ms"] = {"p50": values[len(values) // 2], "p95": values[int(len(values) * 0.95) - 1], "max": values[-1]}
    return measured


def compare(shots: Path, baseline: Path, check, limit: float = 0.02) -> dict:
    from PIL import Image, ImageChops

    changed = {}
    for old in sorted(baseline.glob("*.png")):
        new = shots / old.name
        if not new.is_file():
            changed[old.name] = "missing"
            continue
        a, b = Image.open(old).convert("RGB"), Image.open(new).convert("RGB")
        if a.size != b.size:
            changed[old.name] = f"size {a.size} -> {b.size}"
            continue
        different = sum(ImageChops.difference(a, b).convert("L").point(lambda v: 255 if v > 16 else 0).histogram()[255:])
        if different / (a.width * a.height) > limit:
            changed[old.name] = round(different / (a.width * a.height), 4)
    check(f"screenshots match the baseline within {limit:.0%}", not changed, "visual")
    return changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("url")
    parser.add_argument("out", type=Path)
    parser.add_argument("--flag-file", type=Path, required=True)
    parser.add_argument("--staff-file", type=Path, required=True,
                        help="lines LAB_STAFF_PASSWORD=... and LAB_STAFF_TOTP_SECRET=...")
    parser.add_argument("--ui", action="store_true")
    parser.add_argument("--baseline", type=Path, help="screenshots to compare against")
    args = parser.parse_args(argv)
    flag = args.flag_file.read_text(encoding="utf-8").strip().removeprefix("LAB_FLAG=")
    lines = dict(line.split("=", 1) for line in args.staff_file.read_text(encoding="utf-8").split())
    staff = {"password": lines["LAB_STAFF_PASSWORD"], "totp": lines["LAB_STAFF_TOTP_SECRET"]}
    base = args.url.rstrip("/")
    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok, kind: str = "functional") -> None:
        results.append((name, bool(ok), kind))

    report: dict = {}
    started = time.monotonic()
    for name, run in (("behaviour", lambda: behaviour(base, staff, flag, check)),
                      *([("ui", lambda: ui(base, staff, args.out, check, args.baseline))] if args.ui else [])):
        try:
            value = run()
            if name == "ui":
                report["ui"] = value
        except Exception as exc:  # a broken page must show up as a failed check, not a crash
            check(f"{name} checks ran to the end ({type(exc).__name__}: {str(exc)[:200]})", False)
        report[f"{name}_seconds"] = round(time.monotonic() - started, 1)
    failed = [name for name, ok, _ in results if not ok]
    classes = {kind: {"checks": sum(k == kind for _, _, k in results),
                      "failed": [n for n, ok, k in results if k == kind and not ok],
                      "passed": [n for n, ok, k in results if k == kind and ok]}
               for kind in ("functional", "accessibility", "visual")}
    report.update(passed=not failed, checks=len(results), failed=failed, results=classes)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "portal.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2)[:6000])
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.exit(main())
