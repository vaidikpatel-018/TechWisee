"""Step 8B regression tests for 12-category objective suitability, diagnostics, and safety."""

import json
import os
from unittest import SkipTest, TestCase
from unittest.mock import patch

from app import create_app
from backend.categories.registry import CATEGORIES
from backend.data.catalog import CANONICAL_PRODUCTS
from backend.engine.explanations import build_product_explanation
from backend.engine.objective_features import gpu_dedication_state
from backend.engine.recommender import (
    MIN_EXTERNAL_EVIDENCE_COVERAGE,
    recommend_diagnostic_products,
    recommend_products,
)
from backend.engine.utility_model import compute_dynamic_weights, score_candidate
from backend.normalization.parsers import parse_watts_rms
from backend.normalization.public_beta_adapter import DEFAULT_PUBLIC_BETA_DIR
from backend.repositories import create_default_repositories
from backend.repositories.provider import create_public_beta_preview_repositories


class Step8BUnitTests(TestCase):
    """Dataset-independent Step 8B weights, GPU ambiguity, speaker RMS, and demo gate tests."""

    def test_objective_weights_cover_all_12_categories(self):
        self.assertEqual(len(CATEGORIES), 12)
        for cat_id in CATEGORIES:
            w = compute_dynamic_weights(cat_id, {}, objective=True)
            self.assertAlmostEqual(sum(w.values()), 1.0, places=5)

    def test_component_identity_ambiguity_and_gpu_classification(self):
        self.assertEqual(gpu_dedication_state({"category": "laptops", "objective_specs": {"gpu": "NVIDIA GeForce RTX 4050"}}), "confirmed_true")
        self.assertEqual(gpu_dedication_state({"category": "laptops", "objective_specs": {"gpu": "Integrated Intel UHD"}}), "confirmed_false")
        self.assertEqual(gpu_dedication_state({"category": "laptops", "objective_specs": {"gpu": "Intel UHD or NVIDIA RTX 3050"}}), "unknown")
        self.assertEqual(gpu_dedication_state({"category": "laptops", "objective_specs": {"gpu": "Custom Apple Silicon"}}), "unknown")

    def test_speaker_rms_normalization_and_demo_diagnostic_isolation(self):
        self.assertEqual(parse_watts_rms("4.2")["watts_rms"], 4.2)
        self.assertEqual(parse_watts_rms(7)["watts_rms"], 7)
        self.assertEqual(parse_watts_rms("1.5")["status"], "invalid")
        self.assertIsNone(parse_watts_rms("1.5")["watts_rms"])

        demo_repos = create_default_repositories()
        self.assertEqual(len(CANONICAL_PRODUCTS), 126)
        self.assertEqual(demo_repos.products.count(), 126)
        with self.assertRaises(PermissionError):
            recommend_diagnostic_products("laptops", {"usage": "programming"}, repositories=demo_repos)
        with create_app(repositories=demo_repos).test_client() as client:
            self.assertEqual(client.post("/api/diagnostic/recommend", json={"category_id": "laptops", "answers": {}}).status_code, 403)


