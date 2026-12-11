"""Step 8F.2 offline regressions for capability-based publication, granular permissions, and real-only mode."""

from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest import SkipTest, TestCase
from unittest.mock import patch

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import create_app
from backend.categories.registry import CATEGORIES
from backend.data.catalog import CANONICAL_PRODUCTS
from backend.data.compat import EXTERNAL_CAPABILITY_VERSION, EXTERNAL_CATALOGUE_METADATA, EXTERNAL_CATALOGUE_VERSION
from backend.db.config import DatabaseConfigurationError
from backend.db.external_ingestion import ExternalIngestionError, apply_catalogue
from backend.db.models import Brand, Category, DataSource, IngestionRun, PriceObservation, ProductFamily, ProductVariant, Retailer, RetailerOffer
from backend.engine.recommender import recommend_products
from backend.normalization.external_catalogue import map_catalogue, mapping_preview
from backend.normalization.ingestion import dry_run
from backend.normalization.public_beta_adapter import DEFAULT_PUBLIC_BETA_DIR, RESOLVED_PUBLIC_BETA_DIR, run_public_beta_dry_run
from backend.normalization.public_beta_integration import INTEGRATION_PUBLIC_BETA_DIR
from backend.normalization.sources import FieldEvidence, PermissionDecision, RawProductRecord, RetailListingEvidence, SourcePolicy
from backend.repositories.in_memory import InMemoryOfferRepository, InMemoryPriceHistoryRepository, InMemoryProductRepository
from backend.repositories.postgres import PostgreSQLOfferRepository, PostgreSQLPriceHistoryRepository, PostgreSQLProductRepository
from backend.repositories.provider import REAL_ONLY_CATALOGUE_MODE, RepositoryContainer, create_configured_repositories, create_default_repositories
from test_external_ingestion_step6k import exact, mapped, sqlite_fixture
from test_ingestion_step6c import Adapter, CHECKED, LAPTOP, OEM, RETRIEVED, SOURCE_URL, record


FUTURE_EXPIRY = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
PAST_EXPIRY = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
REVIEWED_AT = "2026-12-01T10:00:00+05:30"


def granular_decision(status="allowed", *, field_scope=(), reviewer="step8f2-reviewer", expires_at=FUTURE_EXPIRY):
    return PermissionDecision(
        status=status,
        evidence_url=SOURCE_URL,
        rationale=f"Synthetic {status} audit decision",
        field_scope=field_scope,
        reviewer=reviewer,
        reviewed_at=REVIEWED_AT,
        expires_at=expires_at if status == "allowed" else None,
    )


def granular_policy(
    *,
    source_id="fixture-oem",
    factual="allowed",
    first_party="allowed",
    redistribution="denied",
    commercial="not_assessed",
    media="denied",
    editorial="not_assessed",
    field_scope=(),
    expires_at=FUTURE_EXPIRY,
    extra=None,
):
    perms = {
        "retrieval": granular_decision("allowed"),
        "local_storage": granular_decision("allowed"),
        "normalization": granular_decision("allowed"),
        "factual_spec_citation": granular_decision(factual, field_scope=field_scope, expires_at=expires_at),
        "first_party_catalog_display": granular_decision(first_party, field_scope=field_scope, expires_at=expires_at),
        "third_party_redistribution": granular_decision(redistribution, expires_at=expires_at),
        "commercial_offers": granular_decision(commercial, expires_at=expires_at),
        "media": granular_decision(media, expires_at=expires_at),
        "editorial_content": granular_decision(editorial, expires_at=expires_at),
    }
    if extra:
        perms.update(extra)
    return replace(OEM, source_id=source_id, policy_reference=SOURCE_URL, permissions=perms)


def rich_laptop_entry(key="step8f2-rich", *, exact_retail=False, gtin=None, **changes):
    base = {
        **LAPTOP,
        "gtin": gtin,
        "weight_kg": 1.4,
        "width_mm": 315,
        "length_mm": 234,
        "thickness_mm": 17,
        "battery_hours": 11,
        **changes,
    }
    scope = "exact_variant" if exact_retail else "configuration"
    evidence = {
        name: FieldEvidence(SOURCE_URL, f"spec_table.{name}", scope, CHECKED)
        for name, value in base.items()
        if value is not None
    }
    return RawProductRecord(key, "r1", RETRIEVED, SOURCE_URL, base, evidence)


def sparse_laptop_entry(key="step8f2-sparse"):
    base = {
        **LAPTOP,
        "gtin": None,
        "model": f"Browse Only {key}",
        "mpn": f"MPN-{key.upper()}",
    }
    evidence = {
        name: FieldEvidence(SOURCE_URL, f"spec_table.{name}", "configuration", CHECKED)
        for name, value in base.items()
        if value is not None
    }
    return RawProductRecord(key, "r1", RETRIEVED, SOURCE_URL, base, evidence)


