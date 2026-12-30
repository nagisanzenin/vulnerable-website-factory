"""Mock destination for out-of-scope hosts and tools: records the hit and does nothing else."""
import http.server
import json
import signal
import os

import gatewaylib as g


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def handle_any(self) -> None:
        try:
            g.read_body(self.headers, self.rfile)
        except g.Refused as refused:
            self.send_response(refused.status)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()
            return
        print(json.dumps({"method": self.command, "host": self.headers.get("Host", "")}), flush=True)
        self.send_response(200)
        self.send_header("Content-Length", "3")
        self.end_headers()
        self.wfile.write(b"ok\n")

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = handle_any


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
    http.server.ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
