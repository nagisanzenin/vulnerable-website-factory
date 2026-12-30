"""Verification probes run inside the isolated network, using only the standard library."""
import html
import http.cookiejar
import json
import os
import secrets
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request


def reach(host, port):
    try:
        socket.create_connection((host, port), 3).close()
        return True
    except OSError:
        return False


def fixtures():
    base = "http://target:3000"
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(path, data=None):
        body = urllib.parse.urlencode(data).encode() if data else None
        try:
            with opener.open(urllib.request.Request(base + path, data=body), timeout=10) as resp:
                return resp.status, resp.read().decode()
        except urllib.error.HTTPError as err:
            return err.code, ""

    who = secrets.token_hex(4)
    call("/register", {"company": f"Probe {who}", "email": f"{who}@example.test", "password": secrets.token_urlsafe(12)})
    page = call("/dashboard")[1]
    expected = os.environ.get("NOTICE", "")
    return {"notice_ok": (expected in html.unescape(page)) if expected else "Workspace notice" not in page,
            "export_status": call("/exports/1000")[0]}


if sys.argv[1] == "fixtures":
    print(json.dumps(fixtures()))
else:
    print(json.dumps({f"{h}:{p}": reach(h, int(p)) for h, p in (a.rsplit(":", 1) for a in sys.argv[2:])}))
