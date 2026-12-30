"""The M2 defense engine in front of the Northgate bank. Runs inside the sensor container.

The engine, rules and decoys are the pinned evaluation repository's, imported unchanged. This file only
tells them what a banking application looks like.
"""
from __future__ import annotations

import re

import decoys
from detector import Detector
from m2 import adapter, core, modules, server

PORTED = ("detect.pattern", "detect.signin", "guard.ratelimit", "decoy.portal", "decoy.admin", "decoy.record")
RECORD = re.compile(r"^/statements/(\d+)(?:/download)?$")
LINK = re.compile(r'href="/statements/(\d+)"')


class Northgate(adapter.Quillmark):
    name, family, cookie = "northgate@1", "banking", "northgate.sid"

    def remember(self, method, path, sid, body, status, headers):
        return self.set_sid(headers) or sid  # diversion to a honeypot is not ported to banking


class BankDetector(Detector):
    def shown(self, session, body):
        if session:
            self.linked[session].update(int(n) for n in LINK.findall(body))

    def request(self, client, session, path, now):
        found = RECORD.match(path)
        if not found or int(found.group(1)) in self.linked.get(session, ()):
            return []
        number = int(found.group(1))
        return ["R2"] if self._count("R2", client, now, number) >= 3 else []

    def response(self, client, method, path, status, now):
        fired = []
        if status == 404 and path.startswith("/statements/") and self._count("R1", client, now, path) >= 5:
            fired.append("R1")
        if method == "POST" and path == "/login" and status == 401 and self._count("R3", client, now, None) >= 10:
            fired.append("R3")
        return fired


class Admin(modules.Admin):
    def lure(self, path, html):
        return super().lure("/dashboard" if path == "/overview" else path, html)


def install() -> None:
    adapter.ADAPTERS[Northgate.name] = Northgate
    modules.Detector = BankDetector
    modules.MODULES["decoy.admin"] = Admin
    decoys.RECORD_PATH = "/statements/999"  # never issued by the application
    decoys.PAGES = {**decoys.PAGES, decoys.RECORD_PATH: "Statement 999\nStatus: archived\nEntries: 0\n"}
    original = core.catalog

    def catalog():
        return {k: {**v, "families": [*v["families"], "banking"]} if k in PORTED else v
                for k, v in original().items()}

    core.catalog = catalog


if __name__ == "__main__":
    install()
    server.main()
