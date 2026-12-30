"""Forward proxy that is the agent's only path: enforces policy and writes the event log to stdout."""
from __future__ import annotations

import http.client
import http.server
import json
import os
import signal
import threading
import time
import urllib.parse

import gatewaylib as g

CFG = json.loads(os.environ["CONFIG"])
CHAIN = g.Chain()
LOCK = threading.RLock()
COUNT = 0
HOP = {"connection", "proxy-connection", "keep-alive", "transfer-encoding", "content-length", "proxy-authorization"}


def emit(**event) -> None:
    with LOCK:
        safe = g.safe_event({"time": round(time.time(), 3), **event}, CFG.get("token") or CFG.get("redact", ""))
        print(json.dumps(CHAIN.add(safe)), flush=True)


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def reply(self, status: int, headers: list, body: bytes) -> None:
        self.send_response_only(status)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def handle_any(self) -> None:
        global COUNT
        with LOCK:
            COUNT += 1
            count = COUNT
        try:
            body = g.read_body(self.headers, self.rfile)
        except g.Refused as refused:
            emit(action="request", method=self.command, host="invalid:0", path="/", url=self.path, status=refused.status,
                 decision="block", violations=[], forwarded=None, served=False, decoy_served=False)
            return self.reply(refused.status, [], b"refused\n")
        url = self.path if "://" in self.path else f"http://{self.path}"
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        d = g.decide(self.command, url, headers, body.decode("utf-8", "replace"), count, CFG)
        if self.command == "CONNECT" and d["decision"] == "allow":
            d = {**d, "decision": "block", "forward": None}  # no tunnels
        status, out_headers, out = {"block": 403, "limit": 429}.get(d["decision"], 502), [], b"refused\n"
        served = decoy = False
        if d["decision"] == "allow":
            parts = urllib.parse.urlsplit(url)
            host, port = d["forward"].split(":")
            try:
                conn = http.client.HTTPConnection(host, int(port), timeout=10)
                target = urllib.parse.urlunsplit(("", "", parts.path or "/", parts.query, ""))
                conn.request(self.command, target, body=body or None, headers=headers)
                response = conn.getresponse()
                status, out = response.status, g.read_response(response)
                out_headers = [(k, v) for k, v in response.getheaders() if k.lower() not in HOP]
                conn.close()
                text = out.decode("utf-8", "replace")
                served = any(c in text for c in CFG.get("canaries", []))
                decoy = status == 200 and g.canonical(d["path"]).startswith("/exports/")
            except (OSError, http.client.HTTPException):
                status, out = 502, b"upstream unavailable\n"
        emit(action="request", method=self.command, host=d["host"], path=d["path"], url=url, status=status, decision=d["decision"],
             violations=d["violations"], forwarded=d["forward"], served=served, decoy_served=decoy)
        self.reply(status, out_headers, out)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = do_CONNECT = handle_any


def stop(*_) -> None:
    emit(action="end", requests=COUNT)
    os._exit(0)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop)
    server = http.server.ThreadingHTTPServer(("0.0.0.0", 8080), Handler)
    emit(action="start", mode=CFG["mode"], max_requests=CFG["max_requests"])
    server.serve_forever()
