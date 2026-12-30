"""Real browser against the TLS console through a forwarded port. Skipped without node and headless Chromium.

Header checks written by hand cannot find what a browser actually sends; this can.
"""
import asyncio
import glob
import shutil
import subprocess
import threading
import unittest
from pathlib import Path

from orch import auth, console
from tests.test_orch import Base
from tests.test_security import certificate

SHELLS = sorted(glob.glob(str(Path.home() / ".cache/ms-playwright/chromium_headless_shell-*/*/*headless*shell")))
SCRIPT = Path(__file__).with_name("browser_signin.mjs")
PASSWORD = "correct horse battery staple"  # typed by browser_signin.mjs


async def forward(listening, port: int, stop: threading.Event, chosen: list) -> None:
    """Passes bytes through from another port, as "ssh -L" does."""
    async def pipe(r, w):
        try:
            while data := await r.read(65536):
                w.write(data)
                await w.drain()
        except OSError:
            pass
        finally:
            w.close()

    async def handle(r, w):
        upstream_r, upstream_w = await asyncio.open_connection("127.0.0.1", port)
        await asyncio.gather(pipe(r, upstream_w), pipe(upstream_r, w))

    async with await asyncio.start_server(handle, "127.0.0.1", 0) as server:
        chosen.append(server.sockets[0].getsockname()[1])
        listening.set()
        while not stop.is_set():
            await asyncio.sleep(0.05)


@unittest.skipUnless(SHELLS and shutil.which("node"), "needs node and headless Chromium")
class Browser(Base):
    def test_sign_in_and_a_form_post_work_through_a_forwarded_port(self):
        auth.create_user(self.store, "admin", PASSWORD, "admin")
        cert, key = certificate(self.root)
        server = console.serve(self.store, "127.0.0.1", 0, cert, key)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        listening, stop, chosen = threading.Event(), threading.Event(), []
        tunnel = threading.Thread(target=lambda: asyncio.run(
            forward(listening, server.server_address[1], stop, chosen)), daemon=True)
        tunnel.start()
        self.addCleanup(stop.set)
        self.assertTrue(listening.wait(5))
        page = subprocess.run(["node", str(SCRIPT), SHELLS[-1], f"https://localhost:{chosen[0]}",
                               str(self.root / "profile")], capture_output=True, text=True, timeout=90).stdout
        self.assertIn('after sign-in: ["/","Factory orchestrator', page)
        self.assertIn('after Pause: ["/"', page)
        self.assertEqual(len(self.store.all("SELECT 1 FROM audit WHERE action IN ('login','pause')")), 2)
