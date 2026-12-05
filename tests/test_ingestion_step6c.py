"""Step 6C checks using synthetic evidence and an injected memory catalogue."""

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import asdict, dataclass, replace
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from app import create_app
from backend.data.catalog import CANONICAL_PRODUCTS
from backend.engine.budget_policy import compute_budget_tradeoff_adjustment
from backend.normalization.ingestion import dry_run
from backend.normalization.ingestion_cli import main
from backend.normalization.sources import FieldEvidence, RawProductRecord, SourcePolicy
from backend.repositories.in_memory import InMemoryProductRepository
from backend.repositories.provider import create_default_repositories


SOURCE_URL = "https://oem.example/india/synthetic"
CHECKED = "2026-12-05T10:00:00+05:30"
RETRIEVED = "2026-12-05T11:00:00+05:30"
OEM = SourcePolicy(
    "synthetic_oem", "fixture-only", frozenset({"inspect", "normalize", "publish"}),
    "Synthetic fixture authors", "Synthetic fixture review", "oem", True,
)
REFERENCE = SourcePolicy(
    "synthetic_reference", "CC-BY-SA-4.0", frozenset({"inspect", "normalize"}),
    "Synthetic reference authors", "Synthetic fixture review", upstream_reviewed=True,
)


@dataclass
class Adapter:
    policy: SourcePolicy
    items: list[RawProductRecord]

    def records(self):
        return iter(self.items)


LAPTOP = {
    "category": "laptops", "brand": "Lab Hardware", "model": "Fixture Laptop",
    "mpn": "FIX-LAP-IN-16", "gtin": "4006381333931", "region_code": "IN",
    "processor": "Fixture CPU", "gpu": "Fixture GPU", "ram_gb": "16 GB", "storage_gb": "1 TB",
    "display_size_in": 14, "resolution_label": "1920 x 1200", "refresh_hz": "60 Hz", "battery_wh": "60 Wh",
}
PHONE = {
    "category": "smartphones", "brand": "Lab Hardware", "model": "Fixture Phone",
    "mpn": "FIX-PHONE-IN-8", "region_code": "IN", "processor": "Fixture SoC",
    "ram_gb": 8, "storage_gb": 128, "display_size_in": 6.2, "resolution_label": "1080x2400",
    "refresh_hz": 120, "battery_mah": 5000, "camera_label": "Fixture camera",
}


def record(key, fields, *, exact=False, url=SOURCE_URL):
    evidence = {
        name: FieldEvidence(url, f"table.{name}", "exact_variant", CHECKED)
        for name, value in fields.items() if value is not None
    } if exact else {}
    return RawProductRecord(key, "r1", RETRIEVED, url, fields, evidence)


