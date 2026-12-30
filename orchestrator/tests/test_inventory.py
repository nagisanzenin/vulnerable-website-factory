"""The runner reports many artifacts cheaply, and the control plane never acts on a cut-off request."""
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from orch import console, db, registry, runner, runnerapi

class Temporary(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.store = db.Store(self.root / "data")


class Inventory(Temporary):
    def agent(self, count: int) -> runner.Agent:
        agent = runner.Agent.__new__(runner.Agent)
        agent.output, agent.hashes = self.root / "generated", {}
        agent.config = {"artifacts": {}}
        for number in range(count):
            folder = agent.output / f"z{count - number:04d}"  # the oldest has the highest name
            folder.mkdir(parents=True)
            (folder / "app.js").write_text(str(number))
            os.utime(folder, (1_000_000 + number, 1_000_000 + number))
        return agent

    def test_it_reports_the_newest_by_time_and_no_more_than_the_control_plane_keeps(self):
        found = self.agent(510).inventory()
        self.assertEqual(len(found), 500)
        self.assertIn("z0001", found)  # newest
        self.assertNotIn("z0510", found)  # oldest

    def test_an_unchanged_artifact_is_not_hashed_twice_and_a_changed_one_is(self):
        agent = self.agent(2)
        time.sleep(1.1)  # files written this instant are not cached
        first = agent.inventory()
        with mock.patch.object(registry, "tree_hash", wraps=registry.tree_hash) as hashed:
            self.assertEqual(agent.inventory(), first)
            self.assertEqual(hashed.call_count, 0)
            changed = agent.output / "z0001" / "app.js"
            stamp = changed.stat()
            changed.write_text("9")  # same size, and the modification time put back
            os.utime(changed, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            self.assertNotEqual(agent.inventory()["z0001"], first["z0001"])
            self.assertEqual(hashed.call_count, 1)

    def test_a_file_written_this_instant_is_hashed_again_next_time(self):
        agent = self.agent(1)
        agent.inventory()
        with mock.patch.object(registry, "tree_hash", wraps=registry.tree_hash) as hashed:
            agent.inventory()
            self.assertEqual(hashed.call_count, 1)



class Requests(Temporary):
    def post(self, data: bytes) -> int:
        server = console.serve(self.store, "127.0.0.1", 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        token = runnerapi.add_runner(self.store, "r1")
        request = urllib.request.Request(f"http://127.0.0.1:{server.server_address[1]}/runner/heartbeat", data=data,
                                         headers={"Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status
        except urllib.error.HTTPError as error:
            return error.code

    def test_a_runner_body_that_is_not_json_is_refused_with_a_reply(self):
        self.assertEqual(self.post(b"{not json"), 400)

    def test_an_oversized_runner_body_is_refused_not_cut_short(self):
        self.assertEqual(self.post(json.dumps({"inventory": {}, "stats": {}, "pad": "x" * 300_000}).encode()), 413)


if __name__ == "__main__":
    unittest.main()
