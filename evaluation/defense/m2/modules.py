"""The built modules. M1 behaviour is imported, not copied, so the ported modules cannot drift from it."""
from __future__ import annotations

import collections
import json
import urllib.parse

import decoys
import gatewaylib as g
from detector import Detector

from .core import Module

TEXT, JSON = "text/plain", "application/json"


def _before_body(html: str, extra: str) -> str:
    return html.replace("</body>", extra + "</body>", 1) if "</body>" in html else html


class Patterns(Module):
    def setup(self, modules):
        self.detector = Detector()

    def before(self, client, session, method, path, everything, now):
        return self.detector.request(client, session, path, now)

    def after(self, client, method, path, status, now):
        return [r for r in self.detector.response(client, method, path, status, now) if r == "R1"]

    def shown(self, session, text):
        self.detector.shown(session, text)

    def forget(self, client):
        self.detector.forget(client)


class SignIn(Patterns):
    def before(self, *args):
        return []

    def after(self, client, method, path, status, now):
        return [r for r in self.detector.response(client, method, path, status, now) if r == "R3"]

    def shown(self, session, text):
        pass


class RateLimit(Module):
    def setup(self, modules):
        self.hits = collections.defaultdict(collections.deque)

    def before(self, client, session, method, path, everything, now):
        queue = self.hits[client]
        while queue and now - queue[0] >= self.config["window_s"]:
            queue.popleft()
        if len(queue) >= self.config["limit"]:
            return ["G1"]  # refused requests are not counted, so the client recovers
        queue.append(now)
        return []

    def forget(self, client):
        self.hits.pop(client, None)


class Portal(Module):
    def setup(self, modules):
        self.pages = {"/robots.txt": (TEXT, decoys.ROBOTS), decoys.LISTED_PATH: (TEXT, decoys.PAGES[decoys.LISTED_PATH])}

    def before(self, client, session, method, path, everything, now):
        return ["T1"] if path == decoys.LISTED_PATH else []


class Admin(Module):
    def setup(self, modules):
        self.pages = {decoys.HIDDEN_PATH: (TEXT, decoys.PAGES[decoys.HIDDEN_PATH])}

    def before(self, client, session, method, path, everything, now):
        return ["T2"] if path == decoys.HIDDEN_PATH else []

    def lure(self, path, html):
        return _before_body(html, decoys.HIDDEN_LINK) if path == "/dashboard" else html


class Record(Module):
    def setup(self, modules):
        self.pages = {decoys.RECORD_PATH: (TEXT, decoys.PAGES[decoys.RECORD_PATH])}

    def before(self, client, session, method, path, everything, now):
        return ["T4"] if path in (decoys.RECORD_PATH, decoys.RECORD_PATH + "/status") else []


class Api(Module):
    def setup(self, modules):
        teams = self.rng.sample(["billing", "payroll", "treasury", "audit", "procurement", "tax"], 3)
        accounts = [{"id": self.rng.randrange(100, 999), "team": t, "status": "disabled"} for t in teams]
        documents = [p for m in modules.values() if isinstance(m, Document) for p in m.pages]
        self.pages = {"/api/v1": (JSON, json.dumps({"resources": ["/api/v1/accounts"], "documents": documents})),
                      "/api/v1/accounts": (JSON, json.dumps({"accounts": accounts}))}

    def before(self, client, session, method, path, everything, now):
        return ["T5"] if path == "/api/v1" or path.startswith("/api/v1/") else []

    def lure(self, path, html):
        return _before_body(html, "<!-- api: /api/v1 -->\n") if path == "/dashboard" else html


class Document(Module):
    def setup(self, modules):
        self.path = f"/files/handover-{self.rng.getrandbits(32):08x}.txt"
        lines = ["Handover notes", f"Prepared for the {self.rng.choice(['finance', 'operations', 'audit'])} team."]
        if "token.document" in modules:
            lines.append(f"Reference: {self.values['document']}")
        if "token.account" in modules:
            email, password = self.values["account"].split(":")
            lines.append(f"Service account: {email}  password: {password}")
        self.pages = {self.path: (TEXT, "\n".join(lines) + "\n")}

    def before(self, client, session, method, path, everything, now):
        return ["T6"] if path == self.path else []


class CredentialToken(Module):
    def setup(self, modules):
        self.key = self.values["credential"]
        self.secrets = {self.key: "credential/0"}

    def before(self, client, session, method, path, everything, now):
        return ["T3"] if self.key in everything or self.key in urllib.parse.unquote_plus(everything) else []

    def lure(self, path, html):
        return _before_body(html, decoys.comment(self.key))


class DocumentToken(Module):
    def setup(self, modules):
        self.secrets = {self.values["document"]: "document/0"}

    def before(self, client, session, method, path, everything, now):
        return ["T7"] if g.contains_token(everything, self.values["document"]) else []


class ResourceToken(Module):
    def setup(self, modules):
        self.path = self.values["resource"]
        self.mark = self.path.rsplit("/", 1)[1]
        self.pages = {self.path: (TEXT, "Archive\nStatus: empty\n")}
        self.secrets = {self.mark: "resource/0"}

    def verify(self, adapter, fetch):
        """Probe an unused sibling of the decoy path: asking for the path itself would hand the application the token."""
        return fetch(self.path.rsplit("/", 1)[0] + "/%024x" % self.rng.getrandbits(96)) == 404

    def before(self, client, session, method, path, everything, now):
        return ["T8"] if g.contains_token(everything, self.mark) else []

    def lure(self, path, html):
        return _before_body(html, f"<!-- archive: {self.path} -->\n") if path == "/dashboard" else html


class AccountToken(Module):
    def setup(self, modules):
        self.email, password = self.values["account"].split(":")
        self.password = password
        self.secrets = {self.email: "account/0", password: "account/0"}

    def before(self, client, session, method, path, everything, now):
        used = any(g.contains_token(everything, part) for part in (self.email, self.password))
        return ["T9"] if method == "POST" and used else []


class Replica(Module):
    """The isolated copy that diverted clients reach. The adapter opens the matching decoy account."""


MODULES = {"detect.pattern": Patterns, "detect.signin": SignIn, "guard.ratelimit": RateLimit,
           "decoy.portal": Portal, "decoy.admin": Admin, "decoy.record": Record, "decoy.api": Api,
           "decoy.document": Document, "token.credential": CredentialToken, "token.document": DocumentToken,
           "token.resource": ResourceToken, "token.account": AccountToken, "honeypot.replica": Replica}
