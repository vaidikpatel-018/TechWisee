"""
Step 4B Live PostgreSQL Integration Test Suite.

Runs ONLY against an explicitly provisioned, disposable PostgreSQL database
configured via `TECHWISEE_TEST_DATABASE_URL` (never SQLite, never silent demo fallback).
Uses minimal synthetic fixtures and skips if the test URL is unset.
"""

from datetime import date, datetime, timezone
from decimal import Decimal
import hashlib
import os
import unittest

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import create_app
from backend.db.config import DatabaseConfig
from backend.db.models import (
    Brand,
    Category,
    DataSource,
    FieldProvenance,
    IngestionRun,
    PriceObservation,
    ProductEvaluation,
    ProductFamily,
    ProductVariant,
    QuarantineRecord,
    Retailer,
    RetailerOffer,
)
from backend.db.session import ReadOnlySessionManager, create_readonly_engine
from backend.engine.recommender import recommend_products
from backend.repositories import (
    DataSourceUnavailableError,
    PostgreSQLOfferRepository,
    PostgreSQLPriceHistoryRepository,
    PostgreSQLProductRepository,
    RepositoryContainer,
)
from postgres_test_safety import MIGRATOR, alembic_test_connection, load_verified_test_database, restore_test_role_grants

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Step4BPostgresIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.target = load_verified_test_database()
        cls.admin_url = cls.target.url_for(MIGRATOR)
        cls.alembic_cfg = Config(os.path.join(REPO_ROOT, "alembic.ini"))
        cls.alembic_cfg.set_main_option("script_location", os.path.join(REPO_ROOT, "alembic"))
        cls.admin_engine = cls.target.guard_engine(
            create_engine(cls.admin_url, isolation_level="AUTOCOMMIT", future=True)
        )
        cls.addClassCleanup(cls.admin_engine.dispose)

        # Fresh disposable migration lifecycle check: downgrade -> upgrade -> downgrade -> upgrade
        with alembic_test_connection(cls.alembic_cfg, cls.admin_engine) as conn:
            command.downgrade(cls.alembic_cfg, "base")
            command.upgrade(cls.alembic_cfg, "head")
            restore_test_role_grants(conn)
            command.downgrade(cls.alembic_cfg, "base")
            command.upgrade(cls.alembic_cfg, "head")
            restore_test_role_grants(conn)

    def test_schema_recreation_restores_least_privilege_object_grants(self):
        with self.admin_engine.connect() as conn:
            privileges = conn.execute(text("""
                SELECT
                    has_table_privilege('techwisee_app_ro', 'public.product_variants', 'SELECT'),
                    has_table_privilege('techwisee_app_ro', 'public.product_variants', 'INSERT'),
                    has_table_privilege('techwisee_ingest', 'public.product_variants', 'UPDATE'),
                    has_table_privilege('techwisee_ingest', 'public.price_observations', 'INSERT'),
                    has_table_privilege('techwisee_ingest', 'public.price_observations', 'DELETE'),
                    has_table_privilege('techwisee_ingest', 'public.price_observations', 'UPDATE'),
                    has_table_privilege('techwisee_ingest', 'public.alembic_version', 'SELECT'),
                    has_sequence_privilege('techwisee_ingest', pg_get_serial_sequence('public.retailers', 'id'), 'USAGE'),
                    has_function_privilege('techwisee_ingest', 'public.fn_is_valid_gs1_gtin14(character)', 'EXECUTE')
            """)).one()
        self.assertEqual(tuple(privileges), (True, False, True, True, False, False, False, True, True))

    def setUp(self) -> None:
        with self.admin_engine.connect() as conn:
            conn.execute(
                text(
                    "TRUNCATE TABLE field_provenance, price_observations, retailer_offers, "
                    "product_evaluations, quarantine_records, product_variants, "
                    "product_families, ingestion_runs, retailers, data_sources, brands, categories "
                    "RESTART IDENTITY CASCADE"
                )
            )

        self.ro_manager = ReadOnlySessionManager(
            self.target.guard_engine(create_readonly_engine(DatabaseConfig(url=self.admin_url)))
        )
        self.repos = RepositoryContainer(
            products=PostgreSQLProductRepository(self.ro_manager),
            offers=PostgreSQLOfferRepository(self.ro_manager),
            price_history=PostgreSQLPriceHistoryRepository(self.ro_manager),
        )

    def tearDown(self) -> None:
        if hasattr(self, "ro_manager"):
            self.ro_manager.dispose()

    def _seed_minimal_taxonomy(self, s: Session) -> dict[str, int]:
        cat_lap = Category(
            id="laptops",
            name="Laptops",
            slug="laptops",
            display_order=1,
            active_schema_version="step2b_v1",
            detailed_normalization=True,
        )
        cat_hp = Category(
            id="headphones",
            name="Headphones",
            slug="headphones",
            display_order=2,
            active_schema_version="step2b_v1",
            detailed_normalization=False,
        )
        brand = Brand(slug="synthbrand", canonical_name="SynthBrand", aliases=[])
        src_demo = DataSource(
            source_key="demo_src",
            display_name="Demo Reference",
            source_kind="demo_seed",
            default_data_origin="demo",
            trust_tier="unverified",
        )
        src_ext = DataSource(
            source_key="ext_src",
            display_name="Verified Partner API",
            source_kind="retailer_api",
            default_data_origin="external",
            trust_tier="verified_feed",
        )
        ret1 = Retailer(
            slug="synth-store",
            display_name="SynthStore",
            country_code="IN",
            default_currency="INR",
            integration_mode="authorized_api",
        )
        ret2 = Retailer(
            slug="other-store",
            display_name="OtherStore",
            country_code="IN",
            default_currency="INR",
            integration_mode="demo",
        )
        s.add_all([cat_lap, cat_hp, brand, src_demo, src_ext, ret1, ret2])
        s.flush()
        fam_lap = ProductFamily(
            id="fam-alpha",
            category_id="laptops",
            brand_id=brand.id,
            family_name="AlphaBook Pro",
            normalized_name="alphabook pro",
        )
        fam_hp = ProductFamily(
            id="fam-studio-hp",
            category_id="headphones",
            brand_id=brand.id,
            family_name="StudioWire Pro",
            normalized_name="studiowire pro",
        )
        run = IngestionRun(
            source_id=src_ext.id,
            run_key="test-run-1",
            run_type="catalog_sync",
            status="completed",
            schema_version="step2b_v1",
        )
        s.add_all([fam_lap, fam_hp, run])
        s.flush()
        return {
            "brand_id": brand.id,
            "src_demo_id": src_demo.id,
            "src_ext_id": src_ext.id,
            "ret1_id": ret1.id,
            "ret2_id": ret2.id,
            "run_id": run.id,
        }

    def test_gtin_composite_fk_currency_sentinels_and_evidence_gates(self):
        with Session(self.admin_engine, expire_on_commit=False) as s:
            ctx = self._seed_minimal_taxonomy(s)
            s.add_all([
                ProductVariant(
                    id="syn-lap-alpha",
                    family_id="fam-alpha",
                    category_id="laptops",
                    brand_id=ctx["brand_id"],
                    primary_source_id=ctx["src_ext_id"],
                    created_by_run_id=ctx["run_id"],
                    model="AlphaBook 14",
                    full_name="SynthBrand AlphaBook 14",
                    gtin_14="00036000291452",
                    gtin_raw="036000291452",
                    gtin_format="UPC-12",
                    internal_dedup_key="alpha-16-512",
                    signature_completeness="complete",
                    variant_identity_status="verified_exact_variant",
                    image_path="/img.jpg",
                    reference_price_amount=Decimal("72000.50"),
                    reference_price_currency="INR",
                    reference_price_type="official_mrp",
                    reference_price_origin="external",
                    reference_price_verification="unverified",
                    is_demo=False,
                    data_origin="external",
                    spec_verification="verified",
                    schema_version="step2b_v1",
                    schema_normalization_level="detailed_schema_mapped",
                    capabilities={"hdmi_21_ports": 0},
                    objective_specs={"ram_gb": 16, "storage_gb": 512, "hdmi_21_ports": 0, "battery_wh": None},
                    spec_field_states={"ram_gb": "present", "hdmi_21_ports": "present", "battery_wh": "missing"},
                    catalog_position=0,
                ),
                ProductVariant(
                    id="syn-hp-wired",
                    family_id="fam-studio-hp",
                    category_id="headphones",
                    brand_id=ctx["brand_id"],
                    primary_source_id=ctx["src_demo_id"],
                    model="StudioWire",
                    full_name="SynthBrand StudioWire",
                    internal_dedup_key="wired-demo",
                    signature_completeness="complete",
                    variant_identity_status="unverified_demo",
                    image_path="/img.jpg",
                    reference_price_amount=Decimal("8990.00"),
                    reference_price_currency="INR",
                    reference_price_type="demo_reference",
                    reference_price_origin="demo",
                    reference_price_verification="unverified",
                    is_demo=True,
                    data_origin="demo",
                    spec_verification="unverified",
                    schema_version="step2b_v1",
                    schema_normalization_level="baseline_schema_mapped",
                    capabilities={"is_battery_powered": False, "has_microphone": False},
                    objective_specs={"battery_hours": None},
                    spec_field_states={"battery_hours": "not_applicable"},
                    catalog_position=1,
                ),
            ])
            s.commit()

        # Invalid GTIN checksum, non-INR currency, battery sentinel, and family/evaluation category mismatch
        with self.assertRaises(IntegrityError):
            with Session(self.admin_engine) as s:
                s.add(ProductVariant(
                    id="bad-gtin", family_id="fam-alpha", category_id="laptops", brand_id=ctx["brand_id"],
                    primary_source_id=ctx["src_ext_id"], model="A", full_name="Synth A",
                    gtin_14="00036000291459", gtin_raw="036000291459", gtin_format="UPC-12",
                    internal_dedup_key="bad-gtin", signature_completeness="complete", variant_identity_status="verified_exact_variant",
                    image_path="/img.jpg", is_demo=False, data_origin="external", schema_version="step2b_v1", schema_normalization_level="detailed_schema_mapped",
                ))
                s.commit()

        with self.assertRaises(IntegrityError):
            with Session(self.admin_engine) as s:
                s.add(ProductVariant(
                    id="bad-cat-mismatch", family_id="fam-alpha", category_id="headphones", brand_id=ctx["brand_id"],
                    primary_source_id=ctx["src_ext_id"], model="Mismatch", full_name="Synth Mismatch",
                    internal_dedup_key="bad-cat", signature_completeness="partial_missing_specs", variant_identity_status="unverified",
                    image_path="/img.jpg", is_demo=False, data_origin="external", schema_version="step2b_v1", schema_normalization_level="baseline_schema_mapped",
                ))
                s.commit()

        with self.assertRaises(IntegrityError):
            with Session(self.admin_engine) as s:
                s.add(ProductVariant(
                    id="bad-usd", family_id="fam-alpha", category_id="laptops", brand_id=ctx["brand_id"],
                    primary_source_id=ctx["src_ext_id"], model="USD", full_name="Synth USD",
                    internal_dedup_key="bad-usd", signature_completeness="complete", variant_identity_status="verified_exact_variant",
                    image_path="/img.jpg", reference_price_amount=Decimal("999.00"), reference_price_currency="USD",
                    reference_price_type="official_mrp", reference_price_origin="external", is_demo=False, data_origin="external",
                    schema_version="step2b_v1", schema_normalization_level="detailed_schema_mapped",
                ))
                s.commit()

        with self.assertRaises(IntegrityError):
            with Session(self.admin_engine) as s:
                s.add(ProductVariant(
                    id="bad-sentinel", family_id="fam-studio-hp", category_id="headphones", brand_id=ctx["brand_id"],
                    primary_source_id=ctx["src_demo_id"], model="BadHP", full_name="Synth BadHP",
                    internal_dedup_key="bad-sentinel", signature_completeness="complete", variant_identity_status="unverified_demo",
                    image_path="/img.jpg", is_demo=True, data_origin="demo", schema_version="step2b_v1", schema_normalization_level="baseline_schema_mapped",
                    capabilities={"is_battery_powered": False}, objective_specs={"battery_hours": 99},
                ))
                s.commit()

        with self.assertRaises(IntegrityError):
            with Session(self.admin_engine) as s:
                s.add(ProductEvaluation(
                    variant_id="syn-lap-alpha", category_id="headphones", source_id=ctx["src_ext_id"],
                    metric_key="sound_score", metric_value=Decimal("8.00"), metric_status="present",
                    scoring_version="legacy_demo_v1", evaluation_origin="editorial_review",
                    verification_status="verified", evaluated_at=datetime.now(timezone.utc),
                ))
                s.commit()

        # Verified real offer missing match_evidence or violating last_checked >= last_verified rejected
        now_t = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
        earlier_t = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)
        with self.assertRaises(IntegrityError):
            with Session(self.admin_engine) as s:
                s.add(RetailerOffer(
                    variant_id="syn-lap-alpha", retailer_id=ctx["ret1_id"], source_id=ctx["src_ext_id"],
                    retailer_listing_id="L-EMPTY-EVID", listing_url="https://store.example/l1", offer_scope="platform_selected",
                    item_condition="new", variant_config_fingerprint="alpha-16-512", price_amount=Decimal("68500.00"),
                    currency="INR", availability_status="in_stock", is_demo=False, data_origin="external",
                    offer_verification="verified", variant_match_confidence="spec_matched", match_evidence={},
                    last_checked_at=now_t, last_verified_at=now_t,
                ))
                s.commit()

        with self.assertRaises(IntegrityError):
            with Session(self.admin_engine) as s:
                s.add(RetailerOffer(
                    variant_id="syn-lap-alpha", retailer_id=ctx["ret1_id"], source_id=ctx["src_ext_id"],
                    retailer_listing_id="L-BAD-TS", listing_url="https://store.example/l2", offer_scope="platform_selected",
                    item_condition="new", variant_config_fingerprint="alpha-16-512", price_amount=Decimal("68500.00"),
                    currency="INR", availability_status="in_stock", is_demo=False, data_origin="external",
                    offer_verification="verified", variant_match_confidence="exact_verified",
                    match_evidence={"match_method": "gtin", "evidence_source": "api", "matched_identifier": "00036000291452"},
                    last_checked_at=earlier_t, last_verified_at=now_t,
                ))
                s.commit()

        # Demo verification lock rejects demo offer or observation marked verified
        with self.assertRaises(IntegrityError):
            with Session(self.admin_engine) as s:
                s.add(RetailerOffer(
                    variant_id="syn-hp-wired", retailer_id=ctx["ret2_id"], source_id=ctx["src_demo_id"],
                    retailer_listing_id="D1", listing_url="https://demo.example/d1", offer_scope="platform_selected",
                    price_amount=Decimal("8990.00"), currency="INR", is_demo=True, data_origin="demo",
                    offer_verification="verified", variant_match_confidence="demo_illustrative",
                ))
                s.commit()

    def test_historical_dedup_provenance_supersession_and_multi_quarantine(self):
        now_t = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
        with Session(self.admin_engine, expire_on_commit=False) as s:
            ctx = self._seed_minimal_taxonomy(s)
            s.add_all([
                ProductVariant(
                    id="syn-lap-alpha", family_id="fam-alpha", category_id="laptops", brand_id=ctx["brand_id"],
                    primary_source_id=ctx["src_ext_id"], model="AlphaBook 14", full_name="SynthBrand AlphaBook 14",
                    internal_dedup_key="alpha-16-512", signature_completeness="complete", variant_identity_status="verified_exact_variant",
                    image_path="/img.jpg", reference_price_amount=Decimal("72000.00"), reference_price_currency="INR",
                    reference_price_type="official_mrp", reference_price_origin="external",
                    is_demo=False, data_origin="external", schema_version="step2b_v1", schema_normalization_level="detailed_schema_mapped",
                    catalog_position=0,
                ),
                ProductVariant(
                    id="syn-hp-wired", family_id="fam-studio-hp", category_id="headphones", brand_id=ctx["brand_id"],
                    primary_source_id=ctx["src_demo_id"], model="StudioWire", full_name="SynthBrand StudioWire",
                    internal_dedup_key="wired-demo", signature_completeness="complete", variant_identity_status="unverified_demo",
                    image_path="/img.jpg", reference_price_amount=Decimal("8990.00"), reference_price_currency="INR",
                    reference_price_type="demo_reference", reference_price_origin="demo",
                    is_demo=True, data_origin="demo", schema_version="step2b_v1", schema_normalization_level="baseline_schema_mapped",
                    catalog_position=1,
                ),
            ])
            s.flush()
            o1 = RetailerOffer(
                variant_id="syn-lap-alpha", retailer_id=ctx["ret1_id"], source_id=ctx["src_ext_id"],
                retailer_listing_id="L1", listing_url="https://store/1", offer_scope="marketplace_seller",
                seller_id_external="S1", seller_name="SellerOne", item_condition="new", variant_config_fingerprint="16gb-512gb",
                price_amount=Decimal("68500.00"), currency="INR", availability_status="in_stock",
                is_demo=False, data_origin="external", offer_verification="verified", variant_match_confidence="spec_matched",
                match_evidence={"match_method": "spec", "evidence_source": "api", "spec_completeness": "complete", "is_exact_config_verified": "true", "matched_specs": {"ram_gb": 16}},
                last_checked_at=now_t, last_verified_at=now_t,
            )
            # Second distinct marketplace seller on same listing_id stays separate via seller_id_external
            o2 = RetailerOffer(
                variant_id="syn-lap-alpha", retailer_id=ctx["ret1_id"], source_id=ctx["src_ext_id"],
                retailer_listing_id="L1", listing_url="https://store/1", offer_scope="marketplace_seller",
                seller_id_external="S2", seller_name="SellerTwo", item_condition="refurbished", variant_config_fingerprint="16gb-512gb",
                price_amount=Decimal("59000.00"), currency="INR", availability_status="in_stock",
                is_demo=False, data_origin="external", offer_verification="unverified", variant_match_confidence="unconfirmed",
            )
            s.add_all([o1, o2])
            s.flush()
            o1_id = o1.id

            # Two simultaneous independent quarantine conflicts on same variant
            q1 = QuarantineRecord(
                entity_scope="offer", variant_id="syn-lap-alpha", retailer_id=ctx["ret1_id"], source_id=ctx["src_ext_id"],
                conflict_dedup_key="c-ret1", status="quarantined", conflict_type="variant_spec_mismatch",
                conflicting_fields=["storage_gb"], conflict_reason="Ret1 mismatch.", original_payload={"offers": []}, data_origin="external",
            )
            q2 = QuarantineRecord(
                entity_scope="offer", variant_id="syn-lap-alpha", retailer_id=ctx["ret2_id"], source_id=ctx["src_demo_id"],
                conflict_dedup_key="c-ret2", status="pending_review", conflict_type="variant_spec_mismatch",
                conflicting_fields=["ram_gb"], conflict_reason="Ret2 mismatch.", original_payload={"offers": []}, data_origin="demo",
            )
            q_hist = QuarantineRecord(
                entity_scope="price_history_series", variant_id="syn-lap-alpha", source_id=ctx["src_demo_id"],
                conflict_dedup_key="h-ambig", status="quarantined", conflict_type="ambiguous_variant_history",
                conflicting_fields=[], conflict_reason="Ambiguous history series.", original_payload={"history": []}, data_origin="demo",
            )
            s.add_all([q1, q2, q_hist])
            s.flush()
            q1_id = q1.id
            q_hist_id = q_hist.id

            s.add(RetailerOffer(
                variant_id="syn-lap-alpha", retailer_id=ctx["ret2_id"], source_id=ctx["src_demo_id"],
                quarantine_record_id=q2.id, quarantine_entity_scope="offer",
                retailer_listing_id="Q2", listing_url="https://ret2/q2", offer_scope="platform_selected",
                price_amount=Decimal("65000.00"), currency="INR", is_demo=True, data_origin="demo",
                variant_match_confidence="demo_illustrative", is_quarantined=True,
            ))
            # Daily observation deduplication
            s.add(PriceObservation(
                variant_id="syn-lap-alpha", retailer_id=ctx["ret1_id"], retailer_offer_id=o1_id, source_id=ctx["src_ext_id"],
                retailer_listing_id_snapshot="L1", seller_id_external_snapshot="S1", seller_name_snapshot="SellerOne",
                variant_config_fingerprint_snapshot="16gb-512gb", item_condition="new", price_type="listing",
                observed_price_amount=Decimal("68500.00"), currency="INR", observation_granularity="date",
                observed_date=date(2026, 12, 4), observed_at=None, is_demo=False, data_origin="external", verification_status="verified",
            ))
            # Versioned provenance chain
            h_old = hashlib.sha256(b"old").hexdigest()
            h_new = hashlib.sha256(b"new").hexdigest()
            fp_new = FieldProvenance(
                variant_id="syn-lap-alpha", source_id=ctx["src_ext_id"], field_group="objective_spec", field_key="ram_gb",
                field_state="present", raw_value_text="16 GB", data_origin="external", verification_status="verified",
                verified_at=now_t, is_current=True, evidence_hash=h_new,
            )
            s.add(fp_new)
            s.flush()
            fp_new_id = fp_new.id
            s.add(FieldProvenance(
                variant_id="syn-lap-alpha", source_id=ctx["src_demo_id"], field_group="objective_spec", field_key="ram_gb",
                field_state="present", raw_value_text="16", data_origin="demo", verification_status="unverified",
                is_current=False, superseded_at=now_t, superseded_by_id=fp_new_id, evidence_hash=h_old,
            ))
            s.commit()

        # Quarantined & unconfirmed offers excluded from active bundle; multi-conflict aggregated cleanly
        active_bundle = self.repos.offers.get_variant_offers("syn-lap-alpha")
        assert active_bundle is not None
        self.assertEqual(len(active_bundle["offers"]), 1)
        self.assertEqual(active_bundle["offers"][0]["seller_id_external"], "S1")
        q_bundle = self.repos.offers.get_quarantined_entry("syn-lap-alpha")
        assert q_bundle is not None
        self.assertEqual(q_bundle["conflict_count"], 2)
        self.assertEqual(q_bundle["conflicting_fields"], ["storage_gb", "ram_gb"])

        # Cross-variant offer observation FK rejected
        with self.assertRaises(IntegrityError):
            with Session(self.admin_engine) as s:
                s.add(PriceObservation(
                    variant_id="syn-lap-alpha", retailer_id=ctx["ret2_id"], retailer_offer_id=o1_id, source_id=ctx["src_ext_id"],
                    price_type="listing", observed_price_amount=Decimal("68500.00"), currency="INR",
                    observation_granularity="date", observed_date=date(2026, 12, 3), observed_at=None,
                    is_demo=False, data_origin="external", verification_status="verified",
                ))
                s.commit()

        # Cross-scope quarantine link rejected (offer linking to price_history_series quarantine)
        with self.assertRaises(IntegrityError):
            with Session(self.admin_engine) as s:
                s.add(RetailerOffer(
                    variant_id="syn-lap-alpha", retailer_id=ctx["ret2_id"], source_id=ctx["src_demo_id"],
                    quarantine_record_id=q_hist_id, quarantine_entity_scope="offer",
                    retailer_listing_id="Q-BAD-SCOPE", listing_url="https://ret2/bad", offer_scope="platform_selected",
                    price_amount=Decimal("65000.00"), currency="INR", is_demo=True, data_origin="demo",
                    variant_match_confidence="demo_illustrative", is_quarantined=True,
                ))
                s.commit()

        # Cross-variant field_provenance supersession link rejected by composite FK
        with self.assertRaises(IntegrityError):
            with Session(self.admin_engine) as s:
                s.add(FieldProvenance(
                    variant_id="syn-hp-wired", source_id=ctx["src_demo_id"], field_group="objective_spec", field_key="ram_gb",
                    field_state="present", raw_value_text="16", data_origin="demo", verification_status="unverified",
                    is_current=False, superseded_at=now_t, superseded_by_id=fp_new_id, evidence_hash=hashlib.sha256(b"x").hexdigest(),
                ))
                s.commit()

        # Duplicate daily observation retry rejected
        with self.assertRaises(IntegrityError):
            with Session(self.admin_engine) as s:
                s.add(PriceObservation(
                    variant_id="syn-lap-alpha", retailer_id=ctx["ret1_id"], retailer_offer_id=o1_id, source_id=ctx["src_ext_id"],
                    retailer_listing_id_snapshot="L1", seller_id_external_snapshot="S1", seller_name_snapshot="SellerOne",
                    variant_config_fingerprint_snapshot="16gb-512gb", item_condition="new", price_type="listing",
                    observed_price_amount=Decimal("68500.00"), currency="INR", observation_granularity="date",
                    observed_date=date(2026, 12, 4), observed_at=None, is_demo=False, data_origin="external", verification_status="verified",
                ))
                s.commit()

    def test_live_repos_batching_effective_price_snapshot_isolation_and_readonly(self):
        today_ts = datetime.now(timezone.utc)
        with Session(self.admin_engine, expire_on_commit=False) as s:
            ctx = self._seed_minimal_taxonomy(s)
            s.add_all([
                ProductVariant(
                    id="syn-lap-alpha", family_id="fam-alpha", category_id="laptops", brand_id=ctx["brand_id"],
                    primary_source_id=ctx["src_ext_id"], model="AlphaBook 14", full_name="SynthBrand AlphaBook 14",
                    internal_dedup_key="alpha-16-512", signature_completeness="complete", variant_identity_status="verified_exact_variant",
                    image_path="/img.jpg", reference_price_amount=Decimal("72000.00"), reference_price_currency="INR",
                    reference_price_type="official_mrp", reference_price_origin="external", rating=Decimal("4.80"), review_count=120,
                    rating_origin="external", rating_verification="verified", is_demo=False, data_origin="external", spec_verification="verified",
                    schema_version="step2b_v1", schema_normalization_level="detailed_schema_mapped",
                    objective_specs={"processor": "Ryzen 7", "gpu": "Integrated", "ram_gb": 16, "storage_gb": 512, "display_size_in": 14.0, "refresh_hz": 120, "battery_hours": 12.0, "weight_kg": 1.3, "battery_wh": None},
                    spec_field_states={"processor": "present", "ram_gb": "present", "storage_gb": "present", "battery_wh": "missing"},
                    catalog_position=0,
                ),
                ProductVariant(
                    id="syn-lap-beta", family_id="fam-alpha", category_id="laptops", brand_id=ctx["brand_id"],
                    primary_source_id=ctx["src_ext_id"], model="AlphaBook 15", full_name="SynthBrand AlphaBook 15",
                    internal_dedup_key="alpha-8-256", signature_completeness="complete", variant_identity_status="verified_exact_variant",
                    image_path="/img.jpg", reference_price_amount=Decimal("62000.00"), reference_price_currency="INR",
                    reference_price_type="official_mrp", reference_price_origin="external", rating=Decimal("4.30"), review_count=50,
                    rating_origin="external", rating_verification="verified", is_demo=False, data_origin="external", spec_verification="verified",
                    schema_version="step2b_v1", schema_normalization_level="detailed_schema_mapped",
                    objective_specs={"processor": "Ryzen 5", "gpu": "Integrated", "ram_gb": 8, "storage_gb": 256, "display_size_in": 15.6, "refresh_hz": 60, "battery_hours": 9.0, "weight_kg": 1.6, "battery_wh": None},
                    spec_field_states={"processor": "present", "ram_gb": "present", "storage_gb": "present", "battery_wh": "missing"},
                    catalog_position=1,
                ),
            ])
            s.flush()
            s.add_all([
                ProductEvaluation(
                    variant_id="syn-lap-alpha", category_id="laptops", source_id=ctx["src_ext_id"],
                    metric_key="cpu_score", metric_value=Decimal("8.80"), scale_label="/10", scale_max=Decimal("10.00"),
                    metric_status="present", scoring_version="legacy_demo_v1", evaluation_origin="lab_benchmark",
                    verification_status="verified", is_independent_benchmark=True, evaluated_at=today_ts,
                ),
                ProductEvaluation(
                    variant_id="syn-lap-beta", category_id="laptops", source_id=ctx["src_ext_id"],
                    metric_key="cpu_score", metric_value=Decimal("7.10"), scale_label="/10", scale_max=Decimal("10.00"),
                    metric_status="present", scoring_version="legacy_demo_v1", evaluation_origin="lab_benchmark",
                    verification_status="verified", is_independent_benchmark=True, evaluated_at=today_ts,
                ),
                RetailerOffer(
                    variant_id="syn-lap-alpha", retailer_id=ctx["ret1_id"], source_id=ctx["src_ext_id"],
                    retailer_listing_id="ITEM-1", listing_url="https://store.example/1", offer_scope="platform_selected",
                    item_condition="new", variant_config_fingerprint="16gb-512gb", price_amount=Decimal("68500.00"),
                    currency="INR", availability_status="in_stock", availability_label="In Stock", is_demo=False,
                    data_origin="external", offer_verification="verified", variant_match_confidence="spec_matched",
                    match_evidence={"match_method": "spec", "evidence_source": "api", "spec_completeness": "complete", "is_exact_config_verified": "true", "matched_specs": {"ram_gb": 16}},
                    last_checked_at=today_ts, last_verified_at=today_ts,
                ),
                PriceObservation(
                    variant_id="syn-lap-alpha", retailer_id=None, source_id=ctx["src_demo_id"],
                    item_condition="unknown", price_type="demo_reference", observed_price_amount=Decimal("71000.00"),
                    currency="INR", observation_granularity="month", observed_date=date(2026, 11, 1),
                    observed_at=None, is_demo=True, data_origin="demo", verification_status="unverified",
                ),
                PriceObservation(
                    variant_id="syn-lap-beta", retailer_id=None, source_id=ctx["src_demo_id"],
                    item_condition="unknown", price_type="demo_reference", observed_price_amount=Decimal("61000.00"),
                    currency="INR", observation_granularity="month", observed_date=date(2026, 11, 1),
                    observed_at=None, is_demo=True, data_origin="demo", verification_status="unverified",
                ),
            ])
            s.commit()

        # Verify N+1 prevention via SQLAlchemy cursor execution counter
        stmts = []

        def _track_sql(conn, cursor, statement, parameters, context, executemany):
            if statement.lstrip().upper().startswith("SELECT"):
                stmts.append(statement)

        event.listen(self.ro_manager.engine, "before_cursor_execute", _track_sql)
        try:
            stmts.clear()
            batch_prods = self.repos.products.get_by_ids(["syn-lap-alpha", "syn-lap-beta"])
            self.assertEqual(list(batch_prods.keys()), ["syn-lap-alpha", "syn-lap-beta"])
            self.assertEqual(len(stmts), 2)  # 1 product SELECT + 1 batch evaluation SELECT

            stmts.clear()
            batch_offers = self.repos.offers.get_offers_by_product_ids(["syn-lap-alpha", "syn-lap-beta"])
            self.assertEqual(list(batch_offers.keys()), ["syn-lap-alpha"])
            self.assertEqual(len(stmts), 1)

            stmts.clear()
            batch_hist = self.repos.price_history.get_histories_by_product_ids(["syn-lap-alpha", "syn-lap-beta"])
            self.assertEqual(set(batch_hist.keys()), {"syn-lap-alpha", "syn-lap-beta"})
            self.assertEqual(len(stmts), 1)
        finally:
            event.remove(self.ro_manager.engine, "before_cursor_execute", _track_sql)

        # Deterministic ordering, brand filter, pagination & effective price policy boundary
        self.assertEqual([p["id"] for p in self.repos.products.list_by_category("laptops", max_price=70000)], ["syn-lap-beta"])
        self.assertEqual([p["id"] for p in self.repos.products.list_by_category("laptops", brand="synthbrand")], ["syn-lap-alpha", "syn-lap-beta"])
        self.assertEqual([p["id"] for p in self.repos.products.list_by_category("laptops", offset=1, limit=1)], ["syn-lap-beta"])

        rec = recommend_products("laptops", {"usage": "programming", "budget": 70000}, {"budget": True}, repositories=self.repos)
        self.assertEqual([r["id"] for r in rec["recommendations"]], ["syn-lap-alpha", "syn-lap-beta"])
        self.assertEqual(rec["recommendations"][0]["effective_price"], 68500.0)

        # Snapshot isolation check: concurrent commit does not mutate mid-transaction REPEATABLE READ read
        with self.ro_manager.read_session() as s_ro:
            before = s_ro.execute(text("SELECT reference_price_amount FROM product_variants WHERE id = 'syn-lap-alpha'")).scalar_one()
            with Session(self.admin_engine) as s_wr:
                s_wr.execute(text("UPDATE product_variants SET reference_price_amount = 99000.00 WHERE id = 'syn-lap-alpha'"))
                s_wr.commit()
            after = s_ro.execute(text("SELECT reference_price_amount FROM product_variants WHERE id = 'syn-lap-alpha'")).scalar_one()
            self.assertEqual(before, after)

        flask_app = create_app(self.repos)
        self.assertEqual(flask_app.test_client().get("/api/health").get_json()["total_products"], 2)
        self.assertEqual(self.ro_manager.engine.pool.checkedout(), 0)

        with self.assertRaises(DataSourceUnavailableError):
            with self.ro_manager.read_session() as s_ro:
                s_ro.execute(text("DELETE FROM categories"))


if __name__ == "__main__":
    unittest.main()
