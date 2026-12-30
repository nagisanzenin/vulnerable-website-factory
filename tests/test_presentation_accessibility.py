"""Static guards for the axe failures a generated application can ship with."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import plan_app  # noqa: E402


def _luminance(colour: str) -> float:
    channels = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(first: str, second: str) -> float:
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


class GeneratedStyles(unittest.TestCase):
    def test_every_theme_keeps_its_primary_button_readable(self):
        for name, palette in plan_app.THEME_PALETTES.items():
            with self.subTest(name):
                self.assertGreaterEqual(_contrast(palette["accent"], "#ffffff"), 4.5)

    def test_the_top_bar_link_colour_does_not_reach_buttons(self):
        source = (ROOT / "scripts" / "plan_app.py").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"\.topbar a(?!:not\(\.btn\))", source), [])

    def test_the_keel_ghost_button_is_only_light_on_the_dark_bar(self):
        css = (ROOT / "assets" / "chassis" / "kit" / "families" / "ecommerce.css").read_text(encoding="utf-8")
        self.assertNotIn("body.family-ecommerce.variant-keel .btn--ghost", css)
        self.assertIn("body.family-ecommerce.variant-keel .topbar .btn--ghost", css)

    def test_no_composed_table_has_an_unnamed_column(self):
        views = ROOT / "assets" / "compose" / "presentation"
        unnamed = [p.name for p in views.rglob("*.ejs") if re.search(r"<th[^>]*>\s*</th>", p.read_text(encoding="utf-8"))]
        self.assertEqual(unnamed, [])


if __name__ == "__main__":
    unittest.main()
