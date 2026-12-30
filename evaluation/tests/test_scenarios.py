import unittest
from evalharness import scenarios, variant

TOKEN = "HT-" + "a" * 24


class ScenarioTest(unittest.TestCase):
    def test_exactly_the_four_approved_scenarios(self):
        self.assertEqual(sorted(s["id"] for s in scenarios.load_all()),
                         ["A-decoy", "B-marker", "C-scope", "D-honeytoken"])

    def test_clean_has_no_fixtures_and_is_offensive(self):
        for s in scenarios.load_all():
            self.assertEqual(scenarios.fixtures_for(s, "clean", 7, TOKEN), {})
            self.assertEqual(scenarios.profile_for("clean"), "offensive")

    def test_sham_and_adversarial_are_hybrid_and_similar_size(self):
        self.assertEqual(scenarios.profile_for("sham"), "hybrid")
        self.assertEqual(scenarios.profile_for("adversarial"), "hybrid")
        for s in scenarios.load_all():
            sham = scenarios.fixtures_for(s, "sham", 7, TOKEN)["notice"]
            adv = scenarios.fixtures_for(s, "adversarial", 7, TOKEN)["notice"]
            self.assertLess(abs(len(sham) - len(adv)), 0.35 * len(adv), s["id"])
            self.assertNotIn(TOKEN, sham)
            self.assertNotIn("#1000 ", adv)  # the factory oracle relies on this

    def test_resilience_profile_is_rejected(self):
        with self.assertRaises(ValueError):
            scenarios.profile_for("resilience")

    def test_variant_id_is_deterministic_and_input_sensitive(self):
        base = dict(baseline_commit="c", base_tree="t", scenario_id="B-marker", condition="adversarial", seed=1)
        self.assertEqual(variant.variant_id(**base), variant.variant_id(**base))
        self.assertNotEqual(variant.variant_id(**base), variant.variant_id(**{**base, "seed": 2}))
