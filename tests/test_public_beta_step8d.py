"""Regression coverage for the resolved private catalogue and its publication gates."""

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import SkipTest, TestCase

from app import create_app
from audit_step8d import fingerprint
from backend.categories.spec_schemas import get_category_schema
from backend.db.config import DatabaseConfigurationError
from backend.engine.comparator import compare_products
from backend.engine.constraints import _dedicated_gpu_from_specs
from backend.engine.recommender import recommend_diagnostic_products, recommend_products
from backend.normalization.public_beta_adapter import (
    DEFAULT_PUBLIC_BETA_DIR, RESOLVED_PUBLIC_BETA_DIR, _apply_reviewed_measurement,
    build_step6k_review, load_public_beta_catalogue,
)
from backend.normalization.public_beta_images import load_preview_images
from backend.repositories.provider import create_configured_repositories


_RESEARCH_SHA256 = {
    "public-beta/collection_report.md": "e6f2e35fc3e599657dcd76ac2a37394eab6d9bc27cc8f5e9fca7d0426b095b84",
    "public-beta/field_provenance.json": "c2d8faca609833cbb14f147a646a2c2c5e6f093bdca96f79c942e5a093e2728f",
    "public-beta/techwisee_catalogue.csv": "5167e00f00b623b7249aa9752f54dd18ceb3632c8dfb6d047e15b7e5a447cead",
    "public-beta/techwisee_catalogue.json": "82ee7c04b8d5c4e44a192cc6c2e395f182de85a92f449e2278e4e39ade9e19c7",
    "public-beta/techwisee_catalogue.xlsx": "97ff26cc068e013cba72bb52301d8018e29f526e5eb5496eb5f7853c02c35909",
    "public-beta-resolved/catalogue_changelog.csv": "9a9b7f4929d193816bca6b0a137d4ff60942a3507639e12a1183549ace24f2e3",
    "public-beta-resolved/collection_report.md": "306eb285283922fadde30e243663036368ff7af5f05f52b6dffe2b97bbbef733",
    "public-beta-resolved/field_provenance.json": "723d2e39e5da5c1c8f4a221acf0855231945b941496ba3adcb9f149064355dfd",
    "public-beta-resolved/image_permissions.json": "f081d868a0be7df398b2f54189cd6c72515e6651dd1a1d1e773a2d1e2c355f1e",
    "public-beta-resolved/techwisee_catalogue.csv": "d4e360497293c9c6ff4d82472a109dd324bfa3e483a1fdf11642c6346930c118",
    "public-beta-resolved/techwisee_catalogue.json": "8a61db237c8113a0164ae0230455451c1da5d7a58368148fefd5e95e00c7c3ef",
    "public-beta-resolved/techwisee_catalogue.xlsx": "508a2060241f5f6b72dd737c27670f4275018eaa706fd381120ae78e293b720a",
}


class Step8DUnitTests(TestCase):
    """Dataset-independent Step 8D configuration and GPU-classification checks."""

    def test_preview_configuration_validation_and_ambiguous_gpu(self):
        with self.assertRaises(ValueError):
            create_configured_repositories({"TECHWISEE_CATALOGUE_PREVIEW": "typo"})
        with self.assertRaises(DatabaseConfigurationError):
            create_configured_repositories({
                "TECHWISEE_CATALOGUE_PREVIEW": "public-beta-resolved", "TECHWISEE_STORAGE_BACKEND": "postgres",
            })
        ambiguous = {"category": "laptops", "data_origin": "external", "objective_specs": {"gpu": "Intel UHD or NVIDIA RTX 3050"}}
        self.assertEqual(_dedicated_gpu_from_specs(ambiguous)[0], "unknown")


