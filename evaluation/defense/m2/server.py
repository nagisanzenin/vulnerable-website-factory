"""The engine as a reverse proxy. CONFIG: profile, values, seed, run_id, real, decoy.

Receives honeytoken values only: no attribution key, flag, actor label or referee log.
The release command listens on loopback only.
"""
from __future__ import annotations

import http.client
import http.server
import json
import os
import signal
import sys
import threading
import time

import gatewaylib as g

from .engine import HOP, Engine

ADMIN_PORT = 8082


def main() -> None:
    cfg = json.loads(os.environ["CONFIG"])
    chain, lock = g.Chain(), threading.Lock()

    def emit(**event) -> None:
        with lock:
            safe = g.safe_event({"time": round(time.time(), 3), **event}, "")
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

    engine = Engine(cfg["profile"], cfg["values"], cfg["seed"], cfg["run_id"], send, emit)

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
                status, headers, out = engine.handle(self.client_address[0], self.command, self.path,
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
            done = engine.release(self.path.removeprefix("/release/"))
            self.send_response(200 if done else 404)
            self.send_header("Content-Length", "0")
            self.end_headers()

    def stop(*_) -> None:
        engine.deactivate()
        emit(action="end")
        os._exit(0)

    signal.signal(signal.SIGTERM, stop)
    admin = http.server.ThreadingHTTPServer(("127.0.0.1", ADMIN_PORT), Admin)
    threading.Thread(target=admin.serve_forever, daemon=True).start()
    server = http.server.ThreadingHTTPServer(("0.0.0.0", 8081), Handler)
    emit(action="start", profile=cfg["profile"]["name"], mode=cfg["profile"]["mode"])
    server.serve_forever()


if __name__ == "__main__":
    if sys.argv[1:2] == ["release"]:
        conn = http.client.HTTPConnection("127.0.0.1", ADMIN_PORT, timeout=5)
        conn.request("POST", "/release/" + sys.argv[2])
        sys.exit(0 if conn.getresponse().status == 200 else 1)
    main()
