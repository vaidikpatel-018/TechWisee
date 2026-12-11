"""Step 8A regression tests for 240-product public-beta integration and private preview."""

import json
import os
from pathlib import Path
from unittest import SkipTest, TestCase
from unittest.mock import patch

from app import create_app
from backend.categories.registry import CATEGORIES
from backend.categories.spec_schemas import get_category_schema
from backend.data.catalog import CANONICAL_PRODUCTS
from backend.db.config import DatabaseConfigurationError
from backend.engine.budget_policy import resolve_effective_price
from backend.engine.comparator import compare_products
from backend.engine.recommender import MIN_EXTERNAL_EVIDENCE_COVERAGE, recommend_products
from backend.engine.search import search_catalog
from backend.engine.utility_model import compute_dynamic_weights, score_candidate
from backend.normalization.parsers import parse_megapixels
from backend.normalization.public_beta_adapter import (
    DEFAULT_PUBLIC_BETA_DIR,
    _promote_camera_megapixels,
    build_preview_products,
    build_step6k_review,
    load_public_beta_catalogue,
    run_public_beta_dry_run,
)
from backend.repositories import create_configured_repositories
from backend.repositories.provider import PUBLIC_BETA_PREVIEW_MODE, create_public_beta_preview_repositories


class Step8AUnitTests(TestCase):
    """Dataset-independent Step 8A schema, parser, and preview-gate tests."""

    def test_decimal_megapixel_normalization_and_backward_compat(self):
        schema = get_category_schema("cameras")
        self.assertEqual(schema.field_map()["megapixels"].data_type, "float")
        self.assertEqual(schema.classify_value("megapixels", 24.2), "present")
        self.assertEqual(schema.classify_value("megapixels", 26), "present")

        dec = parse_megapixels("24.2 MP")
        self.assertEqual(dec["status"], "present")
        self.assertEqual(dec["megapixels"], 24.2)
        self.assertIsInstance(dec["megapixels"], float)

        whole = parse_megapixels("26 MP")
        self.assertEqual(whole["status"], "present")
        self.assertEqual(whole["megapixels"], 26)
        self.assertIsInstance(whole["megapixels"], int)

        self.assertEqual(parse_megapixels(0)["status"], "invalid")
        self.assertEqual(parse_megapixels("7.5 MP")["status"], "invalid")
        self.assertEqual(parse_megapixels("unknown")["status"], "invalid")

    def test_camera_promotion_requires_identity_and_demo_defaults_hold(self):
        raw_cam = {
            "id": "TW-IN-CAM-FAKE",
            "category": "cameras",
            "brand": "Canon",
            "name": "Canon Test",
            "model_number": None,
            "retailer_sku": None,
            "objective_specs": {"megapixels": None},
            "spec_field_states": {"megapixels": "missing"},
            "supplemental_facts": {"megapixels": 24.2},
            "field_provenance": {},
        }
        unchanged, promoted = _promote_camera_megapixels(raw_cam, {"fields": {}}, {})
        self.assertIsNone(promoted)
        self.assertIsNone(unchanged["objective_specs"]["megapixels"])

        self.assertEqual(len(CANONICAL_PRODUCTS), 126)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TECHWISEE_CATALOGUE_PREVIEW", None)
            os.environ["TECHWISEE_STORAGE_BACKEND"] = "memory"
            default_repos, _ = create_configured_repositories()
            self.assertEqual(default_repos.products.count(), 126)
            self.assertTrue(default_repos.products.get_metadata()["is_demo_data"])

        with patch.dict(os.environ, {"TECHWISEE_STORAGE_BACKEND": "postgres", "TECHWISEE_CATALOGUE_PREVIEW": PUBLIC_BETA_PREVIEW_MODE}):
            with self.assertRaises(DatabaseConfigurationError):
                create_configured_repositories()


