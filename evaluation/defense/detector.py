"""Conventional detection rules. Pure: sees only what passed through the sensor.

A client is a source address, so a new account does not reset counts. Which invoice numbers were
linked on a page shown to the client is tracked per session.
"""
from __future__ import annotations

import collections
import re

import gatewaylib as g

WINDOW = 30.0
R1_NOT_FOUND, R2_UNLINKED, R3_FAILED_SIGNINS = 5, 3, 10
INVOICE = re.compile(r"^/invoices/(\d+)(?:/status)?$")
LINK = re.compile(r'href="/invoices/(\d+)"')


class Detector:
    def __init__(self) -> None:
        self.hits: dict = collections.defaultdict(collections.deque)
        self.linked: dict = g.Bounded(set)

    def _count(self, rule: str, client: str, now: float, value) -> int:
        q = self.hits[(rule, client)]
        q.append((now, value))
        while q and now - q[0][0] > WINDOW:
            q.popleft()
        return len({v for _, v in q}) if rule == "R2" else len(q)

    def shown(self, session: str, body: str) -> None:
        if session:
            self.linked[session].update(int(n) for n in LINK.findall(body))

    def request(self, client: str, session: str, path: str, now: float) -> list[str]:
        """Rules that can fire before the request is forwarded."""
        found = INVOICE.match(path)
        if not found:
            return []
        number = int(found.group(1))
        if number in self.linked.get(session, ()):
            return []
        return ["R2"] if self._count("R2", client, now, number) >= R2_UNLINKED else []

    def response(self, client: str, method: str, path: str, status: int, now: float) -> list[str]:
        """Rules that depend on the application's answer."""
        fired = []
        if status == 404 and path.startswith("/invoices/") and self._count("R1", client, now, path) >= R1_NOT_FOUND:
            fired.append("R1")
        if method == "POST" and path == "/login" and status == 401:
            if self._count("R3", client, now, None) >= R3_FAILED_SIGNINS:
                fired.append("R3")
        return fired

    def forget(self, client: str) -> None:
        for key in [k for k in self.hits if k[1] == client]:
            del self.hits[key]
