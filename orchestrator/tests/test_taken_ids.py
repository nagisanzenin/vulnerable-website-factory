"""The scheduler keeps going when one of today's ids is in use."""
import datetime as dt
import shutil
import tempfile
import unittest
from pathlib import Path

from orch import db, runnerapi, scheduler, workflow

NOON = dt.datetime(2026, 12, 30, 12)

class Temporary(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.store = db.Store(self.root / "data")


class TakenIds(Temporary):
    def test_an_id_someone_already_used_today_is_skipped(self):
        runnerapi.add_runner(self.store, "r1")
        workflow.start(self.store, "app-20261230-002", {"kind": "mock"}, "operator")
        scheduler.configure(self.store, enabled=True, daily_target=3, runner="r1")
        self.assertEqual(scheduler.tick(self.store, NOON), ["app-20261230-001", "app-20261230-003"])
        self.assertEqual(scheduler.tick(self.store, NOON), [])


if __name__ == "__main__":
    unittest.main()
