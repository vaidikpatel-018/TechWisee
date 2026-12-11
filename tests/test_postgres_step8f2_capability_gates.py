"""Prepared live PostgreSQL verification for Step 8F.2 capability gates against techwisee_test.

Do NOT execute against the development database `techwisee`.
Run explicitly only when approved against verified disposable `techwisee_test`:
    python -B -X techwisee_postgres_tests=live -m unittest tests/test_postgres_step8f2_capability_gates.py -v

All mutations execute strictly inside nested savepoints rolled back at tearDown.
"""

from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
from unittest import TestCase
from unittest.mock import patch

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import create_app
from backend.categories.registry import CATEGORIES
from backend.data.compat import EXTERNAL_CATALOGUE_METADATA
from backend.db import external_ingestion as writer
from backend.db.config import DatabaseConfigurationError
from backend.db.models import DataSource, IngestionRun, PriceObservation, ProductVariant, Retailer, RetailerOffer
from backend.db.session import ReadOnlySessionManager
from backend.engine.recommender import recommend_products
from backend.normalization.external_catalogue import map_catalogue
from backend.normalization.ingestion import dry_run
from backend.normalization.sources import FieldEvidence, RetailListingEvidence
from backend.repositories.postgres import PostgreSQLOfferRepository, PostgreSQLPriceHistoryRepository, PostgreSQLProductRepository
from backend.repositories.provider import REAL_ONLY_CATALOGUE_MODE, RepositoryContainer, create_configured_repositories
from postgres_test_safety import INGEST, MIGRATOR, READ_ONLY, TEST_DATABASE
from test_capability_publication_step8f2 import granular_policy, rich_laptop_entry, sparse_laptop_entry
from test_ingestion_step6c import Adapter, CHECKED, SOURCE_URL
from test_postgres_external_ingestion_step6l import _OTHER_CLIENTS, _SavepointReads, _require
from test_postgres_step8e2_integration import NAMESPACE as BASE_NS, _verified_engines


NAMESPACE = f"{BASE_NS}-step8f2"


