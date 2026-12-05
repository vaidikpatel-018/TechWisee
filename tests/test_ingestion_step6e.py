"""Configuration identity, permissions and capability eligibility regressions."""

from dataclasses import replace
from unittest import TestCase

from backend.engine.constraints import extract_constraints
from backend.engine.explanations import build_product_explanation
from backend.normalization.ingestion import dry_run
from backend.normalization.sources import ConfigurationReview, FieldEvidence, PermissionDecision, RetailListingEvidence
from test_ingestion_step6c import Adapter, CHECKED, LAPTOP, OEM, PHONE, RETRIEVED, SOURCE_URL, record


def phone_configuration(key="phone", *, storage=256, reviewed=True, resolved=True):
    fields = {**PHONE, "mpn": None, "storage_gb": storage,
              "product_family": "Fixture Phone Series", "manufacturer_model": "FIX-PH-IN"}
    evidence = {name: FieldEvidence(SOURCE_URL, f"configuration.{name}", "configuration", CHECKED)
                for name, value in fields.items() if value is not None}
    evidence["processor"] = replace(evidence["processor"], scope="family")
    review = ConfigurationReview(resolved, "India model and memory configuration checked against OEM reference",
                                 evidence["region_code"]) if reviewed else None
    return replace(record(key, fields), evidence=evidence, configuration_review=review)


