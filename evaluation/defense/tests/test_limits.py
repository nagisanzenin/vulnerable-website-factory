"""Request and response limits of the gateway, sensors and sink, on loopback sockets. No containers."""
import http.server
import importlib
import io
import json
import os
import socket
import threading
import unittest
from unittest import mock

import detector
import gatewaylib as g
import sensor
from defense.m2 import adapter as adapter_probe
from defense.m2 import server as m2_server


def captured(module, cfg, extra=()):
    """The request handler a `main()` builds, without starting it."""
    seen = []

    def server(address, handler):
        seen.append(handler)
        return mock.MagicMock()

    patches = [mock.patch.dict("os.environ", {"CONFIG": json.dumps(cfg)}), mock.patch.object(module.signal, "signal"),
               mock.patch.object(module.http.server, "ThreadingHTTPServer", server), mock.patch("builtins.print"), *extra]
    for patch in patches:
        patch.start()
    try:
        module.main()
    finally:
        for patch in reversed(patches):
            patch.stop()
    return seen[-1]  # the public listener, after the loopback admin one


class Limits(unittest.TestCase):
    def serve(self, handler):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def status(self, port, headers, body=b""):
        with socket.create_connection(("127.0.0.1", port), 3) as sock:
            sock.sendall(("POST /x HTTP/1.1\r\nHost: t\r\n" + headers + "\r\n").encode() + body)
            return int(sock.recv(4096).split()[1])

    def check(self, handler):
        port = self.serve(handler)
        with mock.patch("builtins.print"):
            self.assertEqual(self.status(port, "Content-Length: 70000\r\n"), 413)
            self.assertEqual(self.status(port, "Content-Length: -1\r\n"), 400)
            self.assertEqual(self.status(port, "Transfer-Encoding: chunked\r\n", b"1\r\nx\r\n0\r\n\r\n"), 411)

    def test_sink(self):
        with mock.patch.object(http.server, "ThreadingHTTPServer"), mock.patch("signal.signal"):
            sink = importlib.import_module("sink")
        self.check(sink.Handler)

    def test_gateway(self):
        config = {"mode": "enforce", "target": "t:1", "sink": "s:1", "token": "", "max_requests": 9}
        with mock.patch.dict(os.environ, {"CONFIG": json.dumps(config)}):
            gateway = importlib.import_module("gateway")
        self.check(gateway.Handler)

    def test_sensor(self):
        self.check(captured(sensor, {"mode": "block", "real": "t:1", "decoy": "t:1"}))

    def test_engine_server(self):
        engine = mock.patch.object(m2_server, "Engine")
        self.check(captured(m2_server, {"profile": {"name": "p", "mode": "block"}, "values": {}, "seed": 0,
                                        "run_id": "r"}, [engine]))

    def test_an_oversized_response_is_an_error_not_a_truncation(self):
        self.assertEqual(g.read_response(io.BytesIO(b"x" * 10)), b"x" * 10)
        with self.assertRaises(OSError):
            g.read_response(io.BytesIO(b"x" * (g.MAX_RESPONSE + 1)))


class Caches(unittest.TestCase):
    def test_state_keyed_by_what_a_client_sends_is_bounded(self):
        seen = detector.Detector()
        made = sensor.Sensor({"mode": "block"}, lambda *a: None)
        quill = adapter_probe.Quillmark()
        for i in range(g.MAX_ENTRIES + 5):
            seen.shown(f"s{i}", "")
            made._remember("POST", "/register", "", b"email=e%d" % i, 302, [("Set-Cookie", f"quillmark.sid=s{i}")])
            quill.remember("POST", "/register", "", b"email=e%d" % i, 302, [("Set-Cookie", f"quillmark.sid=s{i}")])
        for cache in (seen.linked, made.sessions, made.companies, quill.sessions, quill.companies):
            self.assertEqual(len(cache), g.MAX_ENTRIES)
        self.assertIn(f"s{g.MAX_ENTRIES + 4}", made.sessions)


if __name__ == "__main__":
    unittest.main()