class IngestionFoundationTests(TestCase):
    def test_exact_record_and_field_provenance(self):
        first = record("laptop", LAPTOP, exact=True)
        corroboration = record("secondary", {**LAPTOP, "storage_gb": 1000}, url="https://ref.example/product")
        report = dry_run([Adapter(REFERENCE, [corroboration]), Adapter(OEM, [first])])
        item, = report["candidates"]
        self.assertEqual(item["identity_status"], "verified_exact_variant")
        self.assertTrue(item["publication"]["eligible"])
        self.assertEqual(item["identity"]["gtin"], "04006381333931")
        self.assertEqual(item["identity"]["region_code"], "IN")
        self.assertEqual(item["objective_specs"]["storage_gb"], 1000)
        self.assertEqual(item["objective_specs"]["resolution_width_px"], 1920)
        self.assertEqual(item["spec_field_states"]["battery_mah"], "not_applicable")
        proof, other = item["field_provenance"]["storage_gb"]
        self.assertEqual(proof["raw_value"], "1 TB")
        self.assertEqual(proof["source_url"], SOURCE_URL)
        self.assertEqual(proof["source_locator"], "table.storage_gb")
        self.assertEqual(proof["verified_at"], CHECKED)
        self.assertEqual(proof["attribution"], OEM.attribution)
        self.assertTrue(proof["selected"])
        self.assertFalse(other["selected"])
        self.assertEqual(item["field_provenance"]["resolution_height_px"][0]["scope"], "exact_variant")

    def test_provisional_and_ambiguous_keep_missing_values(self):
        provisional = record("phone", {**PHONE, "battery_mah": None, "verified": True})
        ambiguous = record("family", {**PHONE, "mpn": None, "ram_gb": "8 GB / 12 GB", "storage_gb": None})
        candidates = dry_run([Adapter(REFERENCE, [provisional, ambiguous])])["candidates"]
        by_status = {item["identity_status"]: item for item in candidates}
        self.assertEqual(set(by_status), {"provisional_spec_match", "ambiguous"})
        phone = by_status["provisional_spec_match"]
        family = by_status["ambiguous"]
        self.assertEqual(phone["spec_field_states"]["battery_mah"], "missing")
        self.assertEqual(phone["unmapped_fields"], ["verified"])
        self.assertIsNone(phone["objective_specs"]["battery_mah"])
        self.assertEqual(family["spec_field_states"]["ram_gb"], "invalid")
        self.assertEqual(family["spec_field_states"]["storage_gb"], "missing")
        self.assertIsNone(family["objective_specs"]["ram_gb"])
        self.assertEqual(family["price_field_state"], "missing")
        for field in ("rating", "review_count", "price", "evaluations"):
            self.assertIsNone(family[field])
        self.assertFalse(phone["publication"]["eligible"])

    def test_conflicting_variant_and_internal_spec_conflict_are_quarantined(self):
        original = record("phone", PHONE, exact=True)
        incompatible = record("other", {**PHONE, "ram_gb": 12, "resolution_height_px": 2440})
        payload = dry_run([Adapter(OEM, [original]), Adapter(REFERENCE, [incompatible])])
        item, = payload["candidates"]
        self.assertEqual(item["identity_status"], "conflicting")
        self.assertIn({"field": "ram_gb", "code": "conflicting_observations"}, item["quarantine"])
        self.assertIn({"field": "resolution_height_px", "code": "resolution_dimensions_disagree"}, item["quarantine"])
        self.assertEqual({p["normalized_value"] for p in item["field_provenance"]["ram_gb"]}, {8, 12})
        self.assertIsNone(item["objective_specs"]["ram_gb"])
        self.assertFalse(item["publication"]["eligible"])

    def test_gtin_does_not_promote_a_foreign_variant_or_validate_an_invalid_code(self):
        exact = record("laptop", LAPTOP, exact=True)
        foreign = record("foreign", {**LAPTOP, "region_code": "GB"}, exact=True)
        item, = dry_run([Adapter(OEM, [exact, foreign])])["candidates"]
        self.assertIn({"field": "region_code", "code": "conflicting_observations"}, item["quarantine"])
        self.assertIsNone(item["identity"]["region_code"])
        bad = record("bad", {**PHONE, "mpn": None, "gtin": "4006381333932"})
        candidate, = dry_run([Adapter(REFERENCE, [bad])])["candidates"]
        self.assertEqual(candidate["identity_field_states"]["gtin"], "invalid")
        self.assertEqual(candidate["identity_status"], "ambiguous")

    def test_rights_scope_and_share_alike_are_explicit(self):
        exact = record("phone", PHONE, exact=True)
        local_only = replace(OEM, allowed_operations=frozenset({"inspect", "normalize"}))
        item, = dry_run([Adapter(local_only, [exact])])["candidates"]
        self.assertEqual(item["identity_status"], "verified_exact_variant")
        self.assertIn("publication_rights_not_cleared", {i["code"] for i in item["publication"]["blockers"]})
        share_alike = replace(OEM, licence="CC BY-SA 4.0")
        item, = dry_run([Adapter(share_alike, [exact])])["candidates"]
        self.assertIn("share_alike_output_licence_required", {i["code"] for i in item["publication"]["blockers"]})
        covered, = dry_run([Adapter(share_alike, [exact])], publication_licence="CC-BY-SA-4.0")["candidates"]
        self.assertTrue(covered["publication"]["eligible"])
        family_only = replace(exact, evidence={**exact.evidence, "battery_mah": FieldEvidence(
            SOURCE_URL, "family.battery", "family", CHECKED,
        )})
        item, = dry_run([Adapter(OEM, [family_only])])["candidates"]
        self.assertTrue(item["publication"]["eligible"])
        self.assertIn({"code": "configuration_field_evidence_required", "field": "battery_mah"},
                      item["publication"]["withheld_fields"])

    def test_duplicate_order_and_reretrieval_replay(self):
        first = record("phone", PHONE, exact=True)
        second = record("laptop", LAPTOP, exact=True)
        one = dry_run([Adapter(OEM, [first, second, first])])
        two = dry_run([Adapter(OEM, [second, first, first])])
        self.assertEqual(one, two)
        self.assertEqual(len(one["duplicate_record_keys"]), 1)
        reread = replace(first, retrieved_at="2026-12-05T12:00:00+05:30")
        replay = dry_run([Adapter(OEM, [second, reread, reread])])
        self.assertEqual(one["run_key"], replay["run_key"])
        changed = dry_run([Adapter(OEM, [second, replace(first, revision="r2"), first])])
        self.assertNotEqual(one["run_key"], changed["run_key"])
        self.assertEqual(len(changed["candidates"]), 2)

    def test_unverified_gtin_is_withheld_when_exact_mpn_is_established(self):
        exact = record("laptop", LAPTOP, exact=True)
        evidence = {field: item for field, item in exact.evidence.items() if field != "gtin"}
        candidate, = dry_run([Adapter(OEM, [replace(exact, evidence=evidence)])])["candidates"]
        self.assertEqual(candidate["identity_status"], "verified_exact_variant")
        self.assertTrue(candidate["publication"]["eligible"])
        self.assertIn({"code": "exact_field_evidence_required", "field": "gtin"}, candidate["publication"]["withheld_fields"])

    def test_denied_adapter_is_not_read(self):
        class Denied:
            policy = replace(REFERENCE, allowed_operations=frozenset({"inspect"}))

            def records(self):
                raise AssertionError("a denied adapter was opened")

        report = dry_run([Denied()])
        self.assertEqual(report["records_inspected"], 0)
        self.assertEqual(report["denied_sources"], [{
            "source_id": REFERENCE.source_id, "code": "normalization_not_permitted",
        }])

    def test_local_cli_is_read_only_and_replays(self):
        exact = record("laptop", LAPTOP, exact=True)
        manifest = {"sources": [{
            "policy": {**asdict(OEM), "allowed_operations": sorted(OEM.allowed_operations)},
            "records": [asdict(exact)],
        }]}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.json"
            original = json.dumps(manifest)
            path.write_text(original, encoding="utf-8")
            outputs = []
            for _ in range(2):
                with redirect_stdout(StringIO()) as output:
                    self.assertEqual(main([str(path)]), 0)
                outputs.append(output.getvalue())
            self.assertEqual(outputs[0], outputs[1])
            self.assertEqual(json.loads(outputs[0])["mode"], "dry_run")
            self.assertEqual(path.read_text(encoding="utf-8"), original)
            self.assertEqual(list(Path(directory).iterdir()), [path])
            manifest["sources"][0]["records"] *= 11
            path.write_text(json.dumps(manifest), encoding="utf-8")
            with redirect_stderr(StringIO()) as error:
                self.assertEqual(main([str(path)]), 2)
            self.assertNotIn(SOURCE_URL, error.getvalue())