class IngestionEligibilityTests(TestCase):
    def candidate(self, item, policy=OEM, **context):
        item, = dry_run([Adapter(policy, [item])], **context)["candidates"]
        return item

    def test_manufacturer_verified_configuration_can_be_discovered_without_retail_identity(self):
        item = self.candidate(phone_configuration())
        self.assertEqual(item["configuration_identity"]["status"], "verified_configuration")
        self.assertEqual(item["retail_identity_status"], "ambiguous")
        self.assertIsNone(item["identity"]["mpn"])
        self.assertIsNone(item["identity"]["gtin"])
        caps = item["eligibility"]
        for capability in ("search_and_discovery", "product_detail", "specification_comparison"):
            self.assertTrue(caps[capability]["eligible"], caps[capability]["blockers"])
        self.assertIn("insufficient_weighted_evidence", {b["code"] for b in caps["personalized_recommendations"]["blockers"]})
        self.assertFalse(caps["retailer_offer_matching"]["eligible"])
        self.assertFalse(caps["price_movement_tracking"]["eligible"])

    def test_unresolved_regional_differences_and_unreviewed_legacy_evidence_stay_staged(self):
        for reviewed, resolved, code in (
            (True, False, "material_regional_differences_unresolved"),
            (False, True, "configuration_identity_not_verified"),
        ):
            with self.subTest(reviewed=reviewed):
                item = self.candidate(phone_configuration(reviewed=reviewed, resolved=resolved))
                self.assertEqual(item["configuration_identity"]["status"], "unresolved")
                self.assertIn(code, {b["code"] for b in item["eligibility"]["product_detail"]["blockers"]})

    def test_distinct_storage_configurations_and_deterministic_replay(self):
        a, b = phone_configuration("small", storage=128), phone_configuration("large", storage=512)
        first = dry_run([Adapter(OEM, [a, b, a])])
        second = dry_run([Adapter(OEM, [b, a, a])])
        self.assertEqual(first, second)
        self.assertEqual(len(first["duplicate_record_keys"]), 1)
        self.assertEqual({row["objective_specs"]["storage_gb"] for row in first["candidates"]}, {128, 512})
        self.assertEqual(len({row["configuration_identity"]["key"] for row in first["candidates"]}), 2)
        later = replace(a, retrieved_at="2026-12-06T08:00:00+05:30")
        self.assertEqual(first["run_key"], dry_run([Adapter(OEM, [b, later, later])])["run_key"])

    def test_optional_battery_and_refresh_do_not_block_catalogue(self):
        fields = {**LAPTOP, "battery_wh": None, "refresh_hz": None}
        item = self.candidate(record("laptop", fields, exact=True))
        self.assertEqual(item["configuration_identity"]["status"], "verified_configuration")
        self.assertTrue(item["eligibility"]["specification_comparison"]["eligible"])
        for field in ("battery_wh", "refresh_hz"):
            self.assertIsNone(item["objective_specs"][field])
            self.assertIn(field, item["specification_completeness"]["schema_required_missing_or_invalid"])

    def test_extra_specs_are_withheld_when_only_an_unverified_identifier_links_the_row(self):
        first = record("laptop", {**LAPTOP, "battery_wh": None}, exact=True)
        second = record("other", {"category": "laptops", "brand": LAPTOP["brand"], "region_code": "IN",
                                  "mpn": LAPTOP["mpn"], "battery_wh": 75})
        second = replace(second, evidence={"battery_wh": FieldEvidence(SOURCE_URL, "battery", "configuration", CHECKED)})
        item, = dry_run([Adapter(OEM, [first, second])])["candidates"]
        self.assertTrue(item["publication"]["eligible"])
        self.assertNotIn("battery_wh", item["publication"]["approved_fields"])
        observation = next(entry for entry in item["field_provenance"]["battery_wh"] if entry["selected"])
        self.assertFalse(observation["bound_to_configuration"])

    def test_missing_mandatory_battery_evidence_and_strict_budget_report_unknown(self):
        record_without_capacity = record("laptop", {**LAPTOP, "battery_wh": None}, exact=True)
        item = self.candidate(record_without_capacity,
                              answers={"battery_need": "critical", "budget": 70000},
                              mandatory_flags={"battery_need": True, "budget": True})
        self.assertTrue(item["eligibility"]["product_detail"]["eligible"])
        rec = item["eligibility"]["personalized_recommendations"]
        self.assertFalse(rec["eligible"])
        self.assertEqual({b["field"] for b in rec["blockers"] if b["code"] == "requirement_unknown"},
                         {"battery_need", "budget"})
        self.assertIsNone(item["price"])

    def test_missing_gpu_state_cannot_satisfy_dedicated_requirement_using_stale_compat_value(self):
        product = {"category": "laptops", "specs": {"gpu_label": "RTX 5050"},
                   "spec_field_states": {"gpu": "missing"}}
        constraint, = extract_constraints("laptops", {"require_dedicated_gpu": True}, {}, {})
        self.assertEqual(constraint["eval_fn"](product, {})[0], "unknown")

    def test_rights_decisions_are_independent_of_config_verification(self):
        decision = PermissionDecision("allowed", "https://oem.example/terms", "Bounded local fixture use")
        rights = {"local_storage": decision, "normalization": decision,
                  "public_display": replace(decision, status="uncertain", rationale="Display scope pending"),
                  "redistribution": replace(decision, status="denied", rationale="Fixture export prohibited")}
        item = self.candidate(phone_configuration(), replace(OEM, permissions=rights))
        self.assertEqual(item["configuration_identity"]["status"], "verified_configuration")
        self.assertFalse(item["eligibility"]["product_detail"]["eligible"])
        self.assertIn("publication_rights_not_cleared", {b["code"] for b in item["publication"]["blockers"]})
        rights["public_display"] = decision
        policy = replace(OEM, permissions=rights)
        report = dry_run([Adapter(policy, [phone_configuration()])])
        self.assertTrue(report["candidates"][0]["publication"]["eligible"])
        self.assertEqual(report["source_permissions"][OEM.source_id]["decisions"]["redistribution"]["status"], "denied")

    def test_conflicting_defining_spec_stays_quarantined(self):
        first = phone_configuration()
        second = replace(first, revision="r2", fields={**first.fields, "processor": "Different SoC"})
        item, = dry_run([Adapter(OEM, [first, second])])["candidates"]
        self.assertEqual(item["configuration_identity"]["status"], "conflicting")
        self.assertFalse(item["eligibility"]["search_and_discovery"]["eligible"])
        self.assertIsNone(item["objective_specs"]["processor"])
        self.assertIn({"code": "conflicting_observations", "field": "processor"}, item["quarantine"])

    def test_offers_and_price_movement_require_checked_exact_listing_and_comparable_observations(self):
        laptop = record("laptop", LAPTOP, exact=True)
        listing = RetailListingEvidence("Fixture store", "listing", "Fixture seller", "new", "mpn", LAPTOP["mpn"],
                                        FieldEvidence(SOURCE_URL, "retail identifier", "exact_variant", RETRIEVED),
                                        {CHECKED: 60000})
        item = self.candidate(replace(laptop, retail_listing=listing))
        self.assertTrue(item["eligibility"]["retailer_offer_matching"]["eligible"])
        self.assertFalse(item["eligibility"]["price_movement_tracking"]["eligible"])
        updated = replace(listing, observed_inr={CHECKED: 60000, RETRIEVED: 59000})
        item = self.candidate(replace(laptop, retail_listing=updated))
        self.assertTrue(item["eligibility"]["price_movement_tracking"]["eligible"])
        item = self.candidate(replace(laptop, retail_listing=replace(updated, identifier="SOME-OTHER-PART")))
        self.assertFalse(item["eligibility"]["retailer_offer_matching"]["eligible"])
        self.assertFalse(item["eligibility"]["price_movement_tracking"]["eligible"])

    def test_external_explanations_skip_absent_battery_and_gpu_evidence(self):
        product = {"is_demo": False, "brand": "Fixture", "category": "laptops",
                   "specs": {"gpu_label": "Unknown GPU", "gpu_score": 9, "battery_hours": 14},
                   "spec_field_states": {"gpu": "missing", "battery_hours": "missing"},
                   "highlights": ["Fast gaming", "All-day battery"]}
        result = build_product_explanation("laptops", product, {"usage": "gaming"}, {}, {}, {}, {}, {})
        self.assertEqual(result, {"reasons": [], "compromise_note": None})
        product["specs"]["battery_hours"] = 4
        result = build_product_explanation("laptops", product, {"usage": "office"}, {}, {}, {}, {}, {})
        self.assertIsNone(result["compromise_note"])
