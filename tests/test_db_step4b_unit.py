"""
Step 4B PostgreSQL Architecture, Safeguards & Offline Repository Verification Tests.

These unit tests verify models, Alembic offline DDL, GTIN normalization & check-digit
math, strict env/role configuration guards, fail-closed `503` handling, session lifecycle,
evaluation precedence, multi-conflict aggregation, and SQL compilation without substituting
SQLite or fabricating live PostgreSQL execution.
"""

from contextlib import contextmanager, redirect_stdout
from datetime import date, datetime, timezone
from decimal import Decimal
import io
import os
import tempfile
from unittest.mock import patch
import unittest

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError
from sqlalchemy.schema import CreateIndex, CreateTable

from app import create_app
from backend.db.config import (
    DatabaseConfig,
    DatabaseConfigurationError,
    load_dotenv_file,
    load_runtime_database_config,
    load_test_database_url,
    mask_database_url,
    resolve_storage_backend,
)
from backend.db.eval_policy import assemble_variant_evaluation_payload
from backend.db.gtin import compute_gs1_check_digit, is_valid_gs1_gtin14, normalize_gtin
from backend.db.models import (
    Base,
    PriceObservation,
    ProductVariant,
    QuarantineRecord,
    RetailerOffer,
)
from backend.db.session import ReadOnlySessionManager
from backend.repositories import (
    DataSourceUnavailableError,
    InvalidRepositoryQueryError,
    OfferRepository,
    PostgreSQLOfferRepository,
    PostgreSQLPriceHistoryRepository,
    PostgreSQLProductRepository,
    PriceHistoryRepository,
    ProductRepository,
    RepositoryContainer,
    create_postgres_repositories,
)
from backend.repositories.postgres import (
    _aggregate_quarantined_history_records,
    _aggregate_quarantined_offer_records,
    _serialize_observation_row,
    _serialize_offer_row,
    _serialize_variant_row,
)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Step4BUnitAndSchemaTests(unittest.TestCase):
    def test_gtin_normalization_and_gs1_check_digit_validation(self):
        # Canonical 12-digit UPC and 13-digit EAN of same trade item normalize identically
        upc = normalize_gtin("036000291452")
        ean = normalize_gtin("0036000291452")
        self.assertEqual(upc["gtin_14"], "00036000291452")
        self.assertEqual(upc["gtin_14"], ean["gtin_14"])
        self.assertEqual(upc["gtin_format"], "UPC-12")
        self.assertEqual(ean["gtin_format"], "EAN-13")

        gtin8 = normalize_gtin("9638-5074")
        self.assertEqual(gtin8["gtin_14"], "00000096385074")
        self.assertEqual(gtin8["gtin_format"], "GTIN-8")
        self.assertTrue(is_valid_gs1_gtin14(gtin8["gtin_14"]))
        self.assertEqual(compute_gs1_check_digit("0003600029145"), "2")

        for bad in ("", "abc1234567890", "12345", "036000291459"):
            with self.assertRaises(ValueError):
                normalize_gtin(bad)
        self.assertFalse(is_valid_gs1_gtin14("00036000291459"))

    def test_config_isolates_runtime_roles_rejects_sqlite_and_masks_passwords(self):
        self.assertEqual(resolve_storage_backend({}), "memory")
        self.assertEqual(resolve_storage_backend({"TECHWISEE_STORAGE_BACKEND": "postgres"}), "postgres")

        for bad_backend in ("sqlite", "mysql", "auto"):
            with self.assertRaises(DatabaseConfigurationError):
                resolve_storage_backend({"TECHWISEE_STORAGE_BACKEND": bad_backend})

        # Reject SQLite anywhere
        with self.assertRaises(DatabaseConfigurationError):
            load_runtime_database_config({"TECHWISEE_DATABASE_URL": "sqlite:///local.db"})
        with self.assertRaises(DatabaseConfigurationError):
            load_test_database_url({"TECHWISEE_TEST_DATABASE_URL": "sqlite+pysqlite:///:memory:"})

        # Elevated migration/ingestion credentials must NEVER leak into runtime app config
        elevated_only = {
            "TECHWISEE_MIGRATION_DATABASE_URL": "postgresql+psycopg://techwisee_migrator:secret@localhost:5432/techwisee",
            "TECHWISEE_INGESTION_DATABASE_URL": "postgresql+psycopg://techwisee_ingest:secret@localhost:5432/techwisee",
        }
        with self.assertRaises(DatabaseConfigurationError):
            load_runtime_database_config(elevated_only)

        cfg = load_runtime_database_config({
            "TECHWISEE_DATABASE_URL": "postgresql://techwisee_app_ro:TopSecret123@127.0.0.1:5432/techwisee",
            "TECHWISEE_DB_STATEMENT_TIMEOUT_MS": "3000",
        })
        self.assertEqual(cfg.url.drivername, "postgresql+psycopg")
        self.assertNotIn("TopSecret123", cfg.masked_url)
        self.assertNotIn("TopSecret123", mask_database_url("postgresql+psycopg://u:TopSecret123@h:5432/db"))

    def test_dotenv_loader_respects_explicit_shell_overrides(self):
        with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False, encoding="utf-8") as tf:
            tf.write(
                "# Comment line\n"
                "TECHWISEE_TEST_ENV_ONLY=from_file\n"
                "TECHWISEE_TEST_QUOTED=\"quoted value # preserved\"\n"
                "TECHWISEE_TEST_OVERRIDE=from_file_ignored\n"
            )
            tmp_path = tf.name
        try:
            with patch.dict(os.environ, {"TECHWISEE_TEST_OVERRIDE": "from_shell"}, clear=False):
                parsed = load_dotenv_file(tmp_path)
                self.assertEqual(parsed["TECHWISEE_TEST_ENV_ONLY"], "from_file")
                self.assertEqual(os.environ.get("TECHWISEE_TEST_ENV_ONLY"), "from_file")
                self.assertEqual(os.environ.get("TECHWISEE_TEST_QUOTED"), "quoted value # preserved")
                self.assertEqual(os.environ.get("TECHWISEE_TEST_OVERRIDE"), "from_shell")
                os.environ.pop("TECHWISEE_TEST_ENV_ONLY", None)
                os.environ.pop("TECHWISEE_TEST_QUOTED", None)
        finally:
            os.remove(tmp_path)

    def test_sqlalchemy_12_tables_compile_and_enforce_safeguards(self):
        expected_tables = {
            "categories",
            "brands",
            "product_families",
            "data_sources",
            "ingestion_runs",
            "product_variants",
            "quarantine_records",
            "product_evaluations",
            "retailers",
            "retailer_offers",
            "price_observations",
            "field_provenance",
        }
        self.assertEqual(set(Base.metadata.tables.keys()), expected_tables)

        dialect = postgresql.dialect()
        ddl_chunks = []
        for table in Base.metadata.sorted_tables:
            ddl_chunks.append(str(CreateTable(table).compile(dialect=dialect)))
            for idx in table.indexes:
                ddl_chunks.append(str(CreateIndex(idx).compile(dialect=dialect)))
        full_ddl = "\n".join(ddl_chunks)

        # Safeguard A: verification & spec-match evidence + timestamp order
        self.assertIn("fn_is_valid_gs1_gtin14", full_ddl)
        self.assertIn("verified_offer_evidence_gate", full_ddl)
        self.assertIn("spec_matched_verified_config_guard", full_ddl)
        self.assertIn("exact_verified_identifier_guard", full_ddl)
        self.assertIn("last_checked_at >= last_verified_at", full_ddl)

        # Safeguard B: marketplace & multi-granularity history identity
        self.assertIn("seller_id_external_snapshot", full_ddl)
        self.assertIn("variant_config_fingerprint", full_ddl)
        self.assertIn("uq_ro_listing_seller_cond_cfg", full_ddl)
        self.assertIn("uq_po_month", full_ddl)
        self.assertIn("uq_po_date", full_ddl)
        self.assertIn("uq_po_timestamp", full_ddl)

        # Safeguard C: non-overwriting provenance with same-field supersession FK
        self.assertIn("fk_fp_superseded_same_field", full_ddl)
        self.assertIn("uq_fp_current_winner", full_ddl)
        self.assertIn("uq_fp_idempotent_current", full_ddl)

        # Safeguard E/F & Relational consistency
        self.assertIn("fk_pv_family_cat_brand", full_ddl)
        self.assertIn("fk_pe_variant_cat", full_ddl)
        self.assertIn("fk_ro_quarantine_scope", full_ddl)
        self.assertIn("fk_po_offer_var_ret", full_ddl)
        self.assertIn("fk_po_quarantine_scope", full_ddl)
        self.assertIn("no_battery_sentinel", full_ddl)

        # Ensure item_condition and variant_match_confidence never default to verified/new
        ro_cols = Base.metadata.tables["retailer_offers"].c
        self.assertEqual(str(ro_cols.item_condition.server_default.arg), "'unknown'")
        self.assertEqual(str(ro_cols.variant_match_confidence.server_default.arg), "'unconfirmed'")
        self.assertIsNone(ro_cols.last_checked_at.server_default)
        self.assertIsNone(ro_cols.last_verified_at.server_default)

    def test_alembic_offline_sql_upgrade_and_downgrade(self):
        up_buf = io.StringIO()
        down_buf = io.StringIO()
        cfg = Config(os.path.join(REPO_ROOT, "alembic.ini"))
        cfg.set_main_option("script_location", os.path.join(REPO_ROOT, "alembic"))
        with redirect_stdout(up_buf):
            command.upgrade(cfg, "head", sql=True)
        up_sql = up_buf.getvalue()

        cfg_down = Config(os.path.join(REPO_ROOT, "alembic.ini"))
        cfg_down.set_main_option("script_location", os.path.join(REPO_ROOT, "alembic"))
        with redirect_stdout(down_buf):
            command.downgrade(cfg_down, "0001_initial_postgresql_schema:base", sql=True)
        down_sql = down_buf.getvalue()

        self.assertIn("CREATE OR REPLACE FUNCTION public.fn_is_valid_gs1_gtin14", up_sql)
        self.assertIn("CREATE TABLE product_variants", up_sql)
        self.assertIn("CREATE TABLE price_observations", up_sql)
        self.assertIn("DROP TABLE field_provenance", down_sql)
        self.assertIn("DROP FUNCTION IF EXISTS public.fn_is_valid_gs1_gtin14", down_sql)

    def test_evaluation_precedence_honors_scale_and_scoring_version(self):
        # Unknown metric set stays honest (not stamped demo_editorial)
        empty_eval = assemble_variant_evaluation_payload("laptops", [])
        self.assertIsNone(empty_eval["evaluation_origin"])
        self.assertIsNone(empty_eval["scoring_version"])
        self.assertEqual(empty_eval["scores"], {})

        # Higher configured scoring_version & compatible `/10` wins cleanly; unknown lower scale preserved
        rows = [
            {
                "id": 1,
                "metric_key": "cpu_score",
                "metric_value": Decimal("8.4"),
                "scale_label": "/10",
                "scale_min": None,
                "scale_max": Decimal("10.0"),
                "scale_note": "Unknown lower bound",
                "metric_status": "present",
                "scoring_version": "legacy_demo_v1",
                "evaluation_origin": "demo_editorial",
                "verification_status": "unverified",
                "is_independent_benchmark": False,
                "source_note": "Demo heuristic",
                "source_display_name": "Demo",
                "source_trust_tier": "unverified",
                "evaluated_at": None,
            },
            {
                "id": 2,
                "metric_key": "cpu_score",
                "metric_value": Decimal("9.1"),
                "scale_label": "/10",
                "scale_min": Decimal("0.0"),
                "scale_max": Decimal("10.0"),
                "scale_note": "0-10 normalized lab benchmark",
                "metric_status": "present",
                "scoring_version": "step4_verified_v2",
                "evaluation_origin": "lab_benchmark",
                "verification_status": "verified",
                "is_independent_benchmark": True,
                "source_note": "Verified Lab Suite",
                "source_display_name": "Lab Feed",
                "source_trust_tier": "verified_feed",
                "evaluated_at": datetime(2026, 12, 1, tzinfo=timezone.utc),
            },
            {
                "id": 3,
                "metric_key": "gpu_score",
                "metric_value": Decimal("5.2"),
                "scale_label": "/10",
                "scale_min": None,
                "scale_max": Decimal("10.0"),
                "scale_note": "Unknown lower bound",
                "metric_status": "present",
                "scoring_version": "legacy_demo_v1",
                "evaluation_origin": "demo_editorial",
                "verification_status": "unverified",
                "is_independent_benchmark": False,
                "source_note": "Demo heuristic",
                "source_display_name": "Demo",
                "source_trust_tier": "unverified",
                "evaluated_at": None,
            },
        ]
        payload = assemble_variant_evaluation_payload("laptops", rows)
        self.assertEqual(payload["scores"]["cpu_score"], 9.1)
        self.assertEqual(payload["scores"]["gpu_score"], 5.2)
        self.assertEqual(payload["metrics"]["cpu_score"]["scoring_version"], "step4_verified_v2")
        self.assertEqual(payload["metrics"]["gpu_score"]["scoring_version"], "legacy_demo_v1")
        self.assertNotIn("scale_min", payload["metrics"]["gpu_score"])
        self.assertEqual(payload["metrics"]["cpu_score"]["scale_min"], 0.0)

    def test_spec_matched_offer_downgraded_if_variant_specs_incomplete(self):
        now_ts = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
        offer = RetailerOffer(
            variant_id="syn-1",
            retailer_id=1,
            source_id=1,
            retailer_listing_id="ASIN123",
            listing_url="https://retailer.example/item",
            offer_scope="platform_selected",
            item_condition="new",
            variant_config_fingerprint="16gb-512gb",
            price_amount=Decimal("68500.00"),
            currency="INR",
            discount_verified=False,
            availability_status="in_stock",
            availability_label="In Stock",
            is_demo=False,
            data_origin="external",
            offer_verification="verified",
            variant_match_confidence="spec_matched",
            match_evidence={"match_method": "spec_hash", "evidence_source": "feed"},
            is_quarantined=False,
            last_checked_at=now_ts,
            last_verified_at=now_ts,
        )
        offer.is_available = True  # type: ignore[misc]

        incomplete = _serialize_offer_row(offer, "RetailerA", "partial_missing_specs")
        self.assertEqual(incomplete["offer_verification"], "unverified")

        complete = _serialize_offer_row(offer, "RetailerA", "complete")
        self.assertEqual(complete["offer_verification"], "verified")

    def test_multi_conflict_quarantine_aggregation_preserves_contract(self):
        q1 = QuarantineRecord(
            id=10,
            entity_scope="offer_bundle",
            variant_id="lap-zenbook-14",
            source_id=1,
            retailer_id=1,
            conflict_dedup_key="c1",
            status="quarantined",
            conflict_type="variant_spec_mismatch",
            conflicting_fields=["storage_gb"],
            conflict_reason="Retailer 1 reports 512 GB vs 1024 GB.",
            original_payload={"variant_label": "512 GB OLED", "offers": []},
            data_origin="demo",
            quarantined_at=datetime(2026, 12, 4, 0, 0, tzinfo=timezone.utc),
        )
        q2 = QuarantineRecord(
            id=11,
            entity_scope="offer",
            variant_id="lap-zenbook-14",
            source_id=2,
            retailer_id=2,
            conflict_dedup_key="c2",
            status="pending_review",
            conflict_type="variant_spec_mismatch",
            conflicting_fields=["ram_gb"],
            conflict_reason="Retailer 2 reports 8 GB RAM vs 16 GB.",
            original_payload={"variant_label": "8 GB RAM", "offers": []},
            data_origin="external",
            quarantined_at=datetime(2026, 12, 4, 1, 0, tzinfo=timezone.utc),
        )
        agg = _aggregate_quarantined_offer_records("lap-zenbook-14", [q1, q2], [])
        assert agg is not None
        self.assertEqual(agg["conflicting_fields"], ["storage_gb", "ram_gb"])
        self.assertIn("Retailer 1 reports 512 GB", agg["conflict_reason"])
        self.assertIn("Retailer 2 reports 8 GB", agg["conflict_reason"])
        self.assertEqual(agg["conflict_count"], 2)

    def test_postgres_backend_fails_closed_with_503_and_never_falls_back_to_demo(self):
        # Empty postgres config raises loudly
        with patch.dict(os.environ, {"TECHWISEE_STORAGE_BACKEND": "postgres"}, clear=True):
            with self.assertRaises(DataSourceUnavailableError):
                create_app()

        # Protocol checks
        dummy_cfg = load_runtime_database_config({
            "TECHWISEE_DATABASE_URL": "postgresql+psycopg://app_ro:SecretPass@127.0.0.1:5432/techwisee"
        })
        container, mgr = create_postgres_repositories(config=dummy_cfg)
        try:
            self.assertIsInstance(container.products, ProductRepository)
            self.assertIsInstance(container.offers, OfferRepository)
            self.assertIsInstance(container.price_history, PriceHistoryRepository)

            # Force connection outage cleanly without needing live PostgreSQL
            with patch.object(mgr, "_open_readonly_session", side_effect=OperationalError("stmt", {}, Exception("connection refused"))):
                client = create_app(container).test_client()
                for method, path, body in (
                    ("GET", "/api/health", None),
                    ("GET", "/api/products", None),
                    ("GET", "/api/discoveries", None),
                    ("GET", "/api/price-radar", None),
                    ("POST", "/api/recommend", {"category_id": "laptops", "answers": {"usage": "programming"}}),
                ):
                    resp = client.get(path) if method == "GET" else client.post(path, json=body)
                    self.assertEqual(resp.status_code, 503)
                    txt = resp.get_data(as_text=True)
                    self.assertNotIn("SecretPass", txt)
                    self.assertNotIn("Traceback", txt)
                    self.assertNotIn("lap-air-m3-13", txt)
        finally:
            mgr.dispose()

    def test_session_manager_snapshot_reuse_and_teardown_release(self):
        class _FakeSession:
            def __init__(self, log):
                self.log = log
                self.closed = False

            def connection(self, **kwargs):
                self.log.append(("connection", kwargs))

            def execute(self, *_a, **_kw):
                self.log.append(("execute",))
                return None

            def rollback(self):
                self.log.append(("rollback",))

            def close(self):
                self.closed = True
                self.log.append(("close",))

        events = []
        fake_engine = create_engine("postgresql+psycopg://u:p@127.0.0.1:5432/d")
        try:
            mgr = ReadOnlySessionManager(fake_engine, masked_url="postgresql+psycopg://u:***@127.0.0.1:5432/d")
            mgr._session_factory = lambda: _FakeSession(events)  # type: ignore[method-assign]

            test_app = create_app(
                RepositoryContainer(
                    products=PostgreSQLProductRepository(mgr),
                    offers=PostgreSQLOfferRepository(mgr),
                    price_history=PostgreSQLPriceHistoryRepository(mgr),
                )
            )

            @test_app.route("/_test/multi-read")
            def _multi():
                with mgr.read_session() as s1:
                    s1.execute("SELECT 1")
                with mgr.read_session() as s2:
                    assert s1 is s2  # Single coherent REPEATABLE READ snapshot across HTTP request
                    s2.execute("SELECT 2")
                return "ok"

            @test_app.route("/_test/error-teardown")
            def _err():
                with mgr.read_session() as s1:
                    s1.execute("SELECT 1")
                raise RuntimeError("boom")

            client = test_app.test_client()
            self.assertEqual(client.get("/_test/multi-read").status_code, 200)
            self.assertEqual(client.get("/_test/error-teardown").status_code, 500)

            conn_calls = [e for e in events if e[0] == "connection"]
            self.assertEqual(len(conn_calls), 2)  # Only 1 session opened per request
            for _, kw in conn_calls:
                self.assertEqual(kw["execution_options"]["isolation_level"], "REPEATABLE READ")
                self.assertTrue(kw["execution_options"]["postgresql_readonly"])
            # Unconditional rollback & close ran on both normal and error teardown
            self.assertEqual(len([e for e in events if e[0] == "rollback"]), 2)
            self.assertEqual(len([e for e in events if e[0] == "close"]), 2)
        finally:
            fake_engine.dispose()

    def test_postgres_repo_query_validation_variant_serialization_and_history_quarantine(self):
        fake_engine = create_engine("postgresql+psycopg://u:p@127.0.0.1:5432/d")
        try:
            mgr = ReadOnlySessionManager(fake_engine)
            p_repo = PostgreSQLProductRepository(mgr)
            o_repo = PostgreSQLOfferRepository(mgr)
            h_repo = PostgreSQLPriceHistoryRepository(mgr)

            for bad_id in ("", "   ", None, 123):
                with self.assertRaises(InvalidRepositoryQueryError):
                    p_repo.get_by_id(bad_id)  # type: ignore[arg-type]
                with self.assertRaises(InvalidRepositoryQueryError):
                    o_repo.get_variant_offers(bad_id)  # type: ignore[arg-type]
                with self.assertRaises(InvalidRepositoryQueryError):
                    h_repo.get_history(bad_id)  # type: ignore[arg-type]

            with self.assertRaises(InvalidRepositoryQueryError):
                p_repo.list_by_category("laptops", offset=-1)
            with self.assertRaises(InvalidRepositoryQueryError):
                p_repo.list_by_category("laptops", limit=0)
            with self.assertRaises(InvalidRepositoryQueryError):
                p_repo.list_all(max_price=-1)
            with self.assertRaises(InvalidRepositoryQueryError):
                h_repo.get_history("lap-air-m3-13", start_date="2026-10-01", end_date="2026-05-01")
        finally:
            fake_engine.dispose()

        # Verify canonical variant serialization preserves nulls, genuine zeros, and legacy specs toggle
        pv = ProductVariant(
            id="tv-zero-ports",
            family_id="fam-tv",
            category_id="televisions",
            brand_id=1,
            primary_source_id=1,
            model="ZeroPort 55",
            full_name="Synth ZeroPort 55",
            internal_dedup_key="zeroport-55",
            signature_completeness="complete",
            variant_identity_status="verified_exact_variant",
            description="Test TV",
            image_path="/static/images/cat-televisions.jpg",
            highlights=["Pure display"],
            caveats=[],
            reference_price_amount=Decimal("45990.00"),
            reference_price_currency="INR",
            reference_price_type="official_mrp",
            reference_price_origin="external",
            reference_price_verification="verified",
            rating=None,
            review_count=None,
            rating_origin=None,
            rating_verification="unverified",
            is_demo=False,
            data_origin="external",
            lifecycle_status="active",
            spec_verification="verified",
            schema_version="step2b_v1",
            schema_normalization_level="baseline_schema_mapped",
            capabilities={"supports_hdmi_21": False},
            objective_specs={"size_in": 55, "resolution": "4K UHD", "panel_type": "QLED", "refresh_hz": 60, "hdmi_21_ports": 0},
            spec_field_states={"hdmi_21_ports": "present"},
            migration_meta={},
            last_updated=None,
        )
        without_legacy = _serialize_variant_row(pv, "Synth", "Verified OEM", [], include_legacy_specs=False)
        with_legacy = _serialize_variant_row(pv, "Synth", "Verified OEM", [], include_legacy_specs=True)
        self.assertNotIn("specs", without_legacy)
        self.assertEqual(with_legacy["specs"]["hdmi_21_ports"], 0)
        self.assertIsNone(with_legacy["rating"])
        self.assertIsNone(with_legacy["last_updated"])
        self.assertEqual(with_legacy["price"], 45990)

        # Verify honest NULL retailer and NULL observed_at in serialized observation
        obs = PriceObservation(
            variant_id="lap-air-m3-13",
            retailer_id=None,
            source_id=1,
            item_condition="unknown",
            price_type="demo_reference",
            observed_price_amount=Decimal("129900.00"),
            currency="INR",
            observation_granularity="month",
            observed_date=date(2025, 12, 1),
            observed_at=None,
            ingested_at=datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc),
            is_demo=True,
            data_origin="demo",
            verification_status="unverified",
            is_quarantined=False,
        )
        ser_obs = _serialize_observation_row(obs, None)
        self.assertIsNone(ser_obs["retailer"])
        self.assertIsNone(ser_obs["observed_at"])
        self.assertEqual((ser_obs["year"], ser_obs["month"], ser_obs["price"]), (2025, 12, 129900))

        qh = QuarantineRecord(
            id=5,
            entity_scope="price_history_series",
            variant_id="lap-zenbook-14",
            source_id=1,
            conflict_dedup_key="h1",
            status="quarantined",
            conflict_type="ambiguous_variant_history",
            conflicting_fields=[],
            conflict_reason="Ambiguous 512 GB vs 1024 GB history.",
            original_payload={"history": []},
            data_origin="demo",
            quarantined_at=datetime(2026, 12, 4, 0, 0, tzinfo=timezone.utc),
        )
        agg_h = _aggregate_quarantined_history_records("lap-zenbook-14", [qh], [(obs, None)])
        assert agg_h is not None
        self.assertEqual(agg_h["conflict_count"], 1)
        self.assertEqual(len(agg_h["history"]), 1)

    def test_postgres_repositories_emit_parameterized_ordered_queries(self):
        executed_sql = []

        class _MockResult:
            def all(self):
                return []

            def mappings(self):
                return []

            def scalars(self):
                return self

            def first(self):
                return None

            def scalar_one(self):
                return 0

        class _MockSession:
            def execute(self, stmt):
                compiled = stmt.compile(dialect=postgresql.dialect())
                executed_sql.append((str(compiled), dict(compiled.params)))
                return _MockResult()

        class _MockManager:
            @contextmanager
            def read_session(self):
                yield _MockSession()

        mgr = _MockManager()
        p_repo = PostgreSQLProductRepository(mgr)  # type: ignore[arg-type]
        o_repo = PostgreSQLOfferRepository(mgr)  # type: ignore[arg-type]
        h_repo = PostgreSQLPriceHistoryRepository(mgr)  # type: ignore[arg-type]

        # Batch lookups use parameterized IN clauses cleanly
        self.assertEqual(p_repo.get_by_ids(["lap-air-m3-13", "ph-iphone-16-pro"]), {})
        sql_p, params_p = executed_sql[-1]
        self.assertIn("product_variants.id IN", sql_p)
        self.assertNotIn("lap-air-m3-13", sql_p)
        self.assertIn(["lap-air-m3-13", "ph-iphone-16-pro"], list(params_p.values()))

        # ProductRepository.max_price strictly uses reference_price_amount, never retailer_offers
        executed_sql.clear()
        self.assertEqual(p_repo.list_by_category("laptops", max_price=70000, offset=5, limit=10), [])
        sql_cat, params_cat = executed_sql[-1]
        self.assertIn("reference_price_amount <=", sql_cat)
        self.assertNotIn("retailer_offers", sql_cat)
        self.assertIn("catalog_position ASC NULLS LAST", sql_cat)
        self.assertIn(70000, params_cat.values())

        # Active offers strictly exclude quarantined & unconfirmed real matches
        executed_sql.clear()
        self.assertEqual(o_repo.get_offers_by_product_ids(["lap-air-m3-13"]), {})
        sql_off, _ = executed_sql[-1]
        self.assertIn("is_quarantined IS false", sql_off)
        self.assertIn("is_archived IS false", sql_off)
        self.assertIn("variant_match_confidence IN", sql_off)

        # History query excludes quarantined and sorts chronologically
        executed_sql.clear()
        self.assertEqual(h_repo.get_histories_by_product_ids(["lap-air-m3-13"], start_date="2026-07-01"), {})
        sql_hist, _ = executed_sql[-1]
        self.assertIn("is_quarantined IS false", sql_hist)
        self.assertIn("ORDER BY price_observations.variant_id ASC, price_observations.observed_date ASC", sql_hist)


if __name__ == "__main__":
    unittest.main()
