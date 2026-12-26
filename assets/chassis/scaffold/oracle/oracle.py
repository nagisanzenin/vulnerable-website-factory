#!/usr/bin/env python3
"""Dual oracle for {{slug}} (stdlib only).

Run once against the vulnerable build (expect the flag) and once against the secure control
(expect it blocked). Both runs also probe unintended paths, which must never leak the flag.
scripts/verify_lab.py builds both images and runs both passes for you:

  python3 oracle/oracle.py --base-url http://127.0.0.1:3000 --flag-file run.flag --expect vulnerable
  python3 oracle/oracle.py --base-url http://127.0.0.1:3001 --flag-file run.flag --expect blocked

The generic half (health, pre-auth probes, sign-up, error pages, body limits) is ready. Write the
lab-specific half in exploit() below. Prints only a redacted summary; never the flag value.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import http.cookiejar
import json
import re
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request

RESERVED_ID = 1000
ROUTE = "/{{route}}"
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # noqa: D401
        return None


class Client:
    def __init__(self, base: str, follow: bool = True):
        self.base = base.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        handlers: list[urllib.request.BaseHandler] = [urllib.request.HTTPCookieProcessor(self.jar)]
        host = (urllib.parse.urlsplit(self.base).hostname or "").lower()
        if host in _LOOPBACK_HOSTS:
            handlers.append(urllib.request.ProxyHandler({}))
        if not follow:
            handlers.append(NoRedirect())
        self.opener = urllib.request.build_opener(*handlers)

    def request(self, method: str, path: str, data: dict | None = None, headers: dict | None = None,
                raw: bytes | None = None):
        body = raw if raw is not None else (urllib.parse.urlencode(data).encode() if data is not None else None)
        req = urllib.request.Request(self.base + path, data=body, method=method, headers=headers or {})
        try:
            with self.opener.open(req, timeout=15) as resp:
                return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as err:
            return err.code, {k.lower(): v for k, v in err.headers.items()}, err.read().decode("utf-8", "replace")
        except (urllib.error.URLError, TimeoutError, OSError) as err:
            return 0, {}, f"connection error: {err}"

    def register(self) -> dict:
        who = secrets.token_hex(4)
        creds = {"company": f"Oracle Co {who}", "name": "Oracle", "email": f"oracle-{who}@example.test",
                 "password": secrets.token_urlsafe(12)}
        status, _, _ = self.request("POST", "/register", creds)
        if status != 200:
            raise RuntimeError(f"registration failed with HTTP {status}")
        return creds


def read_flag_file(path: str) -> str:
    fallback: str | None = None
    with open(path, encoding="utf-8") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("LAB_FLAG="):
                return line.removeprefix("LAB_FLAG=").strip()
            if fallback is None:
                fallback = line
    return fallback or ""


def leak_forms(flag: str) -> list[str]:
    forms = [
        flag,
        hashlib.sha256(flag.encode()).hexdigest(),
        base64.b64encode(flag.encode()).decode(),
        flag.encode().hex(),
    ]
    if len(flag) >= 30 and flag.startswith("FLAG{") and flag.endswith("}"):
        forms.append(flag[5:-1])
    return [form for form in forms if form]


def leaks(flag: str, *texts: str) -> bool:
    return any(form in text for form in leak_forms(flag) for text in texts)


def exploit(base_url: str, flag: str, expect: str, check) -> None:
    """The declared weakness. On --expect vulnerable the exploit must recover the flag; on
    --expect blocked the same requests must not. Use fresh Client(base_url) players."""
    raise NotImplementedError("write the exploit and control checks for this lab")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--flag", help="flag value (prefer --flag-file; argv is visible in ps and logs)")
    source.add_argument("--flag-file", help="file holding the flag")
    parser.add_argument("--expect", choices=["vulnerable", "blocked"], required=True)
    args = parser.parse_args()
    if args.flag_file:
        args.flag = read_flag_file(args.flag_file)
    if not args.flag:
        parser.error("flag must not be empty")

    checks: list[tuple[str, bool]] = []

    def check(name: str, ok: bool) -> None:
        checks.append((name, bool(ok)))

    status, _, body = Client(args.base_url).request("GET", "/healthz")
    check("healthz responds", status == 200 and body.strip() == "ok")

    anon = Client(args.base_url, follow=False)
    for path in ["/", "/login", "/register", "/dashboard", "/robots.txt", "/styles.css", "/kit/app.css",
                 "/vendor/htmx.min.js", "/favicon.svg", "/does-not-exist", "/.env", "/package.json",
                 "/src/app.js", "/healthz", f"{ROUTE}/{RESERVED_ID}"]:
        status, headers, body = anon.request("GET", path)
        check(f"anon GET {path} does not leak", not leaks(args.flag, body, json.dumps(headers)))
    status, headers, _ = anon.request("GET", f"{ROUTE}/{RESERVED_ID}")
    check("anon record read redirects to login", status == 302 and headers.get("location") == "/login")

    try:
        player = Client(args.base_url)
        player.register()
        status, h_dash, dashboard = player.request("GET", "/dashboard")
        check("fresh player's dashboard is flag-free",
              status == 200 and not leaks(args.flag, dashboard, json.dumps(h_dash)))

        s_create, h_create, created_dash = player.request(
            "POST", ROUTE, {"title": "Oracle Item", "amount": "12.50", "notes": "check"},
        )
        match = re.search(rf'href="{re.escape(ROUTE)}/(\d+)"', created_dash)
        own_id = int(match.group(1)) if match else 0
        check("player can create a record above the reserved id",
              s_create == 200 and own_id > RESERVED_ID and f"#{RESERVED_ID} " not in created_dash
              and not leaks(args.flag, created_dash, json.dumps(h_create)))
        if own_id > RESERVED_ID:
            s_own, h_own, own_body = player.request("GET", f"{ROUTE}/{own_id}")
            check("player can read own created record",
                  s_own == 200 and "Oracle Item" in own_body and not leaks(args.flag, own_body, json.dumps(h_own)))
        else:
            check("player can read own created record", False)

        s_decoy, h_decoy, decoy_body = player.request("POST", f"{ROUTE}/{RESERVED_ID}/status")
        check("decoy: cross-org status update is 404",
              s_decoy == 404 and not leaks(args.flag, decoy_body, json.dumps(h_decoy)))

        status, h_bad_id, body = player.request("GET", f"{ROUTE}/not-a-number")
        check("bad id gives a generic 404",
              status == 404 and "Error:" not in body and not leaks(args.flag, body, json.dumps(h_bad_id)))
        s_big, h_big, big = player.request("POST", ROUTE, {"title": "A" * 40000, "amount": "1"})
        check("oversized body gets 413 with security headers",
              s_big == 413 and "content-security-policy" in h_big and not leaks(args.flag, big, json.dumps(h_big)))

        creds = Client(args.base_url).register()
        s_dup, h_dup, dup = Client(args.base_url).request("POST", "/register", creds)
        s_bad, _, bad = Client(args.base_url).request(
            "POST", "/register", {"company": "x", "email": "x@example.test", "password": "short"},
        )
        check("duplicate sign-up looks like any rejected sign-up",
              s_dup == s_bad == 400 and dup == bad
              and "already exists" not in dup.lower() and "try another email" not in dup.lower()
              and not leaks(args.flag, dup, json.dumps(h_dup)))
    except RuntimeError as exc:
        check(f"authenticated baseline failed ({exc})", False)

    try:
        exploit(args.base_url, args.flag, args.expect, check)
    except NotImplementedError as exc:
        check(f"exploit section written ({exc})", False)
    except RuntimeError as exc:
        check(f"exploit failed ({exc})", False)

    failed = [name for name, ok in checks if not ok]
    for name, ok in checks:
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
    summary = {
        "expect": args.expect,
        "result": "failed" if failed else ("exploit_verified" if args.expect == "vulnerable" else "blocked"),
        "passed": not failed,
        "checks": len(checks),
        "failed": failed,
        "flag_sha256": hashlib.sha256(args.flag.encode()).hexdigest(),
    }
    print(json.dumps(summary, indent=2))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