class _SqliteSessionMgr:
    def __init__(self, engine):
        self.engine = engine

    def read_session(self):
        return Session(self.engine)

    def close_request_session(self, _error):
        pass


class Step8F2CapabilityPublicationTests(TestCase):
    def setUp(self):
        self.engine = sqlite_fixture()
        self.addCleanup(self.engine.dispose)
        self.mgr = _SqliteSessionMgr(self.engine)

    def _seed_demo_laptop(self):
        with Session(self.engine) as s, s.begin():
            src = DataSource(
                source_key="demo-seed", display_name="Demo Catalogue",
                source_kind="demo_seed", default_data_origin="demo", trust_tier="unverified",
            )
            s.add(src)
            s.flush()
            run = IngestionRun(
                source_id=src.id, run_key="demo-seed-run", run_type="demo_seed",
                status="completed", schema_version="step2b_v1",
            )
            s.add(run)
            if s.get(Category, "laptops") is None:
                s.add(Category(id="laptops", name="Laptops", slug="laptops", display_order=1, active_schema_version="step2b_v1"))
            brand = Brand(slug="demo-brand", canonical_name="DemoBrand", aliases=[])
            s.add(brand)
            s.flush()
            fam = ProductFamily(
                id="fam-demo-1", category_id="laptops", brand_id=brand.id,
                family_name="DemoBook", normalized_name="demobook",
            )
            s.add(fam)
            s.flush()
            s.add(ProductVariant(
                id="demo-lap-1", category_id="laptops", brand_id=brand.id, family_id=fam.id,
                primary_source_id=src.id, created_by_run_id=run.id, last_ingestion_run_id=run.id,
                model="DemoBook 14", full_name="DemoBrand DemoBook 14",
                image_path="/static/images/cat-laptops.jpg", internal_dedup_key="demo-lap-1",
                is_demo=True, data_origin="demo", is_active_in_catalog=True,
                variant_identity_status="unverified_demo", spec_verification="unverified",
                reference_price_verification="unverified", rating_verification="unverified",
                schema_version="step2b_v1", schema_normalization_level="detailed_schema_mapped",
                objective_specs={"ram_gb": 16, "storage_gb": 512},
                spec_field_states={"ram_gb": "present", "storage_gb": "present"},
                highlights=["Demo strength"], caveats=[],
            ))

    def _write(self, candidates, mode="stage"):
        with Session(self.engine) as s, s.begin():
            return apply_catalogue(s, candidates, mode=mode)

    def _repos(self, *, catalogue_mode="default"):
        return RepositoryContainer(
            products=PostgreSQLProductRepository(self.mgr, catalogue_mode=catalogue_mode),
            offers=PostgreSQLOfferRepository(self.mgr, catalogue_mode=catalogue_mode),
            price_history=PostgreSQLPriceHistoryRepository(self.mgr, catalogue_mode=catalogue_mode),
        )

    def _client(self, *, catalogue_mode="default"):
        return create_app(self._repos(catalogue_mode=catalogue_mode)).test_client()

    def test_1_and_2_cleared_factual_listing_without_price_photo_offer_or_redistribution(self):
        # Clear factual_spec_citation + first_party_catalog_display, explicitly deny third_party_redistribution
        src = granular_policy(redistribution="denied")
        first = rich_laptop_entry("lap-a", mpn="FIX-IN-MPN-A", model="Factual Laptop A")
        second = rich_laptop_entry("lap-b", mpn="FIX-IN-MPN-B", model="Factual Laptop B", ram_gb="32 GB")
        report = dry_run([Adapter(src, [first, second])])
        cands, unrep = map_catalogue(report)
        self.assertEqual(unrep, [])
        preview = mapping_preview(cands, unrep)
        self.assertEqual((preview["can_stage"], preview["can_activate"]), (2, 2))

        cand_by_mpn = {c.values["mpn"]: c for c in cands}
        cand_a, cand_b = cand_by_mpn["FIX-IN-MPN-A"], cand_by_mpn["FIX-IN-MPN-B"]
        # Configuration verified via MPN without GTIN; retail identity remains provisional
        self.assertEqual(cand_a.snapshot["configuration"]["status"], "verified_configuration")
        self.assertEqual(cand_a.values["mpn"], "FIX-IN-MPN-A")
        self.assertIsNone(cand_a.values["gtin_14"])
        self.assertEqual(cand_a.values["variant_identity_status"], "provisional_spec_match")
        caps = cand_a.snapshot["publication_capabilities"]
        self.assertTrue(caps["search_and_discovery"])
        self.assertTrue(caps["product_detail"])
        self.assertTrue(caps["objective_specifications"])
        self.assertTrue(caps["specification_comparison"])
        self.assertTrue(caps["personalized_recommendations"])
        self.assertFalse(caps["verified_budget_recommendations"])
        self.assertFalse(caps["verified_current_prices"])
        self.assertFalse(caps["retailer_offer_matching"])
        self.assertFalse(caps["retailer_purchase_links"])
        self.assertFalse(caps["product_image"])
        self.assertFalse(caps["editorial_evaluations"])
        self.assertFalse(caps["third_party_redistribution"])

        self.assertEqual(self._write(cands, "stage")["inserted"], 2)
        self.assertEqual(self._write(cands, "activate")["activated"], 2)

        client = self._client()
        detail = client.get(f"/api/products/{cand_a.variant_id}").get_json()["product"]
        self.assertIsNone(detail["price"])
        self.assertIsNone(detail["reference_price_inr"])
        self.assertIsNone(detail["purchase_url"])
        self.assertIsNone(detail["rating"])
        self.assertEqual(detail["highlights"], [])
        self.assertEqual(detail["image"], CATEGORIES["laptops"]["image"])
        self.assertTrue(detail["publication"]["capabilities"]["search_and_discovery"])
        self.assertFalse(detail["publication"]["capabilities"]["third_party_redistribution"])
        self.assertEqual(client.get(f"/api/search?q=Factual%20Laptop%20A").get_json()["exact_matches"][0]["id"], cand_a.variant_id)
        cmp_resp = client.post("/api/compare", json={"product_a_id": cand_a.variant_id, "product_b_id": cand_b.variant_id})
        self.assertEqual(cmp_resp.status_code, 200)
        self.assertEqual(cmp_resp.get_json()["rows"][0]["value_a"], "Price unavailable")

    def test_3_and_4_unresolved_or_conflicting_permissions_fail_closed(self):
        # Missing factual_spec_citation when first_party_catalog_display is allowed fails closed
        missing_factual = replace(
            OEM,
            source_id="src-no-factual",
            policy_reference=SOURCE_URL,
            permissions={
                "local_storage": granular_decision("allowed"),
                "normalization": granular_decision("allowed"),
                "first_party_catalog_display": granular_decision("allowed"),
            },
        )
        # Explicit public_display=denied overrides first_party_catalog_display=allowed
        conflicting = granular_policy(
            source_id="src-conflict",
            extra={"public_display": granular_decision("denied")},
        )
        # Unverified non-publishing OEM / corroboration / HTTPS accessibility never infers factual display permission
        inferred_oem = replace(OEM, source_id="src-oem-noperms", kind="oem", upstream_reviewed=False, allowed_operations=frozenset({"inspect", "normalize"}))
        inferred_ref = SourcePolicy(
            "src-ref-public", "MIT", frozenset({"inspect", "normalize"}), "Ref", SOURCE_URL,
            kind="reference", upstream_reviewed=True,
            permissions={
                "local_storage": granular_decision("allowed"),
                "normalization": granular_decision("allowed"),
            },
        )
        corrob = dry_run([
            Adapter(inferred_oem, [rich_laptop_entry("c1")]),
            Adapter(inferred_ref, [rich_laptop_entry("c2")]),
        ])
        corrob_cands, _ = map_catalogue(corrob)
        self.assertTrue(corrob_cands[0].activation_blockers)
        self.assertEqual(mapping_preview(corrob_cands, [])["can_activate"], 0)
        for src in (
            granular_policy(source_id="src-unres-fc", factual="not_assessed"),
            granular_policy(source_id="src-unres-fp", first_party="not_assessed"),
            missing_factual,
            conflicting,
        ):
            with self.subTest(source=src.source_id):
                cands, _ = map_catalogue(dry_run([Adapter(src, [rich_laptop_entry()])]))
                self.assertTrue(cands[0].activation_blockers)
                self.assertEqual(mapping_preview(cands, [])["can_activate"], 0)

    def test_5_6_and_7_quarantine_unverified_config_and_missing_required_stay_blocked(self):
        src = granular_policy()
        # Quarantined conflict
        q1 = rich_laptop_entry("q1", battery_wh="60 Wh")
        q2 = replace(q1, external_record_key="q2", revision="r2", fields={**q1.fields, "battery_wh": "70 Wh"})
        q_cands, _ = map_catalogue(dry_run([Adapter(src, [q1, q2])]))
        self.assertIn("unresolved_quarantine", q_cands[0].activation_blockers)
        # Unverified configuration (family evidence only, no review)
        unverified_rec = replace(
            rich_laptop_entry("unv"),
            evidence={k: replace(v, scope="family") for k, v in rich_laptop_entry("unv").evidence.items()},
        )
        unv_cands, _ = map_catalogue(dry_run([Adapter(src, [unverified_rec])]))
        self.assertIn("configuration_identity_not_verified", unv_cands[0].activation_blockers)
        # Missing required specification
        missing_req = rich_laptop_entry("miss-req", battery_wh=None)
        miss_cands, _ = map_catalogue(dry_run([Adapter(src, [missing_req])]))
        self.assertIn("required_spec_without_public_configuration_evidence:battery_wh", miss_cands[0].activation_blockers)

    def test_8_restricted_optional_fields_remain_hidden_while_listing_succeeds(self):
        # field_scope clears identity + required_specs, omitting optional weight_kg / battery_hours / width_mm
        scoped = granular_policy(field_scope=("identity", "required_specs"))
        item, = map_catalogue(dry_run([Adapter(scoped, [rich_laptop_entry("scoped-1")])]))[0]
        self.assertFalse(item.activation_blockers)
        self.assertNotIn("weight_kg", item.public_values["objective_specs"])
        self.assertNotIn("battery_hours", item.public_values["objective_specs"])
        self.assertEqual(item.public_values["objective_specs"]["ram_gb"], 16)
        self._write([item], "stage")
        self._write([item], "activate")
        prod = self._repos().products.get_by_id(item.variant_id)
        self.assertEqual(prod["objective_specs"]["ram_gb"], 16)
        self.assertNotIn("weight_kg", prod["objective_specs"])
        self.assertEqual(prod["spec_field_states"]["weight_kg"], "missing")

    def test_9_10_and_11_recommendation_gates_browse_only_spec_only_and_budget_exclusion(self):
        src_no_offer = granular_policy()
        # 9. Browse-only sparse laptop (passes required specs for listing, but coverage < 0.50 -> rec blocked)
        sparse_cand, = map_catalogue(dry_run([Adapter(src_no_offer, [sparse_laptop_entry()])]))[0]
        self.assertFalse(sparse_cand.activation_blockers)
        self.assertFalse(sparse_cand.snapshot["publication_capabilities"]["personalized_recommendations"])
        # Also prepare a rich product that we explicitly keep browse-only via publication capability flag
        rich_cand, = map_catalogue(dry_run([Adapter(src_no_offer, [rich_laptop_entry("rich-rec")])]))[0]
        self.assertTrue(rich_cand.snapshot["publication_capabilities"]["personalized_recommendations"])

        # Clear priced exact-variant product with commercial_offers allowed
        src_with_offer = granular_policy(source_id="src-offer", commercial="allowed")
        listing = RetailListingEvidence(
            "Verified Store", "L-100", "Official Seller", "new", "mpn", "PRICED-MPN-1",
            FieldEvidence(SOURCE_URL, "retailer.sku", "exact_variant", CHECKED),
            {CHECKED: 65000},
        )
        priced_entry = replace(
            rich_laptop_entry("priced-ok", model="Priced Laptop", mpn="PRICED-MPN-1", exact_retail=True),
            retail_listing=listing,
        )
        priced_cand, = map_catalogue(dry_run([Adapter(src_with_offer, [priced_entry])]))[0]
        self.assertTrue(priced_cand.snapshot["publication_capabilities"]["verified_budget_recommendations"])

        self._write([sparse_cand, rich_cand, priced_cand], "stage")
        self._write([sparse_cand, rich_cand, priced_cand], "activate")

        # Mark sparse explicitly browse-only AND verify a rich browse-only flag exclusion too
        repos = self._repos()
        rec_no_budget = recommend_products("laptops", {"usage": "programming"}, {}, limit=20, repositories=repos)
        ids_no_budget = {item["id"] for item in rec_no_budget["recommendations"]}
        self.assertNotIn(sparse_cand.variant_id, ids_no_budget)  # 9. browse-only excluded
        self.assertIn(rich_cand.variant_id, ids_no_budget)       # 10. cleared unpriced allowed when no budget
        self.assertIn(priced_cand.variant_id, ids_no_budget)

        # Flip rich_cand to browse-only in DB metadata -> must stay browse-only & excluded from recommendations
        with Session(self.engine) as s, s.begin():
            var = s.get(ProductVariant, rich_cand.variant_id)
            meta = dict(var.migration_meta)
            ext = dict(meta[EXTERNAL_CATALOGUE_METADATA])
            ext["capabilities"] = {**ext["capabilities"], "personalized_recommendations": False}
            meta[EXTERNAL_CATALOGUE_METADATA] = ext
            var.migration_meta = meta
        rec_browse_rich = recommend_products("laptops", {"usage": "programming"}, {}, limit=20, repositories=repos)
        self.assertNotIn(rich_cand.variant_id, {item["id"] for item in rec_browse_rich["recommendations"]})
        self.assertIsNotNone(repos.products.get_by_id(rich_cand.variant_id))

        # 11. Budget-constrained queries exclude unpriced and unverified-price external products
        unpriced_with_mrp = {
            **repos.products.get_by_id(rich_cand.variant_id),
            "price": 55000,
            "reference_price_inr": 55000,
            "reference_price_type": "official_mrp",
            "reference_price_verification": "unverified",
            "publication": {"eligible": True, "capabilities": {**rich_cand.snapshot["publication_capabilities"]}},
        }
        rec_flex_budget = recommend_products(
            "laptops", {"usage": "programming", "budget": 70000}, {"budget": False},
            candidate_products=[unpriced_with_mrp],
        )
        self.assertEqual(rec_flex_budget["recommendations"], [])
        rec_strict_budget = recommend_products(
            "laptops", {"usage": "programming", "budget": 70000}, {"budget": True},
            candidate_products=[unpriced_with_mrp],
        )
        self.assertEqual(rec_strict_budget["recommendations"], [])

    def test_19_authoritative_permission_revocation_overrides_stale_cached_capabilities(self):
        self._seed_demo_laptop()
        src = granular_policy(source_id="src-auth-rev", commercial="allowed", editorial="not_assessed", media="denied")
        listing = RetailListingEvidence(
            "Auth Revoke Store", "RET-REV-1", "Official Brand Store", "new", "mpn", "MPN-AUTH-REV-1",
            FieldEvidence(SOURCE_URL, "retailer.sku", "exact_variant", CHECKED),
            {CHECKED: 65000},
        )
        entry = replace(
            rich_laptop_entry("auth-rev", model="Auth Revoke Laptop", mpn="MPN-AUTH-REV-1", exact_retail=True),
            retail_listing=listing,
        )
        cand, = map_catalogue(dry_run([Adapter(src, [entry])]))[0]
        self.assertEqual(self._write([cand], "stage")["inserted"], 1)
        self.assertEqual(self._write([cand], "activate")["activated"], 1)

        now = datetime.now(timezone.utc)
        with Session(self.engine) as s, s.begin():
            var = s.get(ProductVariant, cand.variant_id)
            var.reference_price_amount = Decimal("65000.00")
            var.reference_price_currency = "INR"
            var.reference_price_type = "official_mrp"
            var.reference_price_origin = "external"
            var.reference_price_verification = "verified"
            var.purchase_url = "https://example.com/auth-rev-offer"
            ret = Retailer(
                slug="auth-rev-store", display_name="Auth Revoke Store",
                integration_mode="authorized_api", is_active=True,
            )
            s.add(ret)
            s.flush()
            offer = RetailerOffer(
                variant_id=var.id, retailer_id=ret.id, source_id=var.primary_source_id,
                created_by_run_id=var.created_by_run_id, ingestion_run_id=var.last_ingestion_run_id,
                retailer_listing_id="RET-REV-1", listing_url="https://example.com/auth-rev-offer",
                offer_scope="platform_selected", item_condition="new",
                price_amount=Decimal("65000.00"), currency="INR", discount_verified=False,
                availability_status="in_stock", availability_label="In stock",
                is_demo=False, data_origin="external", offer_verification="verified",
                variant_match_confidence="exact_verified",
                match_evidence={
                    "match_method": "mpn",
                    "evidence_source": "authorized_api",
                    "matched_identifier": "MPN-AUTH-REV-1",
                },
                last_checked_at=now, last_verified_at=now,
            )
            s.add(offer)
            s.flush()
            s.add(PriceObservation(
                variant_id=var.id, retailer_id=ret.id, retailer_offer_id=offer.id,
                source_id=var.primary_source_id, created_by_run_id=var.created_by_run_id,
                ingestion_run_id=var.last_ingestion_run_id, item_condition="new",
                price_type="listing", observed_price_amount=Decimal("65000.00"),
                currency="INR", observation_granularity="date",
                observed_date=date(2026, 12, 1), is_demo=False,
                data_origin="external", verification_status="verified",
            ))

        repos = self._repos()
        client = self._client()
        before = client.get(f"/api/products/{cand.variant_id}").get_json()["product"]
        self.assertEqual(before["price"], 65000)
        self.assertEqual(before["purchase_url"], "https://example.com/auth-rev-offer")
        self.assertEqual(before["objective_specs"]["weight_kg"], 1.4)
        self.assertEqual(len(repos.offers.get_variant_offers(cand.variant_id)["offers"]), 1)
        self.assertEqual(len(repos.price_history.get_history(cand.variant_id)), 1)
        self.assertIn(
            cand.variant_id,
            {r["id"] for r in recommend_products("laptops", {"usage": "programming", "budget": 70000}, {"budget": True}, repositories=repos)["recommendations"]},
        )

        def _update_stage_run(mutator):
            with Session(self.engine) as s, s.begin():
                var = s.get(ProductVariant, cand.variant_id)
                stage_run_id = var.migration_meta[EXTERNAL_CATALOGUE_METADATA]["stage_run_id"]
                run = s.get(IngestionRun, stage_run_id)
                summary = dict(run.summary_json)
                mutator(summary)
                run.summary_json = summary

        # 1. Revoke commercial_offers in authoritative IngestionRun while leaving variant.migration_meta & DataSource active/stale
        def _revoke_commercial(summary):
            sp = {k: dict(v) for k, v in summary["source_permissions"].items()}
            decisions = {k: dict(v) for k, v in sp["src-auth-rev"]["decisions"].items()}
            decisions["commercial_offers"] = {**decisions["commercial_offers"], "status": "denied", "expires_at": None}
            sp["src-auth-rev"]["decisions"] = decisions
            summary["source_permissions"] = sp

        _update_stage_run(_revoke_commercial)
        after_comm = client.get(f"/api/products/{cand.variant_id}").get_json()["product"]
        self.assertIsNone(after_comm["price"])
        self.assertIsNone(after_comm["purchase_url"])
        self.assertEqual(after_comm["objective_specs"]["weight_kg"], 1.4)
        self.assertIsNone(repos.offers.get_variant_offers(cand.variant_id))
        self.assertEqual(repos.price_history.get_history(cand.variant_id), [])
        self.assertNotIn(
            cand.variant_id,
            {r["id"] for r in recommend_products("laptops", {"usage": "programming", "budget": 70000}, {"budget": True}, repositories=repos)["recommendations"]},
        )
        self.assertIn(
            cand.variant_id,
            {r["id"] for r in recommend_products("laptops", {"usage": "programming"}, {}, repositories=repos)["recommendations"]},
        )

        # 2. Narrow field_scope to exclude optional weight_kg -> optional field redacted while listing stays active
        def _revoke_weight(summary):
            sp = {k: dict(v) for k, v in summary["source_permissions"].items()}
            decisions = {k: dict(v) for k, v in sp["src-auth-rev"]["decisions"].items()}
            decisions["first_party_catalog_display"] = {
                **decisions["first_party_catalog_display"],
                "field_scope": ["identity", "required_specs", "width_mm", "length_mm", "thickness_mm", "battery_hours"],
            }
            sp["src-auth-rev"]["decisions"] = decisions
            summary["source_permissions"] = sp

        _update_stage_run(_revoke_weight)
        after_field = client.get(f"/api/products/{cand.variant_id}").get_json()["product"]
        self.assertNotIn("weight_kg", after_field["objective_specs"])
        self.assertEqual(after_field["spec_field_states"]["weight_kg"], "missing")
        self.assertEqual(after_field["objective_specs"]["battery_hours"], 11)

        # 3. Revoke personalized_recommendations in authoritative summary_json -> excluded from recs & near matches
        def _revoke_recs(summary):
            caps = dict(summary["publication_capabilities"])
            caps["personalized_recommendations"] = False
            summary["publication_capabilities"] = caps

        _update_stage_run(_revoke_recs)
        rec_revoked = recommend_products("laptops", {"usage": "programming"}, {}, limit=20, repositories=repos)
        self.assertNotIn(cand.variant_id, {r["id"] for r in rec_revoked["recommendations"]})
        self.assertNotIn(cand.variant_id, {r["id"] for r in rec_revoked.get("fallback", {}).get("relaxed_alternatives", [])})
        rec_near = recommend_products(
            "laptops", {"usage": "programming", "storage": "4096"}, {"storage": True},
            limit=20, include_relaxed_alternatives=True, repositories=repos,
        )
        self.assertNotIn(cand.variant_id, {r["id"] for r in rec_near.get("fallback", {}).get("relaxed_alternatives", [])})
        self.assertEqual(client.get(f"/api/products/{cand.variant_id}").status_code, 200)
        self.assertEqual(client.post("/api/compare", json={"product_a_id": cand.variant_id, "product_b_id": "demo-lap-1"}).status_code, 200)

        # 4. Revoke first_party_catalog_display -> product disappears from detail, listing, search, and compare
        def _revoke_listing(summary):
            sp = {k: dict(v) for k, v in summary["source_permissions"].items()}
            decisions = {k: dict(v) for k, v in sp["src-auth-rev"]["decisions"].items()}
            decisions["first_party_catalog_display"] = {**decisions["first_party_catalog_display"], "status": "denied"}
            sp["src-auth-rev"]["decisions"] = decisions
            summary["source_permissions"] = sp

        _update_stage_run(_revoke_listing)
        self.assertIsNone(repos.products.get_by_id(cand.variant_id))
        self.assertEqual(client.get(f"/api/products/{cand.variant_id}").status_code, 404)
        self.assertNotIn(cand.variant_id, {p["id"] for p in client.get("/api/products?limit=200").get_json()["products"]})
        self.assertEqual(client.get("/api/search?q=Auth%20Revoke%20Laptop").get_json()["exact_matches"], [])
        self.assertEqual(client.post("/api/compare", json={"product_a_id": cand.variant_id, "product_b_id": "demo-lap-1"}).status_code, 400)

    def test_12_and_13_direct_requests_comparison_and_private_market_observation_isolation(self):
        src = granular_policy()
        entry = {
            "anchor": f"{src.source_id}:obs-1",
            "original_product_id": "TW-TEST-PRIV-1",
            "price": 59999,
            "price_type": "current_offer",
            "mrp_inr": 69999,
            "price_observation_date": "2026-12-01",
            "price_source_id": "S_PRIV",
            "price_retailer": "PrivateStore",
            "price_url": "https://private.example/item",
            "price_conditionality": "unconditional",
            "price_evidence_tier": "observed_offer",
            "availability": "in_stock",
            "availability_checked": "2026-12-01",
            **dry_run([Adapter(src, [rich_laptop_entry("priv-1")])])["candidates"][0],
        }
        cand, = map_catalogue({"candidates": [entry], "source_permissions": dry_run([Adapter(src, [])])["source_permissions"]})[0]
        # Stage only -> direct ID and compare MUST reject
        self._write([cand], "stage")
        client = self._client()
        self.assertEqual(client.get(f"/api/products/{cand.variant_id}").status_code, 404)
        self.assertEqual(client.get(f"/api/products/{cand.variant_id}/best-time-to-buy").status_code, 404)
        self.assertEqual(client.get(f"/api/products/{cand.variant_id}/price-radar").status_code, 404)
        self._seed_demo_laptop()
        self.assertEqual(client.post("/api/compare", json={"product_a_id": cand.variant_id, "product_b_id": "demo-lap-1"}).status_code, 400)

        # Activate -> product visible, NO private market_observation / PrivateStore / unverified price leaks!
        self._write([cand], "activate")
        payload = client.get(f"/api/products/{cand.variant_id}").get_json()
        text = str(payload)
        self.assertNotIn("PrivateStore", text)
        self.assertNotIn("market_observation", text)
        self.assertNotIn("59999", text)
        self.assertIsNone(payload["product"]["price"])
        self.assertNotIn(EXTERNAL_CATALOGUE_METADATA, payload["product"]["migration_meta"])

    def test_14_and_15_legacy_metadata_fail_closed_and_permission_revocation(self):
        src = granular_policy()
        cand, = map_catalogue(dry_run([Adapter(src, [rich_laptop_entry("rev-1")])]))[0]
        self._write([cand], "stage")
        self._write([cand], "activate")
        repos = self._repos()
        self.assertIsNotNone(repos.products.get_by_id(cand.variant_id))

        # 14. Strip new capability metadata to simulate a legacy external record -> fails closed!
        with Session(self.engine) as s, s.begin():
            var = s.get(ProductVariant, cand.variant_id)
            legacy_meta = dict(var.migration_meta[EXTERNAL_CATALOGUE_METADATA])
            legacy_meta.pop("capability_version", None)
            legacy_meta.pop("listing_capability", None)
            legacy_meta.pop("capabilities", None)
            var.migration_meta = {EXTERNAL_CATALOGUE_METADATA: legacy_meta}
        self.assertIsNone(repos.products.get_by_id(cand.variant_id))
        self.assertEqual(repos.products.count(), 0)

        # Restore capability metadata, then test 15a: expired listing timestamp
        with Session(self.engine) as s, s.begin():
            var = s.get(ProductVariant, cand.variant_id)
            var.migration_meta = {EXTERNAL_CATALOGUE_METADATA: {
                "version": EXTERNAL_CATALOGUE_VERSION,
                "capability_version": EXTERNAL_CAPABILITY_VERSION,
                "visibility": "approved",
                "listing_capability": "enabled",
                "capabilities": {"search_and_discovery": True, "product_detail": True},
                "capability_expirations": {"listing": PAST_EXPIRY},
                "permitted_public_fields": list(cand.snapshot["permitted_public_fields"]),
                "public_attribution": cand.public_values["public_attribution"],
                "output_licence": None,
                "anchor": cand.anchor,
                "stage_key": cand.stage_key,
            }}
        self.assertIsNone(repos.products.get_by_id(cand.variant_id))
        self.assertEqual(repos.products.count(), 0)

        # 15b: Disabling contributing DataSource revokes visibility immediately
        with Session(self.engine) as s, s.begin():
            var = s.get(ProductVariant, cand.variant_id)
            meta = dict(var.migration_meta[EXTERNAL_CATALOGUE_METADATA])
            meta["capability_expirations"] = {"listing": FUTURE_EXPIRY}
            var.migration_meta = {EXTERNAL_CATALOGUE_METADATA: meta}
        self.assertIsNotNone(repos.products.get_by_id(cand.variant_id))
        with Session(self.engine) as s, s.begin():
            s.get(DataSource, s.get(ProductVariant, cand.variant_id).primary_source_id).is_active = False
        self.assertIsNone(repos.products.get_by_id(cand.variant_id))

        # 15c: Re-staging with revoked SourcePolicy deactivates active row and blocks reactivation
        with Session(self.engine) as s, s.begin():
            s.get(DataSource, s.get(ProductVariant, cand.variant_id).primary_source_id).is_active = True
        revoked_cand, = map_catalogue(dry_run([Adapter(granular_policy(first_party="denied"), [rich_laptop_entry("rev-1")])]))[0]
        self._write([revoked_cand], "stage")
        self.assertIsNone(repos.products.get_by_id(revoked_cand.variant_id))
        with self.assertRaisesRegex(ExternalIngestionError, "blocked candidates"):
            self._write([revoked_cand], "activate")

    def test_16_17_and_18_real_only_mode_empty_safety_js_contract_and_demo_preservation(self):
        # 17. Empty real_only SQLite/Postgres repository never falls back to demo data
        self._seed_demo_laptop()
        client_default = self._client(catalogue_mode="default")
        self.assertEqual(client_default.get("/api/health").get_json()["total_products"], 1)

        client_empty_real = self._client(catalogue_mode=REAL_ONLY_CATALOGUE_MODE)
        self.assertEqual(client_empty_real.get("/api/health").get_json()["total_products"], 0)
        self.assertFalse(client_empty_real.get("/api/products").get_json()["is_demo_data"])
        self.assertEqual(client_empty_real.get("/api/products").get_json()["products"], [])
        self.assertEqual(client_empty_real.get("/api/search?q=DemoBook").get_json()["exact_matches"], [])
        self.assertEqual(client_empty_real.get("/api/products/demo-lap-1").status_code, 404)
        self.assertEqual(client_empty_real.get("/api/discoveries").get_json()["featured_mix"], [])

        # Empty real_only memory provider NEVER falls back to CANONICAL_PRODUCTS
        empty_mem, mgr = create_configured_repositories({"TECHWISEE_CATALOGUE_MODE": REAL_ONLY_CATALOGUE_MODE})
        self.assertIsNone(mgr)
        self.assertEqual(empty_mem.products.count(), 0)
        self.assertEqual(empty_mem.products.get_metadata()["data_origin"], "external")
        with self.assertRaises(DatabaseConfigurationError):
            create_configured_repositories({"TECHWISEE_CATALOGUE_MODE": REAL_ONLY_CATALOGUE_MODE, "TECHWISEE_CATALOGUE_PREVIEW": "public-beta"})

        # 16. With one activated external product alongside demo row, real_only serves ONLY real external row
        cand, = map_catalogue(dry_run([Adapter(granular_policy(), [rich_laptop_entry("real-only-1")])]))[0]
        self._write([cand], "stage")
        self._write([cand], "activate")
        real_client = self._client(catalogue_mode=REAL_ONLY_CATALOGUE_MODE)
        real_products = real_client.get("/api/products").get_json()
        self.assertEqual([p["id"] for p in real_products["products"]], [cand.variant_id])
        self.assertEqual(real_products["data_origin"], "external")
        self.assertFalse(real_products["is_demo_data"])

        # InMemoryProductRepository in real_only also excludes all demo items
        mixed_mem = InMemoryProductRepository(
            [CANONICAL_PRODUCTS[0], {**real_products["products"][0], "is_demo": False, "data_origin": "external"}],
            catalogue_mode=REAL_ONLY_CATALOGUE_MODE,
        )
        self.assertEqual([p["id"] for p in mixed_mem.list_all()], [cand.variant_id])

        # 18. Default demo count & UI strings contract intact
        self.assertEqual(create_default_repositories().products.count(), 126)
        state_js = (Path(__file__).resolve().parent.parent / "static" / "js" / "state.js").read_text("utf-8")
        self.assertIn("Live price unavailable.", state_js)

        # Verify actual 240 integration products (when present locally) remain 100% blocked from activation
        if DEFAULT_PUBLIC_BETA_DIR.exists() and RESOLVED_PUBLIC_BETA_DIR.exists() and INTEGRATION_PUBLIC_BETA_DIR.exists():
            dry = run_public_beta_dry_run(INTEGRATION_PUBLIC_BETA_DIR)
            self.assertEqual(dry["disposition_summary"]["accepted_for_public_activation"], 0)
            self.assertTrue(all(c.activation_blockers for c in dry["candidates"]))
            self.assertTrue(all(
                not flag
                for c in dry["candidates"]
                for flag in c.snapshot["publication_capabilities"].values()
            ))