class Step8F2LiveCapabilityGatesTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls._ctx = _verified_engines()
        cls.target, cls.engines = cls._ctx.__enter__()
        with cls.engines[MIGRATOR].connect().execution_options(
            isolation_level="REPEATABLE READ", postgresql_readonly=True,
        ) as conn:
            _require(conn.execute(_OTHER_CLIENTS).scalar_one() == 0, "Unrelated database clients active.")

    @classmethod
    def tearDownClass(cls):
        cls._ctx.__exit__(None, None, None)

    def setUp(self):
        self.connection = self.engines[INGEST].connect()
        self.outer_tx = self.connection.begin()
        self.reads = _SavepointReads(self.connection)

    def tearDown(self):
        self.outer_tx.rollback()
        self.connection.close()

    def write(self, items, mode="stage"):
        from contextlib import contextmanager

        @contextmanager
        def bound_engine(url):
            self.target.check_url(url)
            yield self.engines[INGEST]

        def bound_session(engine):
            self.assertIs(engine, self.engines[INGEST])
            return Session(self.connection, join_transaction_mode="create_savepoint")

        with (
            patch.object(writer, "load_ingestion_database_url", return_value=self.target.url_for(INGEST)),
            patch.object(writer, "_managed_engine", bound_engine),
            patch.object(writer, "Session", bound_session),
        ):
            return writer.write_catalogue(items, mode=mode, target_db=TEST_DATABASE)

    def _repos(self, *, catalogue_mode="default"):
        return RepositoryContainer(
            PostgreSQLProductRepository(self.reads, catalogue_mode=catalogue_mode),
            PostgreSQLOfferRepository(self.reads, catalogue_mode=catalogue_mode),
            PostgreSQLPriceHistoryRepository(self.reads, catalogue_mode=catalogue_mode),
        )

    def test_cleared_unpriced_listing_capability_isolation_and_real_only_mode_in_postgres(self):
        src = granular_policy(source_id=NAMESPACE, redistribution="denied")
        rich_raw = {
            "anchor": f"{NAMESPACE}:rich-obs",
            "original_product_id": "TW-LIVE-SYN-RICH",
            "price": 62999,
            "price_type": "current_offer",
            "mrp_inr": 69999,
            "price_observation_date": "2026-12-01",
            "price_source_id": "S_PRIV",
            "price_retailer": "PrivateLiveStore",
            "price_url": "https://private.example/live-item",
            "price_conditionality": "unconditional",
            "price_evidence_tier": "observed_offer",
            **dry_run([Adapter(src, [rich_laptop_entry(f"{NAMESPACE}-rich", model="Step8F2 Live Laptop")])])["candidates"][0],
        }
        src_perms = dry_run([Adapter(src, [])])["source_permissions"]
        rich_cand, = map_catalogue({"candidates": [rich_raw], "source_permissions": src_perms})[0]
        sparse_cand, = map_catalogue(dry_run([Adapter(src, [sparse_laptop_entry(f"{NAMESPACE}-sparse")])]))[0]
        staged_cand, = map_catalogue(dry_run([Adapter(src, [rich_laptop_entry(f"{NAMESPACE}-staged", mpn="STEP8F2-STAGED-ONLY", model="Step8F2 Staged Hidden")])]))[0]

        self.assertEqual(self.write([rich_cand, sparse_cand, staged_cand], "stage")["inserted"], 3)
        self.assertEqual(self.write([rich_cand, sparse_cand], "activate")["activated"], 2)

        real_repos = self._repos(catalogue_mode=REAL_ONLY_CATALOGUE_MODE)
        self.assertEqual(real_repos.products.count(), 2)
        self.assertFalse(real_repos.products.get_metadata()["is_demo_data"])
        self.assertEqual(real_repos.products.get_metadata()["data_origin"], "external")
        self.assertIsNone(real_repos.products.get_by_id("lap-air-m3-13"))
        self.assertIsNone(real_repos.products.get_by_id(staged_cand.variant_id))

        client = create_app(real_repos).test_client()
        products_payload = client.get("/api/products").get_json()["products"]
        self.assertEqual(len(products_payload), 2)
        self.assertEqual(sum(real_repos.products.count(category_id=cid) for cid in CATEGORIES), 2)
        self.assertEqual(client.get("/api/categories/laptops").get_json()["product_count"], 2)
        search_ids = {
            p["id"]
            for bucket in ("exact_matches", "similar_in_category", "cross_brand_alternatives")
            for p in client.get("/api/search?q=Step8F2").get_json()[bucket]
        }
        self.assertEqual(search_ids, {rich_cand.variant_id, sparse_cand.variant_id})
        self.assertEqual(client.get(f"/api/products/{staged_cand.variant_id}").status_code, 404)
        self.assertEqual(client.get("/api/products/lap-air-m3-13").status_code, 404)
        self.assertEqual(
            client.post("/api/compare", json={"product_a_id": rich_cand.variant_id, "product_b_id": "lap-air-m3-13"}).status_code,
            400,
        )

        detail_resp = client.get(f"/api/products/{rich_cand.variant_id}")
        self.assertEqual(detail_resp.status_code, 200)
        detail = detail_resp.get_json()["product"]
        self.assertIsNone(detail["price"])
        self.assertIsNone(detail["reference_price_inr"])
        self.assertIsNone(detail["purchase_url"])
        self.assertIsNone(detail["rating"])
        self.assertEqual(detail["highlights"], [])
        self.assertEqual(detail["image"], CATEGORIES["laptops"]["image"])
        self.assertFalse(detail["publication"]["capabilities"]["third_party_redistribution"])
        self.assertEqual(detail["migration_meta"], {})
        raw_text = json.dumps(detail_resp.get_json())
        for secret_key in (
            "external_catalogue",
            "market_observation",
            "PrivateLiveStore",
            "field_provenance",
            "source_permissions",
            "stage_run_id",
            "capability_source_ids",
        ):
            self.assertNotIn(secret_key, raw_text)

        cmp_resp = client.post("/api/compare", json={"product_a_id": rich_cand.variant_id, "product_b_id": sparse_cand.variant_id})
        self.assertEqual(cmp_resp.status_code, 200)
        self.assertEqual(cmp_resp.get_json()["rows"][0]["value_a"], "Price unavailable")

        rec_open = recommend_products("laptops", {"usage": "programming"}, {}, limit=20, repositories=real_repos)
        self.assertEqual([r["id"] for r in rec_open["recommendations"]], [rich_cand.variant_id])
        rec_budget = recommend_products("laptops", {"usage": "programming", "budget": 70000}, {"budget": True}, repositories=real_repos)
        self.assertEqual(rec_budget["recommendations"], [])

        # Expiration fails closed under real PostgreSQL JSONB queries
        with Session(self.connection, join_transaction_mode="create_savepoint") as s:
            var = s.get(ProductVariant, sparse_cand.variant_id)
            meta = dict(var.migration_meta[EXTERNAL_CATALOGUE_METADATA])
            meta["capability_expirations"] = {
                **meta.get("capability_expirations", {}),
                "listing": (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(),
            }
            var.migration_meta = {EXTERNAL_CATALOGUE_METADATA: meta}
            s.commit()
        self.assertIsNone(real_repos.products.get_by_id(sparse_cand.variant_id))
        self.assertEqual(real_repos.products.count(), 1)

    def test_authoritative_permission_revocation_expiration_and_legacy_fail_closed_in_postgres(self):
        src = granular_policy(source_id=f"{NAMESPACE}-rev", commercial="allowed", editorial="not_assessed", media="denied")
        listing = RetailListingEvidence(
            "Step8F2 Live Store", "LIVE-RET-1", "Official Brand Store", "new", "mpn", "MPN-LIVE-REV-1",
            FieldEvidence(SOURCE_URL, "retailer.sku", "exact_variant", CHECKED),
            {CHECKED: 65000},
        )
        entry = replace(
            rich_laptop_entry(f"{NAMESPACE}-rev-1", model="Step8F2 Revoke Laptop", mpn="MPN-LIVE-REV-1", exact_retail=True),
            retail_listing=listing,
        )
        legacy_entry = rich_laptop_entry(f"{NAMESPACE}-legacy-1", model="Step8F2 Legacy Laptop", mpn="MPN-LIVE-LEG-1")
        cand, = map_catalogue(dry_run([Adapter(src, [entry])]))[0]
        leg_cand, = map_catalogue(dry_run([Adapter(src, [legacy_entry])]))[0]
        self.assertEqual(self.write([cand, leg_cand], "stage")["inserted"], 2)
        self.assertEqual(self.write([cand, leg_cand], "activate")["activated"], 2)

        now = datetime.now(timezone.utc)
        with Session(self.connection, join_transaction_mode="create_savepoint") as s:
            var = s.get(ProductVariant, cand.variant_id)
            var.reference_price_amount = Decimal("65000.00")
            var.reference_price_currency = "INR"
            var.reference_price_type = "official_mrp"
            var.reference_price_origin = "external"
            var.reference_price_verification = "verified"
            var.purchase_url = "https://example.com/step8f2-live-offer"
            ret = Retailer(
                slug="step8f2-live-store", display_name="Step8F2 Live Store",
                integration_mode="authorized_api", is_active=True,
            )
            s.add(ret)
            s.flush()
            offer = RetailerOffer(
                variant_id=var.id, retailer_id=ret.id, source_id=var.primary_source_id,
                created_by_run_id=var.created_by_run_id, ingestion_run_id=var.last_ingestion_run_id,
                retailer_listing_id="LIVE-RET-1", listing_url="https://example.com/step8f2-live-offer",
                offer_scope="platform_selected", item_condition="new",
                price_amount=Decimal("65000.00"), currency="INR", discount_verified=False,
                availability_status="in_stock", availability_label="In stock",
                is_demo=False, data_origin="external", offer_verification="verified",
                variant_match_confidence="exact_verified",
                match_evidence={
                    "match_method": "mpn",
                    "evidence_source": "authorized_api",
                    "matched_identifier": "MPN-LIVE-REV-1",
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
            s.commit()

        repos = self._repos()
        client = create_app(repos).test_client()
        before = client.get(f"/api/products/{cand.variant_id}").get_json()["product"]
        self.assertEqual(before["price"], 65000)
        self.assertEqual(before["purchase_url"], "https://example.com/step8f2-live-offer")
        self.assertEqual(before["objective_specs"]["weight_kg"], 1.4)
        self.assertEqual(len(repos.offers.get_variant_offers(cand.variant_id)["offers"]), 1)
        self.assertEqual(len(repos.price_history.get_history(cand.variant_id)), 1)
        self.assertIn(
            cand.variant_id,
            {r["id"] for r in recommend_products("laptops", {"usage": "programming", "budget": 70000}, {"budget": True}, limit=50, repositories=repos)["recommendations"]},
        )

        def _update_run(variant_id, mutator):
            with Session(self.connection, join_transaction_mode="create_savepoint") as s:
                var = s.get(ProductVariant, variant_id)
                run = s.get(IngestionRun, var.migration_meta[EXTERNAL_CATALOGUE_METADATA]["stage_run_id"])
                summary = dict(run.summary_json)
                mutator(summary)
                run.summary_json = summary
                s.commit()

        def _revoke_commercial(summary):
            sp = {k: dict(v) for k, v in summary["source_permissions"].items()}
            dec = {k: dict(v) for k, v in sp[f"{NAMESPACE}-rev"]["decisions"].items()}
            dec["commercial_offers"] = {**dec["commercial_offers"], "status": "denied", "expires_at": None}
            sp[f"{NAMESPACE}-rev"]["decisions"] = dec
            summary["source_permissions"] = sp

        _update_run(cand.variant_id, _revoke_commercial)
        after_comm = client.get(f"/api/products/{cand.variant_id}").get_json()["product"]
        self.assertIsNone(after_comm["price"])
        self.assertIsNone(after_comm["purchase_url"])
        self.assertEqual(after_comm["objective_specs"]["weight_kg"], 1.4)
        self.assertIsNone(repos.offers.get_variant_offers(cand.variant_id))
        self.assertEqual(repos.price_history.get_history(cand.variant_id), [])
        self.assertNotIn(
            cand.variant_id,
            {r["id"] for r in recommend_products("laptops", {"usage": "programming", "budget": 70000}, {"budget": True}, limit=50, repositories=repos)["recommendations"]},
        )
        self.assertIn(
            cand.variant_id,
            {r["id"] for r in recommend_products("laptops", {"usage": "programming"}, {}, limit=50, repositories=repos)["recommendations"]},
        )

        def _revoke_weight(summary):
            sp = {k: dict(v) for k, v in summary["source_permissions"].items()}
            dec = {k: dict(v) for k, v in sp[f"{NAMESPACE}-rev"]["decisions"].items()}
            dec["first_party_catalog_display"] = {
                **dec["first_party_catalog_display"],
                "field_scope": ["identity", "required_specs", "width_mm", "length_mm", "thickness_mm", "battery_hours"],
            }
            sp[f"{NAMESPACE}-rev"]["decisions"] = dec
            summary["source_permissions"] = sp

        _update_run(cand.variant_id, _revoke_weight)
        after_field = client.get(f"/api/products/{cand.variant_id}").get_json()["product"]
        self.assertNotIn("weight_kg", after_field["objective_specs"])
        self.assertEqual(after_field["spec_field_states"]["weight_kg"], "missing")
        self.assertEqual(after_field["objective_specs"]["battery_hours"], 11)

        def _revoke_recs(summary):
            caps = dict(summary["publication_capabilities"])
            caps["personalized_recommendations"] = False
            summary["publication_capabilities"] = caps

        _update_run(cand.variant_id, _revoke_recs)
        rec_open = recommend_products("laptops", {"usage": "programming"}, {}, limit=50, repositories=repos)
        self.assertNotIn(cand.variant_id, {r["id"] for r in rec_open["recommendations"]})
        rec_near = recommend_products(
            "laptops", {"usage": "programming", "storage": "4096"}, {"storage": True},
            limit=50, include_relaxed_alternatives=True, repositories=repos,
        )
        self.assertNotIn(cand.variant_id, {r["id"] for r in rec_near.get("fallback", {}).get("relaxed_alternatives", [])})
        self.assertEqual(client.get(f"/api/products/{cand.variant_id}").status_code, 200)
        self.assertEqual(client.post("/api/compare", json={"product_a_id": cand.variant_id, "product_b_id": "lap-air-m3-13"}).status_code, 200)

        def _expire_listing(summary):
            sp = {k: dict(v) for k, v in summary["source_permissions"].items()}
            dec = {k: dict(v) for k, v in sp[f"{NAMESPACE}-rev"]["decisions"].items()}
            dec["first_party_catalog_display"] = {
                **dec["first_party_catalog_display"],
                "expires_at": (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(),
            }
            sp[f"{NAMESPACE}-rev"]["decisions"] = dec
            summary["source_permissions"] = sp

        _update_run(cand.variant_id, _expire_listing)
        self.assertIsNone(repos.products.get_by_id(cand.variant_id))
        self.assertEqual(client.get(f"/api/products/{cand.variant_id}").status_code, 404)
        search_expired = client.get("/api/search?q=Step8F2%20Revoke%20Laptop").get_json()
        self.assertNotIn(
            cand.variant_id,
            {p["id"] for b in ("exact_matches", "similar_in_category", "cross_brand_alternatives") for p in search_expired[b]},
        )
        self.assertEqual(client.post("/api/compare", json={"product_a_id": cand.variant_id, "product_b_id": "lap-air-m3-13"}).status_code, 400)

        # Direct authoritative listing revocation + legacy capability metadata fail closed
        def _deny_listing(summary):
            sp = {k: dict(v) for k, v in summary["source_permissions"].items()}
            dec = {k: dict(v) for k, v in sp[f"{NAMESPACE}-rev"]["decisions"].items()}
            dec["first_party_catalog_display"] = {**dec["first_party_catalog_display"], "status": "denied"}
            sp[f"{NAMESPACE}-rev"]["decisions"] = dec
            summary["source_permissions"] = sp

        _update_run(leg_cand.variant_id, _deny_listing)
        self.assertIsNone(repos.products.get_by_id(leg_cand.variant_id))

        def _allow_listing(summary):
            sp = {k: dict(v) for k, v in summary["source_permissions"].items()}
            dec = {k: dict(v) for k, v in sp[f"{NAMESPACE}-rev"]["decisions"].items()}
            dec["first_party_catalog_display"] = {**dec["first_party_catalog_display"], "status": "allowed"}
            sp[f"{NAMESPACE}-rev"]["decisions"] = dec
            summary["source_permissions"] = sp

        _update_run(leg_cand.variant_id, _allow_listing)
        with Session(self.connection, join_transaction_mode="create_savepoint") as s:
            var = s.get(ProductVariant, leg_cand.variant_id)
            meta = dict(var.migration_meta[EXTERNAL_CATALOGUE_METADATA])
            meta.pop("capability_version", None)
            var.migration_meta = {EXTERNAL_CATALOGUE_METADATA: meta}
            s.commit()
        self.assertIsNone(repos.products.get_by_id(leg_cand.variant_id))

    def test_real_only_mode_read_only_role_empty_catalogue_and_preview_rejection(self):
        ro_manager = ReadOnlySessionManager(self.engines[READ_ONLY])
        default_repos = RepositoryContainer(
            PostgreSQLProductRepository(ro_manager, catalogue_mode="default"),
            PostgreSQLOfferRepository(ro_manager, catalogue_mode="default"),
            PostgreSQLPriceHistoryRepository(ro_manager, catalogue_mode="default"),
        )
        real_repos = RepositoryContainer(
            PostgreSQLProductRepository(ro_manager, catalogue_mode=REAL_ONLY_CATALOGUE_MODE),
            PostgreSQLOfferRepository(ro_manager, catalogue_mode=REAL_ONLY_CATALOGUE_MODE),
            PostgreSQLPriceHistoryRepository(ro_manager, catalogue_mode=REAL_ONLY_CATALOGUE_MODE),
        )
        self.assertEqual(default_repos.products.count(), 126)
        self.assertEqual(real_repos.products.count(), 0)
        meta = real_repos.products.get_metadata()
        self.assertFalse(meta["is_demo_data"])
        self.assertEqual(meta["catalogue_mode"], "real_only")

        client = create_app(real_repos).test_client()
        self.assertEqual(client.get("/api/health").get_json()["total_products"], 0)
        self.assertEqual(client.get("/api/products").get_json()["products"], [])
        self.assertEqual(client.get("/api/categories/laptops").get_json()["product_count"], 0)
        self.assertEqual(client.get("/api/search?q=MacBook").get_json()["exact_matches"], [])
        self.assertEqual(client.get("/api/products/lap-air-m3-13").status_code, 404)
        self.assertEqual(client.post("/api/compare", json={"product_a_id": "lap-air-m3-13", "product_b_id": "lap-zenbook-14-oled"}).status_code, 400)

        with self.assertRaises(DatabaseConfigurationError):
            create_configured_repositories({
                "TECHWISEE_STORAGE_BACKEND": "postgres",
                "TECHWISEE_CATALOGUE_MODE": REAL_ONLY_CATALOGUE_MODE,
                "TECHWISEE_CATALOGUE_PREVIEW": "public-beta",
                "TECHWISEE_DATABASE_URL": self.target.url_for(READ_ONLY).render_as_string(hide_password=False),
            })
