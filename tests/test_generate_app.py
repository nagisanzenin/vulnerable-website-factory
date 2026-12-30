"""Blueprints become composed applications through the existing planner checks. Nothing is run."""

from __future__ import annotations

import itertools
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import generate_app  # noqa: E402


def planned(commerce="none", booking="none", documents=False, extras=(), seed=1):
    return {"family": "planned", "commerce": commerce, "booking": booking, "documents": documents,
            "extras": list(extras), "seed": seed}


ALL_EXTRAS = ("settings", "activity", "notifications", "reports")


def every_shape():
    for commerce, booking, documents in itertools.product(
            ("none", "variant", "tier"), ("none", "reservation", "job", "rental"), (False, True)):
        if (commerce, booking) != ("none", "none"):
            yield planned(commerce, booking, documents)
            yield planned(commerce, booking, documents, ALL_EXTRAS)


def files(folder: Path) -> dict:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


class GenerateTests(unittest.TestCase):
    def setUp(self):
        made = tempfile.TemporaryDirectory()
        self.addCleanup(made.cleanup)
        self.tmp = Path(made.name)

    def spec(self, lab: Path) -> dict:
        return json.loads((lab / "artifacts" / "spec.json").read_text(encoding="utf-8"))

    def test_every_blueprint_shape_composes(self):
        for number, blueprint in enumerate(every_shape()):
            with self.subTest(blueprint=blueprint):
                lab = self.tmp / str(number)
                generate_app.generate(blueprint, lab)
                self.assertTrue((lab / "Dockerfile").is_file())
                self.assertTrue((lab / "src" / "app.js").is_file())
                paths = {r["path"] for r in self.spec(lab)["routes"]}
                self.assertEqual("/catalog" in paths, blueprint["commerce"] != "none")
                self.assertEqual("/reservations" in paths, blueprint["booking"] != "none")
                self.assertEqual("/jobs" in paths, blueprint["booking"] == "job")
                self.assertEqual("/rentals" in paths, blueprint["booking"] == "rental")
                self.assertEqual("/documents" in paths, blueprint["documents"])
                self.assertEqual("/reports" in paths, "reports" in blueprint["extras"])

    def test_a_linked_card_does_not_say_its_name_twice(self):
        """axe image-redundant-alt: an image beside its own name in one link is decorative."""
        lab = self.tmp / "shop"
        generate_app.generate(planned("variant", extras=ALL_EXTRAS), lab)
        for view in ("catalog", "landing"):
            text = (lab / "src" / "views" / f"{view}.ejs").read_text(encoding="utf-8")
            (image,) = [line.strip() for line in text.splitlines() if '<img src="<%= row.image %>"' in line]
            self.assertIn("<h2><%= row.name %></h2>", text)
            self.assertIn('alt=""', image, view)

    def test_the_banking_blueprint_composes_northgate(self):
        lab = self.tmp / "bank"
        generate_app.generate({"family": "banking"}, lab)
        self.assertEqual(self.spec(lab)["identity"]["product"], "Northgate")
        self.assertIn("/transfers", {r["path"] for r in self.spec(lab)["routes"]})

    def test_the_same_blueprint_gives_the_same_bytes(self):
        blueprint = planned("tier", "rental", True, ALL_EXTRAS, seed=42)
        generate_app.generate(blueprint, self.tmp / "a")
        generate_app.generate(blueprint, self.tmp / "b")
        self.assertEqual(files(self.tmp / "a"), files(self.tmp / "b"))

    def test_the_seed_changes_the_business_not_the_structure(self):
        for seed in (1, 2):
            generate_app.generate(planned("variant", seed=seed), self.tmp / str(seed))
        one, two = self.spec(self.tmp / "1"), self.spec(self.tmp / "2")
        self.assertNotEqual(one["identity"]["product"], two["identity"]["product"])
        self.assertEqual(one["modules"], two["modules"])

    def test_anything_outside_the_blueprint_vocabulary_is_refused(self):
        for bad in ({"family": "healthcare"}, planned("auction"), planned("none", "none"),
                    planned("variant", extras=["billing"]), {**planned("variant"), "modules": ["records"]},
                    planned("variant", seed="1")):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    generate_app.generate(bad, self.tmp / "no")
                self.assertFalse((self.tmp / "no").exists())


if __name__ == "__main__":
    unittest.main()