class Step8BRecommenderTests(TestCase):
    @classmethod
    def setUpClass(cls):
        if not DEFAULT_PUBLIC_BETA_DIR.exists() or not any(DEFAULT_PUBLIC_BETA_DIR.iterdir()):
            raise SkipTest(f"Optional local private dataset directory absent: {DEFAULT_PUBLIC_BETA_DIR}")
        cls.preview_repos = create_public_beta_preview_repositories()
        cls.demo_repos = create_default_repositories()

    def test_objective_weights_and_scoring_cover_all_12_categories(self):
        self.assertEqual(len(CATEGORIES), 12)
        for cat_id in CATEGORIES:
            w = compute_dynamic_weights(cat_id, {}, objective=True)
            self.assertAlmostEqual(sum(w.values()), 1.0, places=5)
            diag = recommend_diagnostic_products(cat_id, {}, limit=3, repositories=self.preview_repos)
            self.assertEqual(diag["category_id"], cat_id)
            self.assertEqual(diag["summary"]["production_eligible_count"], 0)
            self.assertEqual(diag["summary"]["confirmed_budget_eligible_count"], 0)
            self.assertGreater(diag["summary"]["total_candidates"], 0)

    def test_user_preference_sensitivity_across_categories(self):
        # Gaming vs coding monitors prioritize different refresh vs sharpness weights
        w_mon_game = compute_dynamic_weights("monitors", {"usage": "gaming"}, objective=True)
        w_mon_code = compute_dynamic_weights("monitors", {"usage": "coding"}, objective=True)
        self.assertGreater(w_mon_game["refresh_hz"], w_mon_code["refresh_hz"])
        self.assertGreater(w_mon_code["monitor_ppi_fit"], w_mon_game["monitor_ppi_fit"])

        # USB podcast mic vs XLR studio mic switches preference fit cleanly
        diag_usb = recommend_diagnostic_products(
            "microphones",
            {"usage": "podcast", "connection": "usb", "room_noise": "noisy"},
            {"connection": True},
            repositories=self.preview_repos,
        )
        diag_xlr = recommend_diagnostic_products(
            "microphones",
            {"usage": "singing", "connection": "xlr"},
            {"connection": True},
            repositories=self.preview_repos,
        )
        top_usb_ids = {p["id"] for p in diag_usb["diagnostic_recommendations"]}
        top_xlr_ids = {p["id"] for p in (diag_xlr["diagnostic_recommendations"] or diag_xlr["partial_evidence_candidates"])}
        self.assertTrue(len(top_usb_ids) > 0)
        self.assertNotEqual(top_usb_ids, top_xlr_ids)

        # Keyboard preference does not assume mechanical unless selected
        diag_mech = recommend_diagnostic_products(
            "keyboards",
            {"usage": "coding", "switch_pref": "mechanical"},
            {"switch_pref": True},
            repositories=self.preview_repos,
        )
        self.assertEqual(diag_mech["summary"]["spec_constraint_pass_count"], 6)
        diag_office = recommend_diagnostic_products(
            "keyboards",
            {"usage": "office"},
            repositories=self.preview_repos,
        )
        self.assertGreater(diag_office["summary"]["spec_constraint_pass_count"], diag_mech["summary"]["spec_constraint_pass_count"])

    def test_missing_evidence_preserves_unknown_penalties_and_threshold(self):
        self.assertEqual(MIN_EXTERNAL_EVIDENCE_COVERAGE, 0.5)
        diag_cam = recommend_diagnostic_products(
            "cameras",
            {"usage": "stills"},
            repositories=self.preview_repos,
        )
        # Missing IBIS/AF/weight keep cameras honestly below 0.50 weighted coverage
        self.assertEqual(diag_cam["summary"]["spec_suitability_eligible_count"], 0)
        self.assertEqual(diag_cam["diagnostic_recommendations"], [])
        self.assertTrue(len(diag_cam["partial_evidence_candidates"]) > 0)
        top_partial = diag_cam["partial_evidence_candidates"][0]
        self.assertLess(top_partial["evidence_coverage"], MIN_EXTERNAL_EVIDENCE_COVERAGE)
        self.assertIn("sensor_score", top_partial["missing_weighted_features"])

    def test_hard_constraint_enforcement_and_gaming_accessory_compatibility(self):
        diag_pad = recommend_diagnostic_products(
            "gaming",
            {"usage": "competitive", "accessory_type": "Gamepad", "platform": "PC"},
            {"accessory_type": True, "platform": True},
            repositories=self.preview_repos,
        )
        all_candidates = diag_pad["diagnostic_recommendations"] + diag_pad["partial_evidence_candidates"]
        for item in all_candidates:
            self.assertIn("gamepad", item["objective_specs"]["accessory_type"].lower())
            plat = item["objective_specs"]["platform"].lower()
            self.assertTrue("pc" in plat or "windows" in plat)
        self.assertGreater(len(diag_pad["excluded_candidates"]["failed_spec_constraints"]), 0)

    def test_component_identity_ambiguity_and_gpu_classification(self):
        self.assertEqual(gpu_dedication_state({"category": "laptops", "objective_specs": {"gpu": "NVIDIA GeForce RTX 4050"}}), "confirmed_true")
        self.assertEqual(gpu_dedication_state({"category": "laptops", "objective_specs": {"gpu": "Integrated Intel UHD"}}), "confirmed_false")
        self.assertEqual(gpu_dedication_state({"category": "laptops", "objective_specs": {"gpu": "Intel UHD or NVIDIA RTX 3050"}}), "unknown")
        self.assertEqual(gpu_dedication_state({"category": "laptops", "objective_specs": {"gpu": "Custom Apple Silicon"}}), "unknown")

    def test_budget_handling_separates_mrp_offer_missing_and_confirmed(self):
        diag_lap = recommend_diagnostic_products(
            "laptops",
            {"usage": "gaming", "budget": 70000},
            repositories=self.preview_repos,
        )
        self.assertEqual(diag_lap["summary"]["confirmed_budget_eligible_count"], 0)
        self.assertGreater(diag_lap["summary"]["unknown_budget_spec_match_count"], 0)
        by_status = {r["indicative_budget"]["status"]: r for r in diag_lap["diagnostic_recommendations"]}
        self.assertIn("unknown_budget", by_status)
        self.assertFalse(by_status["unknown_budget"]["indicative_budget"]["confirmed_budget_eligible"])

    def test_decimal_speaker_rms_normalization_and_explanations(self):
        self.assertEqual(parse_watts_rms("4.2")["watts_rms"], 4.2)
        self.assertEqual(parse_watts_rms(7)["watts_rms"], 7)
        self.assertEqual(parse_watts_rms("1.5")["status"], "invalid")
        self.assertIsNone(parse_watts_rms("1.5")["watts_rms"])
        jbl_go4 = self.preview_repos.products.get_by_id("TW-IN-SPE-158B4922")
        self.assertIsNotNone(jbl_go4)
        self.assertEqual(jbl_go4["objective_specs"]["watts_rms"], 4.2)
        exp = build_product_explanation(
            "speakers",
            jbl_go4,
            {"usage": "portable"},
            {},
            {"has_budget_limit": False},
            {"has_price": False},
            {},
            {"evidence_coverage": 0.52, "missing_features": ["clarity_score"]},
        )
        self.assertTrue(any("4.2W continuous RMS output" in r for r in exp["reasons"]))

    def test_explanation_avoids_demo_leak_percentages_and_false_budget_claims(self):
        scar = self.preview_repos.products.get_by_id("TW-IN-LAP-ECFD71A7")
        self.assertEqual(scar["price"], 551990)
        diag_lap = recommend_diagnostic_products(
            "laptops",
            {"usage": "gaming", "budget": 70000},
            limit=20,
            repositories=self.preview_repos,
        )
        scar_rec = next(r for r in diag_lap["diagnostic_recommendations"] if r["id"] == scar["id"])
        joined = " | ".join(scar_rec["reasons"])
        self.assertNotIn("Fits ₹70,000 target", joined)
        self.assertNotIn("%", joined)
        self.assertNotIn("demo", joined.lower())

    def test_ranking_stability_deterministic(self):
        first = recommend_diagnostic_products("monitors", {"usage": "coding", "budget": 15000}, repositories=self.preview_repos)
        second = recommend_diagnostic_products("monitors", {"usage": "coding", "budget": 15000}, repositories=self.preview_repos)
        self.assertEqual(
            [p["id"] for p in first["diagnostic_recommendations"]],
            [p["id"] for p in second["diagnostic_recommendations"]],
        )

    def test_diagnostic_isolation_quarantine_and_production_gates(self):
        # Quarantined smartphone excluded by default
        diag_ph = recommend_diagnostic_products("smartphones", {"usage": "photography"}, repositories=self.preview_repos)
        self.assertEqual(diag_ph["summary"]["quarantined_excluded_count"], 1)

        # Reject diagnostic helper against non-preview demo repos
        with self.assertRaises(PermissionError):
            recommend_diagnostic_products("laptops", {"usage": "programming"}, repositories=self.demo_repos)

        # Production recommend_products stays blocked across preview records
        prod_rec = recommend_products("laptops", {"usage": "programming"}, repositories=self.preview_repos)
        self.assertEqual(prod_rec["matched_count"], 0)
        self.assertEqual(prod_rec["recommendations"], [])

        # Flask API endpoint blocked on demo app and non-loopback requests, allowed on local preview
        demo_app = create_app(repositories=self.demo_repos)
        with demo_app.test_client() as client:
            resp = client.post("/api/diagnostic/recommend", json={"category_id": "laptops", "answers": {}})
            self.assertEqual(resp.status_code, 403)

        preview_app = create_app(repositories=self.preview_repos)
        with preview_app.test_client() as client:
            remote_resp = client.post(
                "/api/diagnostic/recommend",
                json={"category_id": "laptops", "answers": {"usage": "programming"}},
                environ_base={"REMOTE_ADDR": "203.0.113.5"},
            )
            self.assertEqual(remote_resp.status_code, 403)

            with patch.dict(os.environ, {"TECHWISEE_STORAGE_BACKEND": "postgres"}):
                pg_resp = client.post(
                    "/api/diagnostic/recommend",
                    json={"category_id": "laptops", "answers": {"usage": "programming"}},
                )
                self.assertEqual(pg_resp.status_code, 403)

            ok_resp = client.post(
                "/api/diagnostic/recommend",
                json={"category_id": "laptops", "answers": {"usage": "programming"}},
            )
            self.assertEqual(ok_resp.status_code, 200)
            payload = json.loads(ok_resp.data.decode("utf-8"))
            self.assertTrue(payload["diagnostic_mode"])
            self.assertTrue(payload["private_preview_only"])
            self.assertFalse(payload["is_verified_recommendation"])
            self.assertEqual(payload["summary"]["production_eligible_count"], 0)

    def test_existing_demo_catalog_preserved(self):
        self.assertEqual(len(CANONICAL_PRODUCTS), 126)
        self.assertEqual(self.demo_repos.products.count(), 126)
