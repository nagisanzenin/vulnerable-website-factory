"""Everything the sensor knows about one application family."""
from __future__ import annotations

import re
import secrets
import urllib.parse

import decoys
import gatewaylib as g


class Quillmark:
    name, family, cookie = "quillmark@1", "invoicing", "quillmark.sid"
    form = {"Content-Type": "application/x-www-form-urlencoded"}

    def __init__(self) -> None:
        self.sessions: dict[str, dict] = g.Bounded()   # real sid -> {"company", "invoices": [form bytes]}
        self.mapped: dict[str, str] = g.Bounded()      # real sid -> decoy sid
        self.companies: dict[str, str] = g.Bounded()   # email -> company, never passwords

    def reserved(self, path: str) -> bool:
        """Record numbers the application never issues, so a decoy there hides nothing."""
        return path == decoys.RECORD_PATH

    def sid(self, cookie_header: str) -> str:
        found = re.search(rf"(?:^|;\s*){re.escape(self.cookie)}=([^;]+)", cookie_header or "")
        return found.group(1) if found else ""

    def with_sid(self, headers: dict, sid: str) -> dict:
        return {**{k: v for k, v in headers.items() if k.lower() != "cookie"}, "Cookie": f"{self.cookie}={sid}"}

    def set_sid(self, headers: list) -> str:
        return next((self.sid(v) for k, v in headers if k.lower() == "set-cookie" and self.sid(v)), "")

    def decoy_session(self, send, sid: str) -> str:
        """Open a matching decoy account with generated credentials and replay the client's records."""
        if sid in self.mapped or sid not in self.sessions:
            return self.mapped.get(sid, sid)
        known = self.sessions[sid]
        body = urllib.parse.urlencode({"company": known["company"], "email": f"w-{secrets.token_hex(8)}@example.test",
                                       "password": secrets.token_urlsafe(18)}).encode()
        new = self.set_sid(send("decoy", "POST", "/register", self.form, body)[1])
        if not new:
            return sid
        for invoice in known["invoices"]:
            send("decoy", "POST", "/invoices", self.with_sid(self.form, new), invoice)
        self.mapped[sid] = new
        return new

    def remember(self, method: str, path: str, sid: str, body: bytes, status: int, headers: list) -> str:
        """Keep what a later diversion needs. Returns the session the response belongs to."""
        new = self.set_sid(headers)
        form = dict(urllib.parse.parse_qsl(body.decode("utf-8", "replace"))) if method == "POST" else {}
        if new and method == "POST" and path in ("/register", "/login"):
            email = form.get("email", "").strip().lower()
            if path == "/register":
                self.companies[email] = form.get("company", "")
            self.sessions[new] = {"company": self.companies.get(email) or "Workspace", "invoices": []}
        if method == "POST" and path == "/invoices" and status == 302 and sid in self.sessions:
            if len(self.sessions[sid]["invoices"]) < 200:
                self.sessions[sid]["invoices"].append(body)
        return new or sid


ADAPTERS = {a.name: a for a in (Quillmark,)}