class ResolvedCatalogueTests(TestCase):
    @classmethod
    def setUpClass(cls):
        for data_dir in (DEFAULT_PUBLIC_BETA_DIR, RESOLVED_PUBLIC_BETA_DIR):
            if not data_dir.exists() or not any(data_dir.iterdir()):
                raise SkipTest(f"Optional local private dataset directory absent: {data_dir}")
        cls.original, _ = create_configured_repositories({"TECHWISEE_CATALOGUE_PREVIEW": "public-beta"})
        cls.resolved, _ = create_configured_repositories({"TECHWISEE_CATALOGUE_PREVIEW": "public-beta-resolved"})
        cls.loaded = load_public_beta_catalogue(RESOLVED_PUBLIC_BETA_DIR)

    def test_selection_is_explicit_and_preserves_ids(self):
        demo, _ = create_configured_repositories({})
        self.assertEqual(demo.products.count(), 126)
        self.assertEqual(self.original.products.count(), 240)
        self.assertEqual(self.resolved.products.count(), 240)
        self.assertEqual([p["id"] for p in self.original.products.list_all()],
                         [p["id"] for p in self.resolved.products.list_all()])
        self.assertTrue(all(p["is_preview_only"] and not p["is_demo"] for p in self.resolved.products.list_all()))
        self.assertEqual(self.original.products.get_metadata()["last_updated"], "2026-12-08")
        self.assertEqual(self.resolved.products.get_metadata()["last_updated"], "2026-12-10")
        with self.assertRaises(ValueError):
            create_configured_repositories({"TECHWISEE_CATALOGUE_PREVIEW": "typo"})
        with self.assertRaises(DatabaseConfigurationError):
            create_configured_repositories({
                "TECHWISEE_CATALOGUE_PREVIEW": "public-beta-resolved", "TECHWISEE_STORAGE_BACKEND": "postgres",
            })

    def test_research_exports_match_preflight_hashes(self):
        actual = {
            f"{directory.name}/{name}": checksum
            for directory in (DEFAULT_PUBLIC_BETA_DIR, RESOLVED_PUBLIC_BETA_DIR)
            for name, checksum in fingerprint(directory).items()
        }
        self.assertEqual(actual, _RESEARCH_SHA256)

    def test_decimal_measurements_and_idempotent_provenance(self):
        self.assertEqual(self.loaded["promoted_camera_ids"], [])
        self.assertEqual(self.loaded["promoted_speaker_ids"], [])
        for pid, key, value in (
            ("TW-IN-MIC-136C4761", "weight_g", 70.5),
            ("TW-IN-SPE-9F7CC6E2", "watts_rms", 2.0),
            ("TW-IN-SPE-158B4922", "watts_rms", 4.2),
            ("TW-IN-CAM-2FE8022E", "megapixels", 24.2),
        ):
            with self.subTest(id=pid):
                original = next(p for p in self.loaded["products"] if p["id"] == pid)
                checked = copy.deepcopy(original)
                _apply_reviewed_measurement(checked, self.loaded["sources"])
                self.assertEqual(checked, original)
                p = self.resolved.products.get_by_id(pid)
                self.assertEqual(p["objective_specs"][key], value)
                self.assertEqual(p["spec_field_states"][key], "present")
                selected = [obs for obs in p["field_provenance"][key] if obs["selected"]]
                self.assertEqual([obs["normalized_value"] for obs in selected], [value])
                self.assertEqual(get_category_schema(p["category"], external=True).classify_value(key, value), "present")
        self.assertIsNone(self.original.products.get_by_id("TW-IN-SPE-9F7CC6E2")["objective_specs"]["watts_rms"])

    def test_price_metadata_and_comparison_are_observational(self):
        records = self.resolved.products.list_all()
        self.assertEqual(sum(p["price_type"] == "current_offer" for p in records), 132)
        self.assertEqual(sum(p["price_type"] == "MRP" for p in records), 24)
        self.assertEqual(sum(p["price"] is None for p in records), 84)
        p = self.resolved.products.get_by_id("TW-IN-MIC-136C4761")
        self.assertEqual((p["price"], p["mrp_inr"], p["price_observation_date"]), (549, 1999, "2026-12-10"))
        self.assertEqual((p["price_retailer"], p["price_conditionality"], p["price_evidence_tier"]),
                         ("computechstore.in", "unconditional", "indexed_retailer_offer"))
        self.assertEqual((p["availability"], p["availability_checked"]), ("in_stock", "2026-12-10"))
        mrp = next(q for q in records if q["category"] == "laptops" and q["price_type"] == "MRP")
        comp = compare_products("TW-IN-LAP-38699774", mrp["id"], {"priority": "value"}, repositories=self.resolved)
        row = next(x for x in comp["rows"] if x["key"] == "price")
        self.assertIn("Observed selling price", row["value_a"])
        self.assertIn("Manufacturer MRP", row["value_b"])
        self.assertEqual(row["winner"], "tie")
        self.assertNotIn("saves", json.dumps(comp["verdict"]).lower())

    def test_local_photo_requires_approved_variant_and_redistribution(self):
        product_id = "TW-IN-MIC-DC066F10"
        p = self.resolved.products.get_by_id(product_id)
        self.assertEqual(p["image_attribution"]["license"], "CC BY-SA 4.0")
        self.assertEqual(p["image_attribution"]["author"], "Autom")
        self.assertIsNone(self.resolved.products.get_by_id("TW-IN-SMA-A499C76E")["image_attribution"])
        with TemporaryDirectory() as directory:
            data_dir = Path(directory)
            permissions = json.loads((RESOLVED_PUBLIC_BETA_DIR / "image_permissions.json").read_text("utf-8"))
            record = next(x for x in permissions["records"] if x["product_id"] == product_id)
            record["redistribution_permitted"] = False
            (data_dir / "image_permissions.json").write_text(json.dumps(permissions), encoding="utf-8")
            self.assertEqual(load_preview_images(data_dir, self.loaded["products"]), {})
        with create_app(repositories=self.resolved).test_client() as client:
            with client.get(p["image"]) as response:
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.mimetype, "image/jpeg")
                self.assertTrue(response.cache_control.private)
            self.assertEqual(client.get("/api/preview/photo/TW-IN-SMA-A499C76E").status_code, 404)
            self.assertEqual(client.get(p["image"], environ_base={"REMOTE_ADDR": "192.0.2.1"}).status_code, 403)
        with create_app(repositories=self.original).test_client() as client:
            self.assertEqual(client.get(p["image"]).status_code, 404)

    def test_demanding_gaming_excludes_the_integrated_dell_before_budget(self):
        answers = {"usage": "gaming", "budget": 70000}
        dell_id = "TW-IN-LAP-298C4CDC"
        for repos in (self.original, self.resolved):
            result = recommend_diagnostic_products("laptops", answers, limit=20, repositories=repos)
            self.assertIn(dell_id, {item["id"] for item in result["excluded_candidates"]["failed_spec_constraints"]})
            self.assertEqual(result["summary"]["confirmed_budget_eligible_count"], 0)
            self.assertEqual(result["summary"]["hard_constraint_pass_count"], 0)
            self.assertEqual(result["diagnostic_recommendations"][0]["id"], "TW-IN-LAP-38699774")
        self.assertEqual(result["summary"]["indicative_spec_match_count"], 1)
        victus = result["diagnostic_recommendations"][0]
        self.assertEqual(victus["mpn"], "8R1L9PA")
        self.assertEqual(victus["objective_specs"]["gpu_vram_gb"], 4)
        self.assertEqual(victus["indicative_budget"]["status"], "indicative_offer_within_budget")
        self.assertNotIn("%", " ".join(victus["reasons"]))
        casual = recommend_diagnostic_products("laptops", {**answers, "graphics": "light"},
                                               limit=20, repositories=self.resolved)
        self.assertIn(dell_id, {item["id"] for item in casual["diagnostic_recommendations"]})
        no_match = recommend_diagnostic_products("laptops", {**answers, "budget": 10000},
                                                 {"budget": True}, repositories=self.resolved)
        self.assertEqual(no_match["summary"]["indicative_spec_match_count"], 0)
        ambiguous = {**victus, "objective_specs": {**victus["objective_specs"], "gpu": "Intel UHD or NVIDIA RTX 3050"}}
        self.assertEqual(_dedicated_gpu_from_specs(ambiguous)[0], "unknown")

    def test_missing_and_conditional_prices_do_not_pass_budget(self):
        from backend.engine.recommender import _classify_indicative_budget

        budget = {"has_budget_limit": True, "budget_strict": True, "target_price": 70000}
        unknown = self.original.products.get_by_id("TW-IN-LAP-38699774")
        self.assertEqual(_classify_indicative_budget(unknown, {}, budget)["status"], "unknown_budget")
        conditional = {**self.resolved.products.get_by_id(unknown["id"]), "price_conditionality": "bank_card"}
        result = _classify_indicative_budget(conditional, {}, budget)
        self.assertEqual(result["status"], "conditional_offer")
        self.assertIsNone(result["indicative_price_compatible"])
        self.assertFalse(result["confirmed_budget_eligible"])

    def test_quarantine_and_publication_gates_are_independent(self):
        self.assertEqual(sum(bool(p["quarantine"]) for p in self.resolved.products.list_all()), 7)
        review = build_step6k_review(RESOLVED_PUBLIC_BETA_DIR)
        self.assertTrue(all(not c["is_active"] and not c["publication"]["eligible"] for c in review["candidates"]))
        self.assertTrue(all(not d["eligible"] for c in review["candidates"] for d in c["eligibility"].values()))
        self.assertTrue(all(source["decisions"]["public_display"]["status"] == "not_assessed"
                            for source in review["source_permissions"].values()))
        production = recommend_products("laptops", {"usage": "gaming", "budget": 70000}, repositories=self.resolved)
        self.assertEqual(production["recommendations"], [])
        with create_app(repositories=self.resolved).test_client() as client:
            request = {"category_id": "laptops", "answers": {"usage": "gaming", "budget": 70000}}
            response = client.post("/api/diagnostic/recommend", json=request)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json["summary"]["production_eligible_count"], 0)
            remote = client.post("/api/diagnostic/recommend", json=request, environ_base={"REMOTE_ADDR": "192.0.2.1"})
            self.assertEqual(remote.status_code, 403)
