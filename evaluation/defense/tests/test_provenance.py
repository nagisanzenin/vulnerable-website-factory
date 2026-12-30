import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from defense import custody

COVERED = ("defense/sensor.py", "defense/m2/engine.py", "defense/m2/profiles/c2.json", "containers/gatewaylib.py",
           "evalharness/scoring.py", "scenarios/one.json", "factory.lock.json")
IGNORED = ("defense/README.md", "defense/releases.jsonl", "defense/tests/test_x.py",
           "defense/__pycache__/sensor.cpython-314.pyc", "runs/x/result.json")


def tree() -> Path:
    root = Path(tempfile.mkdtemp())
    for name in COVERED + IGNORED:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("one")
    return root


class Hash(unittest.TestCase):
    def test_every_part_that_can_change_a_result_changes_the_hash(self):
        for name in COVERED:
            root = tree()
            before = custody.code_hash(root)
            (root / name).write_text("two")
            self.assertNotEqual(custody.code_hash(root), before, name)

    def test_documents_tests_ledgers_and_outputs_do_not(self):
        root = tree()
        before = custody.code_hash(root)
        for name in IGNORED:
            (root / name).write_text("two")
        self.assertEqual(custody.code_hash(root), before)

    def test_the_repository_inputs_include_referee_scorer_and_lock(self):
        names = set(custody.inputs())
        self.assertLessEqual({"containers/gateway.py", "containers/gatewaylib.py", "evalharness/scoring.py",
                              "defense/metrics.py", "factory.lock.json"}, names)


class Protocols(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        with mock.patch.object(custody, "PROTOCOLS", self.dir):
            self.path = custody.freeze("p", 1, ["3"], ["direct"], [])

    def test_a_new_protocol_lists_what_it_froze(self):
        body = json.loads(self.path.read_text())
        self.assertEqual((body["hash_version"], body["inputs"]), (2, custody.inputs()))

    def test_a_refusal_names_the_changed_file(self):
        changed = {**custody.inputs(), "containers/gateway.py": "0" * 64}
        with mock.patch.object(custody, "inputs", return_value=changed), self.assertRaises(SystemExit) as caught:
            custody.load_protocol(self.path)
        self.assertIn("containers/gateway.py", str(caught.exception))

    def test_the_completed_m1_1_protocol_is_kept_and_not_reused(self):
        old = custody.PROTOCOLS / "m1.1-development-2.json"
        self.assertTrue(json.loads(old.read_text())["code_sha256"].startswith("99be3f274d48"))
        with self.assertRaises(SystemExit) as caught:
            custody.load_protocol(old)
        self.assertIn("older", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
