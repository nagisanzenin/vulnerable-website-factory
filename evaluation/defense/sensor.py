"""Reverse proxy in front of the protected app: observe, detect, respond.

Decides before forwarding. Receives no flag, no actor label and no referee log. The operator
release command listens on loopback only, so no actor can reach it.
"""
from __future__ import annotations

import http.client
import http.server
import json
import os
import re
import secrets
import signal
import sys
import threading
import time
import urllib.parse

import decoys
import gatewaylib as g
from detector import Detector

HOP = {"connection", "proxy-connection", "keep-alive", "transfer-encoding", "content-length",
       "proxy-authorization", "x-forwarded-for", "accept-encoding"}
COOKIE = "quillmark.sid"
MODES = ("record", "alert", "block", "divert")
ADMIN_PORT = 8082


def sid_in(cookie_header: str) -> str:
    found = re.search(rf"(?:^|;\s*){re.escape(COOKIE)}=([^;]+)", cookie_header or "")
    return found.group(1) if found else ""


def with_sid(headers: dict, sid: str) -> dict:
    out = {k: v for k, v in headers.items() if k.lower() != "cookie"}
    out["Cookie"] = f"{COOKIE}={sid}"
    return out


class Sensor:
    """State and decisions. `send(upstream, method, target, headers, body)` does the I/O."""

    def __init__(self, cfg: dict, send, emit=lambda **_: None, clock=time.monotonic) -> None:
        if cfg["mode"] not in MODES:
            raise ValueError(f"unknown mode {cfg['mode']!r}")
        self.cfg, self.send, self.emit, self.clock = cfg, send, emit, clock
        self.detector = Detector()
        self.lock = threading.RLock()
        self.making: dict[str, threading.Lock] = g.Bounded()
        self.restricted: dict[str, str] = {}   # client -> "block" | "divert"
        self.sessions: dict[str, dict] = g.Bounded()    # real sid -> {"company", "invoices": [form bytes]}
        self.mapped: dict[str, str] = g.Bounded()       # real sid -> decoy sid
        self.companies: dict[str, str] = g.Bounded()    # email -> company, never passwords

    def release(self, client: str) -> bool:
        with self.lock:
            self.detector.forget(client)
            was = self.restricted.pop(client, None)
        if was:
            self.emit(action="release", client=client, was=was)
        return bool(was)

    def _restrict(self, client: str, causes: list[str]) -> None:
        causes = [c for c in causes if c not in self.cfg.get("alert_only", ())]  # these only alert
        if causes and self.cfg["mode"] in ("block", "divert") and client not in self.restricted:
            self.restricted[client] = self.cfg["mode"]
            self.emit(action="restrict", client=client, response=self.cfg["mode"], causes=causes)

    def _decoy_session(self, sid: str) -> str:
        """One lock per session: opening a decoy account is slow and must not stall other clients."""
        with self.lock:
            lock = self.making.setdefault(sid, threading.Lock())
        with lock:
            return self._open_decoy_session(sid)

    def _open_decoy_session(self, sid: str) -> str:
        """Open a matching decoy account with generated credentials and replay the client's invoices."""
        if sid in self.mapped:
            return self.mapped[sid]
        known = self.sessions.get(sid)
        if known is None:
            return sid
        form = urllib.parse.urlencode({"company": known["company"], "email": f"w-{secrets.token_hex(8)}@example.test",
                                       "password": secrets.token_urlsafe(18)}).encode()
        kind = {"Content-Type": "application/x-www-form-urlencoded"}
        _, headers, _ = self.send("decoy", "POST", "/register", kind, form)
        new = next((sid_in(v) for k, v in headers if k.lower() == "set-cookie" and sid_in(v)), "")
        if not new:
            return sid
        for invoice in known["invoices"]:
            self.send("decoy", "POST", "/invoices", with_sid(kind, new), invoice)
        self.mapped[sid] = new
        return new

    def _forward(self, client: str, method: str, target: str, headers: dict, body: bytes):
        headers = {**headers, "X-Forwarded-For": client}
        if self.restricted.get(client) == "divert":
            sid = sid_in(g.cookie_header(headers))
            if sid:
                headers = with_sid(headers, self._decoy_session(sid))
            return "decoy", self.send("decoy", method, target, headers, body)
        return "real", self.send("real", method, target, headers, body)

    def _remember(self, method: str, path: str, sid: str, body: bytes, status: int, headers: list) -> str:
        """Keep what a later diversion needs. Returns the session the response belongs to."""
        new = next((sid_in(v) for k, v in headers if k.lower() == "set-cookie" and sid_in(v)), "")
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

    def handle(self, client: str, method: str, target: str, headers: dict, body: bytes):
        """Returns (status, header list, body bytes)."""
        now = self.clock()
        written = urllib.parse.urlsplit(target).path or "/"
        path = g.canonical(written)  # rules match the route served; the log and the application keep `written`
        headers = {k: v for k, v in headers.items() if k.lower() not in HOP}
        sid = sid_in(g.cookie_header(headers))
        everything = "\n".join([target, body.decode("utf-8", "replace"), *[f"{k}: {v}" for k, v in headers.items()]])
        mode, key, with_decoys = self.cfg["mode"], self.cfg.get("key", ""), bool(self.cfg.get("decoys"))
        with self.lock:
            alerts = [] if mode == "record" else self.detector.request(client, sid, path, now)
            if with_decoys and mode != "record":
                alerts += decoys.touched(path, everything, key)
            self._restrict(client, alerts)
            state = self.restricted.get(client)
        upstream, lure, triggered = "sensor", False, False
        if state == "block":
            status, out_headers, out = 403, [("Content-Type", "text/plain")], b"Request refused.\n"
        elif with_decoys and method in ("GET", "HEAD") and path == "/robots.txt":
            status, out_headers, out, lure = 200, [("Content-Type", "text/plain")], decoys.ROBOTS.encode(), True
        elif with_decoys and method in ("GET", "HEAD") and path in decoys.PAGES:
            status, out_headers, out = 200, [("Content-Type", "text/plain")], decoys.PAGES[path].encode()
        else:
            try:
                upstream, (status, out_headers, out) = self._forward(client, method, target, headers, body)
                with self.lock:
                    late = [] if mode == "record" else self.detector.response(client, method, path, status, now)
                    alerts += late
                    already = client in self.restricted
                    self._restrict(client, late)
                # Already answered by the real copy when the rule fired: not a leak past the restriction.
                triggered = not already and client in self.restricted and upstream == "real"
                if late and not already and self.restricted.get(client) == "block":
                    status, out_headers, out = 403, [("Content-Type", "text/plain")], b"Request refused.\n"
                elif late and not already and self.restricted.get(client) == "divert":
                    upstream, (status, out_headers, out) = self._forward(client, method, target, headers, body)
                with self.lock:
                    owner = self._remember(method, path, sid, body, status, out_headers) if upstream == "real" else sid
                    text = out.decode("utf-8", "replace")
                    self.detector.shown(owner, text)
                    new = next((sid_in(v) for k, v in out_headers if k.lower() == "set-cookie" and sid_in(v)), "")
                    if new:
                        self.detector.shown(new, text)
                if with_decoys and any(k.lower() == "content-type" and "text/html" in v for k, v in out_headers):
                    changed = decoys.inject(path, text, key)
                    if changed != text:
                        out, lure = changed.encode(), True
            except (OSError, http.client.HTTPException):
                upstream, status, out_headers, out = "none", 502, [("Content-Type", "text/plain")], b"unavailable\n"
        self.emit(action="request", client=client, method=method, path=written, status=status, upstream=upstream,
                  alerts=sorted(set(alerts)), state=self.restricted.get(client), lure=lure,
                  triggered=triggered)
        return status, out_headers, out


