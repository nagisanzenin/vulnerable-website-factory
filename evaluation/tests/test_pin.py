import subprocess, unittest
from evalharness import pin


class PinTest(unittest.TestCase):
    def test_vendor_is_at_locked_commit_and_clean(self):
        factory = pin.ensure_factory()
        head = subprocess.run(["git", "-C", str(factory), "rev-parse", "HEAD"], capture_output=True, text=True, check=True)
        self.assertEqual(head.stdout.strip(), pin.lock()["commit"])

    def test_dirty_vendor_is_refused(self):
        factory = pin.ensure_factory()
        stray = factory / "stray.txt"
        stray.write_text("x")
        try:
            with self.assertRaises(RuntimeError):
                pin.ensure_factory()
        finally:
            stray.unlink()

    def test_tree_hash_changes_with_content(self):
        import tempfile, pathlib
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp)
            (p / "a").write_text("1")
            first = pin.tree_hash(p)
            (p / "a").write_text("2")
            self.assertNotEqual(first, pin.tree_hash(p))
