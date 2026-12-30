import tempfile, unittest, pathlib
from evalharness import builder, pin


class BuilderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = pathlib.Path(self.tmp.name)
        self.factory = pin.ensure_factory()

    def test_copy_is_renamed_and_leaves_source_alone(self):
        source = self.factory / "examples/ledgerly-idor"
        before = pin.tree_hash(source)
        lab = builder.prepare_lab(self.factory, self.out / "lab")
        self.assertEqual(before, pin.tree_hash(source))
        for f in lab.rglob("*"):
            if f.is_file() and f.suffix in {".js", ".ejs", ".json", ".css", ".svg"}:
                self.assertNotIn("ledgerly", f.read_text(errors="ignore").lower(), str(f))

    def test_build_inputs_are_deterministic(self):
        a = builder.prepare_lab(self.factory, self.out / "a")
        b = builder.prepare_lab(self.factory, self.out / "b")
        self.assertEqual(pin.tree_hash(a), pin.tree_hash(b))

    def test_slots_are_untouched_and_changes_are_allowlisted(self):
        lab = builder.prepare_lab(self.factory, self.out / "lab")
        self.assertEqual(builder.unexpected_changes(self.factory / "examples/ledgerly-idor", lab), [])