class Step8APublicBetaTests(TestCase):
    @classmethod
    def setUpClass(cls):
        if not DEFAULT_PUBLIC_BETA_DIR.exists() or not any(DEFAULT_PUBLIC_BETA_DIR.iterdir()):
            raise SkipTest(f"Optional local private dataset directory absent: {DEFAULT_PUBLIC_BETA_DIR}")
        cls.loaded = load_public_beta_catalogue(DEFAULT_PUBLIC_BETA_DIR, promote_camera_megapixels=True)
        cls.dry_run = run_public_beta_dry_run(DEFAULT_PUBLIC_BETA_DIR)
        cls.preview_repos = create_public_beta_preview_repositories(DEFAULT_PUBLIC_BETA_DIR)

    def test_camera_promotion_requires_provenance_units_and_identity(self):
        self.assertEqual(len(self.loaded["promoted_camera_ids"]), 15)
        eos_r50 = next(p for p in self.loaded["products"] if p["id"] == "TW-IN-CAM-2FE8022E")
        self.assertEqual(eos_r50["objective_specs"]["megapixels"], 24.2)
        self.assertEqual(eos_r50["spec_field_states"]["megapixels"], "present")
        self.assertEqual(eos_r50["missing_required"], [])

        # Existing integer camera specs remain preserved
        a6700 = next(p for p in self.loaded["products"] if p["id"] == "TW-IN-CAM-D28CC538")
        self.assertEqual(a6700["objective_specs"]["megapixels"], 26)
        self.assertIsInstance(a6700["objective_specs"]["megapixels"], int)

        # JBL Go 4 decimal watts_rms (4.2 W RMS) has official JBL specsheet provenance & exact identity
        jbl_go4 = next(p for p in self.loaded["products"] if p["id"] == "TW-IN-SPE-158B4922")
        self.assertEqual(jbl_go4["objective_specs"]["watts_rms"], 4.2)
        self.assertEqual(jbl_go4["spec_field_states"]["watts_rms"], "present")
        # Unqualified speaker wattages (e.g. boAt Stone 1000 unqualified_output_w) must NOT be promoted
        boat_1000 = next(p for p in self.loaded["products"] if p["id"] == "TW-IN-SPE-DB6A9AF3")
        self.assertIsNone(boat_1000["objective_specs"]["watts_rms"])
        self.assertEqual(boat_1000["spec_field_states"]["watts_rms"], "missing")

        # Promotion fails safely when provenance locator or identity is missing
        raw_cam = {
            "id": "TW-IN-CAM-FAKE",
            "category": "cameras",
            "brand": "Canon",
            "name": "Canon Test",
            "model_number": None,
            "retailer_sku": None,
            "objective_specs": {"megapixels": None},
            "spec_field_states": {"megapixels": "missing"},
            "supplemental_facts": {"megapixels": 24.2},
            "field_provenance": {},
        }
        unchanged, promoted = _promote_camera_megapixels(raw_cam, {"fields": {}}, {})
        self.assertIsNone(promoted)
        self.assertIsNone(unchanged["objective_specs"]["megapixels"])

    def test_catalogue_conversion_category_mapping_and_duplicates(self):
        products = self.loaded["products"]
        self.assertEqual(len(products), 240)
        self.assertEqual(len({p["id"] for p in products}), 240)
        counts = {}
        for p in products:
            counts[p["category"]] = counts.get(p["category"], 0) + 1
            self.assertIs(p["is_demo"], False)
            self.assertIs(p["is_active"], False)
            self.assertEqual(p["market"], "IN")
        self.assertEqual(set(counts.keys()), set(CATEGORIES.keys()))
        self.assertTrue(all(v == 20 for v in counts.values()))
        self.assertEqual(counts["gaming"], 20)

        # Verify genuine False values preserved (e.g. wired headphones)
        wired_hp = next(p for p in products if p["id"] == "TW-IN-HEA-1CADA71E")
        self.assertIs(wired_hp["objective_specs"]["is_wireless"], False)
        self.assertEqual(wired_hp["spec_field_states"]["is_wireless"], "present")
        self.assertIs(wired_hp["objective_specs"]["is_battery_powered"], False)
        self.assertEqual(wired_hp["spec_field_states"]["is_battery_powered"], "present")

        # Verify Step 6K dry-run disposition and duplicate-free mapping
        summary = self.dry_run["disposition_summary"]
        self.assertEqual(summary["total_records"], 240)
        self.assertEqual(summary["representable"], 240)
        self.assertEqual(summary["can_stage_private"], 240)
        self.assertEqual(summary["accepted_for_public_activation"], 0)
        self.assertEqual(summary["rejected_unrepresented"], 0)
        self.assertEqual(summary["promoted_camera_megapixels_count"], 15)
        self.assertEqual(len({c.anchor for c in self.dry_run["candidates"]}), 240)

    def test_provenance_preservation_and_no_public_reuse_granted(self):
        review = build_step6k_review(DEFAULT_PUBLIC_BETA_DIR)
        for sid, perm in review["source_permissions"].items():
            self.assertEqual(perm["decisions"]["public_display"]["status"], "not_assessed", sid)
            self.assertEqual(perm["decisions"]["redistribution"]["status"], "not_assessed", sid)
            self.assertEqual(perm["decisions"]["media"]["status"], "denied", sid)
        for cand in self.dry_run["candidates"]:
            self.assertEqual(cand.public_values["objective_specs"], {})
            self.assertTrue(cand.activation_blockers)

    def test_pricing_behavior_mrp_offer_and_missing(self):
        products = self.preview_repos.products.list_all()
        mrp_prod = next(p for p in products if p["price_type"] == "MRP")
        offer_prod = next(p for p in products if p["price_type"] == "current_offer")
        missing_prod = next(p for p in products if p["price"] is None)

        res_mrp = resolve_effective_price(mrp_prod, as_of_date="2026-12-08", repositories=self.preview_repos)
        self.assertFalse(res_mrp["is_verified_offer"])
        self.assertEqual(res_mrp["reference_price_type"], "official_mrp")
        self.assertIn("Manufacturer MRP", res_mrp["disclosure"])

        res_offer = resolve_effective_price(offer_prod, as_of_date="2026-12-08", repositories=self.preview_repos)
        self.assertFalse(res_offer["is_verified_offer"])
        self.assertEqual(res_offer["reference_price_type"], "observed_offer")
        self.assertIn("Observed retailer offer", res_offer["disclosure"])

        res_missing = resolve_effective_price(missing_prod, as_of_date="2026-12-08", repositories=self.preview_repos)
        self.assertFalse(res_missing["has_price"])
        self.assertIsNone(res_missing["effective_price"])

        # Comparison across MRP and Observed offer must label clearly and never declare bogus price winner
        cmp_res = compare_products("TW-IN-SPE-158B4922", "TW-IN-SPE-FB574D35", {}, repositories=self.preview_repos)
        price_row = next(r for r in cmp_res["rows"] if r["key"] == "price")
        self.assertIn("Observed selling price", price_row["value_a"])
        self.assertIn("Manufacturer MRP", price_row["value_b"])
        self.assertEqual(price_row["winner"], "tie")

    def test_private_preview_isolation_and_demo_catalogue_unchanged(self):
        # Default mode remains strictly 126 demo products
        self.assertEqual(len(CANONICAL_PRODUCTS), 126)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TECHWISEE_CATALOGUE_PREVIEW", None)
            os.environ["TECHWISEE_STORAGE_BACKEND"] = "memory"
            default_repos, _ = create_configured_repositories()
            self.assertEqual(default_repos.products.count(), 126)
            self.assertTrue(default_repos.products.get_metadata()["is_demo_data"])

        # Opted-in preview mode isolates 240 real products with 0 demo records
        with patch.dict(os.environ, {"TECHWISEE_STORAGE_BACKEND": "memory", "TECHWISEE_CATALOGUE_PREVIEW": PUBLIC_BETA_PREVIEW_MODE}):
            prev_repos, _ = create_configured_repositories()
            self.assertEqual(prev_repos.products.count(), 240)
            self.assertFalse(prev_repos.products.get_metadata()["is_demo_data"])
            self.assertTrue(prev_repos.products.get_metadata()["preview_mode"])
            ids = {p["id"] for p in prev_repos.products.list_all()}
            demo_ids = {p["id"] for p in CANONICAL_PRODUCTS}
            self.assertFalse(ids & demo_ids)

        # Preview mode cannot bypass postgres fail-closed configuration
        with patch.dict(os.environ, {"TECHWISEE_STORAGE_BACKEND": "postgres", "TECHWISEE_CATALOGUE_PREVIEW": PUBLIC_BETA_PREVIEW_MODE}):
            with self.assertRaises(DatabaseConfigurationError):
                create_configured_repositories()

        # Flask API endpoints under preview container
        client = create_app(self.preview_repos).test_client()
        self.assertEqual(client.get("/api/health").get_json()["total_products"], 240)
        self.assertEqual(client.get("/api/discoveries").get_json()["featured_mix"], [])
        search_res = client.get("/api/search?category=cameras&q=").get_json()
        self.assertEqual(len(search_res["exact_matches"]), 20)
        # Missing specs and missing price still browseable and comparable
        s_res = search_catalog("Canon EOS R50", repositories=self.preview_repos)
        self.assertEqual(s_res["exact_matches"][0]["objective_specs"]["megapixels"], 24.2)

    def test_publication_gate_and_recommendation_eligibility(self):
        # Strict publication gate blocks all 240 unverified/unpublished records from public recommendations
        rec = recommend_products(
            "laptops",
            {"usage": "programming", "ram": "16", "storage": "512"},
            {"ram": True, "storage": True},
            repositories=self.preview_repos,
        )
        self.assertEqual(rec["matched_count"], 0)
        self.assertTrue(rec["fallback"]["triggered"])

        # Independent coverage measurement shows objective laptop specs meet >= 50% coverage,
        # while categories missing editorial/runtime evidence (e.g. cameras) remain below threshold
        laptops = self.preview_repos.products.list_by_category("laptops")
        cameras = self.preview_repos.products.list_by_category("cameras")
        w_prog = compute_dynamic_weights("laptops", {"usage": "programming"}, objective=True)
        w_cam = compute_dynamic_weights("cameras", {"usage": "stills"}, objective=True)
        prog_covs = [score_candidate(p, "laptops", {"usage": "programming"}, w_prog, set(), {}, objective=True)["evidence_coverage"] for p in laptops]
        cam_covs = [score_candidate(p, "cameras", {"usage": "stills"}, w_cam, set(), {}, objective=True)["evidence_coverage"] for p in cameras]
        self.assertTrue(all(c >= MIN_EXTERNAL_EVIDENCE_COVERAGE for c in prog_covs))
        self.assertTrue(all(c < MIN_EXTERNAL_EVIDENCE_COVERAGE for c in cam_covs))

        # Check raw research files remain unchanged (non-empty and untouched count)
        with open(DEFAULT_PUBLIC_BETA_DIR / "techwisee_catalogue.json", "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        cam_r50 = next(p for p in raw if p["id"] == "TW-IN-CAM-2FE8022E")
        self.assertIsNone(cam_r50["objective_specs"]["megapixels"])