class MissingCatalogueDataTests(TestCase):
    def test_sparse_external_product_through_existing_endpoints(self):
        demo = next(product for product in CANONICAL_PRODUCTS if product["category"] == "laptops")
        unknown = {
            **demo, "id": "synthetic-sparse", "model": "Unpriced Fixture", "full_name": "Lab Unpriced Fixture",
            "price": None, "reference_price_inr": None, "rating": None, "review_count": None,
            "is_demo": False, "data_origin": "external", "spec_verification": "unverified",
            "objective_specs": {"ram_gb": 8},
            "spec_field_states": {"ram_gb": "present", "storage_gb": "missing", "battery_wh": "missing"},
            "capabilities": {}, "evaluations": None, "purchase_url": None,
        }
        for key in ("review_count", "reference_price_inr"):
            del unknown[key]
        repositories = replace(create_default_repositories(), products=InMemoryProductRepository([unknown, demo]))
        client = create_app(repositories).test_client()
        for query in ("", "Unpriced Fixture", "Unpricd"):
            response = client.get("/api/search", query_string={"q": query})
            self.assertEqual(response.status_code, 200)
            self.assertIn("synthetic-sparse", [item["id"] for item in response.get_json()["exact_matches"]])
        catalogue = client.get("/api/products", query_string={"q": "Fixture", "category": "laptops"})
        self.assertEqual(catalogue.status_code, 200)
        detail = client.get("/api/products/synthetic-sparse").get_json()
        self.assertIsNone(detail["product"]["price"])
        self.assertIsNone(detail["product"]["rating"])
        self.assertFalse(detail["best_time_to_buy"]["has_sufficient_history"])
        comparison = client.post("/api/compare", json={
            "product_a_id": unknown["id"], "product_b_id": demo["id"], "answers": {"priority": "value"},
        })
        self.assertEqual(comparison.status_code, 200)
        self.assertIn("Price unavailable", comparison.get_data(as_text=True))
        discoveries = client.get("/api/discoveries")
        self.assertEqual(discoveries.status_code, 200)
        self.assertNotIn("synthetic-sparse", discoveries.get_data(as_text=True))
        recommendations = client.post("/api/recommend", json={"category_id": "laptops", "answers": {}})
        self.assertEqual(recommendations.status_code, 200)
        self.assertNotIn("synthetic-sparse", recommendations.get_data(as_text=True))

    def test_empty_recommendations_report_missing_evidence(self):
        demo = next(product for product in CANONICAL_PRODUCTS if product["category"] == "laptops")
        sparse = {
            **demo, "is_demo": False, "data_origin": "external", "spec_verification": "verified",
            "objective_specs": {}, "evaluations": None, "capabilities": {}, "spec_field_states": {},
            "price": None, "rating": None, "review_count": None,
        }
        repositories = replace(create_default_repositories(), products=InMemoryProductRepository([sparse]))
        result = create_app(repositories).test_client().post(
            "/api/recommend", json={"category_id": "laptops", "answers": {}},
        ).get_json()
        self.assertEqual(result["recommendations"], [])
        self.assertEqual(result["matched_count"], 0)
        self.assertIn("verified product evidence", result["fallback"]["message"])
        preview = create_app(repositories).test_client().post("/api/recommend", json={
            "category_id": "laptops",
            "answers": {"require_dedicated_gpu": True},
            "include_relaxed_alternatives": True,
        }).get_json()["fallback"]
        self.assertTrue(preview["triggered"])
        self.assertEqual(preview["relaxed_alternatives"], [])
        self.assertEqual(preview["near_match_count"], 0)
        fit = compute_budget_tradeoff_adjustment(None, 70000, 75000, budget_strict=False)
        self.assertIsNone(fit["price_delta"])
        self.assertIsNone(fit["within_permitted"])
