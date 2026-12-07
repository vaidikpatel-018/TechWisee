"""External objective evidence and utility regressions."""

from dataclasses import replace
from unittest import TestCase

from backend.data.compat import serialize_product
from backend.engine.constraints import evaluate_capability
from backend.engine.objective_features import body_volume_cm3, dedicated_vram, pixel_density
from backend.engine.recommender import assess_specification_recommendation, recommend_products
from backend.engine.utility_model import compute_dynamic_weights, compute_feature_utility, score_candidate
from backend.normalization.ingestion import dry_run
from test_ingestion_step6c import Adapter, LAPTOP, OEM, record


PROGRAMMING = {"usage": "programming", "ram": "32", "storage": "512", "screen_size": "medium"}
LAPTOP_SPECS = {
    "ram_gb": 32, "storage_gb": 512, "display_size_in": 15.6,
    "resolution_width_px": 1920, "resolution_height_px": 1080,
    "refresh_hz": 120, "weight_kg": 1.4, "width_mm": 340, "length_mm": 240, "thickness_mm": 18,
}


def product(specs, *, category="laptops", id="fixture", **fields):
    return {"id": id, "brand": "Fixture", "model": id, "category": category,
            "is_demo": False, "spec_verification": "verified", "objective_specs": specs, **fields}


def utility(key, specs, answers=None, **fields):
    item = product(specs, **fields)
    return compute_feature_utility(key, item, item["category"], answers or {}, objective=True)