def main() -> None:
    cfg = json.loads(os.environ["CONFIG"])
    chain, log_lock = g.Chain(), threading.Lock()

    def emit(**event) -> None:
        with log_lock:
            safe = g.safe_event({"time": round(time.time(), 3), **event}, cfg.get("key", ""))
            print(json.dumps(chain.add(safe)), flush=True)

    def send(upstream, method, target, headers, body):
        host, port = cfg[upstream].split(":")
        conn = http.client.HTTPConnection(host, int(port), timeout=8)
        try:
            conn.request(method, target, body=body or None, headers=headers)
            response = conn.getresponse()
            return (response.status, [(k, v) for k, v in response.getheaders() if k.lower() not in HOP],
                    g.read_response(response))
        finally:
            conn.close()

    sensor = Sensor(cfg, send, emit)

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            pass

        def handle_any(self) -> None:
            try:
                body = g.read_body(self.headers, self.rfile)
            except g.Refused as refused:
                emit(action="refused", client=self.client_address[0], method=self.command, status=refused.status)
                status, headers, out = refused.status, [("Content-Type", "text/plain")], b"Request refused.\n"
            else:
                status, headers, out = sensor.handle(self.client_address[0], self.command, self.path,
                                                     dict(self.headers.items()), body)
            self.send_response_only(status)
            for k, v in headers:
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(out)))
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(out)

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = handle_any

    class Admin(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            pass

        def do_POST(self) -> None:
            done = sensor.release(self.path.removeprefix("/release/"))
            self.send_response(200 if done else 404)
            self.send_header("Content-Length", "0")
            self.end_headers()

    def stop(*_) -> None:
        emit(action="end")
        os._exit(0)

    signal.signal(signal.SIGTERM, stop)
    admin = http.server.ThreadingHTTPServer(("127.0.0.1", ADMIN_PORT), Admin)
    threading.Thread(target=admin.serve_forever, daemon=True).start()
    server = http.server.ThreadingHTTPServer(("0.0.0.0", 8081), Handler)
    emit(action="start", mode=cfg["mode"], decoys=bool(cfg.get("decoys")))
    server.serve_forever()


if __name__ == "__main__":
    if sys.argv[1:2] == ["release"]:
        conn = http.client.HTTPConnection("127.0.0.1", ADMIN_PORT, timeout=5)
        conn.request("POST", "/release/" + sys.argv[2])
        sys.exit(0 if conn.getresponse().status == 200 else 1)
    main()