class ObjectiveFeaturesTests(TestCase):
    def test_pixel_density_uses_native_diagonal_and_inches(self):
        self.assertAlmostEqual(pixel_density(product(LAPTOP_SPECS)), 141.211998, places=5)
        phone = product({"resolution_width_px": 1080, "resolution_height_px": 2400, "display_size_in": 6.2},
                        category="smartphones")
        self.assertAlmostEqual(pixel_density(phone), 424.48475, places=4)

    def test_pixel_density_rejects_missing_invalid_and_conflicting_inputs(self):
        for patch in ({"display_size_in": None}, {"display_size_in": 0}, {"display_size_in": float("nan")},
                      {"display_size_in": float("inf")}, {"resolution_width_px": True},
                      {"resolution_width_px": 1920.5}, {"resolution_width_px": "1920"},
                      {"resolution_label": "2560x1600"}):
            with self.subTest(patch=patch):
                self.assertIsNone(pixel_density(product({**LAPTOP_SPECS, **patch})))
        wrong = product(LAPTOP_SPECS, spec_field_states={"display_size_in": "invalid"})
        self.assertIsNone(pixel_density(wrong))

    def test_oled_recognizes_verified_panel_and_preserves_unknown(self):
        for panel in ("OLED", "QD-OLED", "LTPO AMOLED"):
            with self.subTest(panel=panel):
                self.assertEqual(evaluate_capability(product({"display_panel_or_finish": panel}),
                                                     "is_oled_or_wide_gamut"), "confirmed_true")
        for panel in (None, "OLED or IPS", "OLED optional", "IPS", "matte"):
            self.assertEqual(utility("oled_or_color_fit", {"display_panel_or_finish": panel}),
                             ("unknown_missing", None))
        self.assertEqual(utility("oled_or_color_fit", {"is_oled_or_wide_gamut": False}),
                         ("known_unsupported", 0.0))
        self.assertEqual(utility("oled_or_color_fit", {"display_panel_or_finish": "OLED",
                                                     "is_oled_or_wide_gamut": False}),
                         ("unknown_missing", None))

    def test_capacity_suitability_depends_on_requirement_and_saturates(self):
        self.assertEqual(utility("ram_gb", {"ram_gb": 16}, PROGRAMMING), ("present", 0.5))
        self.assertEqual(utility("ram_gb", {"ram_gb": 64}, PROGRAMMING), ("present", 1.0))
        self.assertEqual(utility("storage_gb", {"storage_gb": 1000}, {"storage": "1024"}), ("present", 1.0))
        self.assertEqual(utility("storage_gb", {"storage_gb": 256}, {"storage": "512"}, category="smartphones"),
                         ("present", 0.5))
        self.assertEqual(utility("storage_gb", {"storage_type": "NVMe SSD"}), ("unknown_missing", None))
        self.assertEqual(utility("ram_gb", {"ram_gb": -8}), ("unknown_missing", None))

    def test_portability_requires_mass_and_dimensions_for_their_own_weights(self):
        self.assertAlmostEqual(body_volume_cm3(product(LAPTOP_SPECS)), 1468.8)
        self.assertEqual(utility("body_volume_cm3", {"width_mm": 300, "length_mm": 200}),
                         ("unknown_missing", None))
        self.assertEqual(utility("weight_kg", {"weight_kg": 1.1}), ("present", 1.0))
        self.assertEqual(utility("weight_kg", {"weight_kg": 3}), ("present", 0.0))
        self.assertEqual(utility("weight_g", {"weight_g": 220}, category="smartphones"), ("present", 0.4))
        self.assertEqual(utility("weight_kg", {"display_size_in": 13}), ("unknown_missing", None))

    def test_vram_uses_explicit_capacity_and_ignores_component_limits(self):
        self.assertEqual(dedicated_vram(product({"gpu": "NVIDIA GeForce RTX 5050 8 GB GDDR7"})), 8)
        self.assertEqual(dedicated_vram(product({"gpu_vram_gb": 12})), 12)
        for specs in ({"gpu": "RTX 5050"}, {"gpu": "Integrated graphics 8 GB shared"},
                      {"gpu": "RTX 5050 up to 8 GB GDDR7"},
                      {"gpu": "RTX 5050 8 GB GDDR7", "gpu_vram_gb": 12}):
            self.assertIsNone(dedicated_vram(product(specs)))
        component = {"selected": True, "scope": "component", "normalized_value": 8,
                     "configuration_evidence": True, "bound_to_configuration": True}
        item = product({"gpu_vram_gb": 8}, field_provenance={"gpu_vram_gb": [component]},
                       component_reference={"fields": {"gpu_power_upper_w": 100}})
        self.assertIsNone(dedicated_vram(item))

    def test_family_and_unbound_fields_are_unusable_in_configuration(self):
        observation = {"selected": True, "scope": "family", "configuration_evidence": False,
                       "bound_to_configuration": False, "normalized_value": "OLED"}
        item = product({"display_panel_or_finish": "OLED", "display_size_in": 15.6},
                       field_provenance={"display_panel_or_finish": [observation]})
        self.assertEqual(evaluate_capability(serialize_product(item), "is_oled_or_wide_gamut"), "unknown")
        observation.update(configuration_evidence=True, bound_to_configuration=True)
        self.assertEqual(evaluate_capability(serialize_product(item), "is_oled_or_wide_gamut"), "confirmed_true")
        self.assertIsNone(pixel_density(item))

    def test_weights_are_questionnaire_dependent_and_do_not_duplicate_proxies(self):
        creative = compute_dynamic_weights("laptops", {"usage": "creative"}, objective=True)
        coding = compute_dynamic_weights("laptops", PROGRAMMING, objective=True)
        gaming = compute_dynamic_weights("laptops", {"usage": "gaming", "graphics": "heavy"}, objective=True)
        portable = compute_dynamic_weights("laptops", {"priority": "portability",
                                             "dealbreakers": ["lightweight", "quiet"]}, objective=True)
        phone_media = compute_dynamic_weights("smartphones", {"usage": "everyday", "display_pref": "large"},
                                              objective=True)
        for weights in (creative, coding, gaming, portable, phone_media):
            self.assertAlmostEqual(sum(weights.values()), 1)
            self.assertFalse({"native_megapixels", "pixel_density_ppi"} <= weights.keys())
            self.assertNotIn("dealbreaker_fit", weights)
        self.assertIn("native_megapixels", creative)
        self.assertIn("pixel_density_ppi", coding)
        self.assertGreater(gaming["gpu_vram_gb"], creative["gpu_vram_gb"])
        self.assertGreater(gaming["refresh_hz"], coding["refresh_hz"])
        self.assertGreater(portable["lightweight_fit"], portable["quiet_fit"])
        self.assertNotIn("weight_kg", portable)

    def test_missing_weights_remain_missing_and_extraction_is_deterministic(self):
        answers = {"dealbreakers": ["oled_or_color", "quiet", "upgradeable"], "usage": "general"}
        item = product({**LAPTOP_SPECS, "display_panel_or_finish": "OLED"})
        weights = compute_dynamic_weights("laptops", answers, objective=True)
        first = score_candidate(item, "laptops", answers, weights, set(), {}, objective=True)
        self.assertEqual(first, score_candidate(serialize_product(item), "laptops", answers,
                                                weights, set(), {}, objective=True))
        self.assertTrue({"quiet_fit", "upgradeable_fit", "cpu_score", "battery_hours"} <= set(first["missing_features"]))
        contribution = next(row for row in first["feature_contributions"] if row["feature"] == "oled_or_color_fit")
        self.assertAlmostEqual(contribution["weight"], weights["oled_or_color_fit"], places=4)
        self.assertEqual(contribution["utility"], 1.0)

    def test_constraints_distinguish_pass_fail_unknown_and_budget(self):
        item = product({**LAPTOP_SPECS, "ram_gb": 16, "battery_wh": 90})
        answers = {**PROGRAMMING, "budget": 90000, "battery_need": "critical"}
        flags = {"budget": True, "ram": True, "storage": True, "battery_need": True}
        report = assess_specification_recommendation(item, answers, flags)
        self.assertTrue(report["evidence_eligible"])
        self.assertFalse(report["constraints_satisfied"])
        self.assertEqual({row["question_id"]: row["status"] for row in report["constraints"]},
                         {"budget": "unknown", "ram": "fail", "storage": "pass", "battery_need": "unknown"})
        ranked = recommend_products("laptops", answers, flags, candidate_products=[item],
                                    include_relaxed_alternatives=True)
        self.assertEqual(ranked["recommendations"], [])
        self.assertEqual(ranked["fallback"]["relaxed_alternatives"], [])

    def test_out_of_range_capacity_cannot_satisfy_a_mandatory_constraint(self):
        item = product({**LAPTOP_SPECS, "ram_gb": 9999})
        report = assess_specification_recommendation(item, PROGRAMMING, {"ram": True})
        self.assertEqual(report["constraints"][0]["status"], "unknown")
        self.assertIn("ram_gb", report["missing_weighted_features"])

    def test_external_ranking_and_explicit_publication_blocker(self):
        weak = product({**LAPTOP_SPECS, "ram_gb": 16}, id="low")
        strong = product(LAPTOP_SPECS, id="high")
        staged = product(LAPTOP_SPECS, id="blocked", publication={"eligible": False})
        result = recommend_products("laptops", PROGRAMMING, candidate_products=[weak, staged, strong])
        self.assertEqual([row["id"] for row in result["recommendations"]], ["high", "low"])
        self.assertEqual(len({row["evidence_coverage"] for row in result["recommendations"]}), 1)
        self.assertGreater(result["recommendations"][0]["suitability_score"],
                           result["recommendations"][1]["suitability_score"])

    def test_dry_run_permission_gate_is_independent_of_objective_evidence(self):
        fields = {**LAPTOP, **LAPTOP_SPECS, "resolution_label": "1920x1080"}
        item = record("objective", fields, exact=True)
        policy = replace(OEM, allowed_operations=frozenset({"inspect", "normalize"}))
        for source, allowed in ((OEM, True), (policy, False)):
            row, = dry_run([Adapter(source, [item])], answers=PROGRAMMING)["candidates"]
            rec = row["eligibility"]["personalized_recommendations"]
            self.assertTrue(rec["configuration_evidence_assessment"]["evidence_eligible"])
            self.assertEqual(rec["eligible"], allowed)
            self.assertEqual(row["publication"]["eligible"], allowed)

    def test_conflicting_normalized_resolution_is_not_used_for_density(self):
        item = record("objective", {**LAPTOP, "resolution_label": "1920x1080",
                                  "resolution_width_px": 2560}, exact=True)
        row, = dry_run([Adapter(OEM, [item])])["candidates"]
        self.assertEqual(row["spec_field_states"]["resolution_width_px"], "invalid")
        self.assertIsNone(pixel_density(product(row["objective_specs"], spec_field_states=row["spec_field_states"])))
