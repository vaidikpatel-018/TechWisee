"""Focused live PostgreSQL regression tests for the Step 8E 240-product integration catalogue.

Run explicitly against verified disposable `techwisee_test`:
    python -B -X techwisee_postgres_tests=live -m unittest tests/test_postgres_step8e2_integration.py -v

All mutations execute inside savepoints under an outer transaction that is rolled back in
tearDown, leaving `techwisee_test` unchanged after verification.
"""

from contextlib import contextmanager
from hashlib import sha256
import json
from unittest import SkipTest, TestCase
from unittest.mock import patch

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app import create_app
from backend.data.compat import EXTERNAL_CATALOGUE_METADATA
from backend.db import external_ingestion as writer
from backend.db.models import (
    Brand,
    Category,
    FieldProvenance,
    IngestionRun,
    PriceObservation,
    ProductEvaluation,
    ProductFamily,
    ProductVariant,
    QuarantineRecord,
    RetailerOffer,
)
from backend.db.session import ReadOnlySessionManager
from backend.demo_migration.pipeline import _DEMO_SEED_ADVISORY_LOCK_ID
from backend.normalization.public_beta_adapter import run_public_beta_dry_run
from backend.normalization.public_beta_integration import INTEGRATION_PUBLIC_BETA_DIR
from backend.repositories.postgres import (
    PostgreSQLOfferRepository,
    PostgreSQLPriceHistoryRepository,
    PostgreSQLProductRepository,
)
from backend.repositories.provider import RepositoryContainer
from postgres_test_safety import (
    INGEST,
    MIGRATOR,
    READ_ONLY,
    TEST_DATABASE,
    load_verified_test_database,
)
from test_postgres_external_ingestion_step6l import _OTHER_CLIENTS, _SavepointReads, _require, _snapshot


NAMESPACE = "step8e2-live"
BUSINESS_TABLES = (
    "brands",
    "categories",
    "field_provenance",
    "price_observations",
    "product_evaluations",
    "product_families",
    "product_variants",
    "quarantine_records",
    "retailer_offers",
    "retailers",
)


def _business_tables_snapshot(conn):
    tables = {}
    for table in BUSINESS_TABLES:
        rows = conn.exec_driver_sql(f"SELECT id, row_to_json(r)::text FROM public.{table} AS r ORDER BY id").all()
        tables[table] = {str(key): sha256(payload.encode()).hexdigest() for key, payload in rows}
    return tables, sha256(json.dumps(tables, sort_keys=True).encode()).hexdigest()


@contextmanager
def _verified_engines():
    target = load_verified_test_database(verify_roles=True)
    engines = {}
    try:
        for role in (MIGRATOR, READ_ONLY, INGEST):
            engines[role] = target.guard_engine(
                create_engine(
                    target.url_for(role),
                    poolclass=NullPool,
                    hide_parameters=True,
                    connect_args={
                        "connect_timeout": 5,
                        "application_name": NAMESPACE,
                        "options": "-c statement_timeout=30000 -c lock_timeout=5000",
                    },
                )
            )
        yield target, engines
    finally:
        for engine in engines.values():
            engine.dispose()


class PostgresStep8E2IntegrationTests(TestCase):
    """Verify real 240-product staging, idempotency, isolation, quarantine, and rollback on techwisee_test."""

    @classmethod
    def setUpClass(cls):
        managers = _verified_engines()
        cls.target, cls.engines = managers.__enter__()
        cls.addClassCleanup(managers.__exit__, None, None, None)
        cls.before = _snapshot(cls.engines)
        cls.before_business_tables = {t: cls.before["tables"][t] for t in BUSINESS_TABLES}
        cls.before_business_fp = sha256(json.dumps(cls.before_business_tables, sort_keys=True).encode()).hexdigest()
        cls.runtime_repo = PostgreSQLProductRepository(ReadOnlySessionManager(cls.engines[READ_ONLY]))
        _require(cls.runtime_repo.count() == 126, "Runtime role must read the 126-product demo catalogue.")
        cls.addClassCleanup(cls.check_final_snapshot)
        if not INTEGRATION_PUBLIC_BETA_DIR.exists() or not any(INTEGRATION_PUBLIC_BETA_DIR.iterdir()):
            raise SkipTest(f"Optional local private integration dataset absent: {INTEGRATION_PUBLIC_BETA_DIR}")
        cls.dry = run_public_beta_dry_run(INTEGRATION_PUBLIC_BETA_DIR)
        cls.candidates = cls.dry["candidates"]
        cls.raw_by_id = {
            p["id"]: p
            for p in json.loads((INTEGRATION_PUBLIC_BETA_DIR / "techwisee_catalogue.json").read_text("utf-8"))
        }
        print(json.dumps({
            "check": "step8e2_pre_staging_baseline",
            "business_10table_fp": cls.before_business_fp,
            "full_12table_fp": cls.before["fingerprint"],
        }, sort_keys=True), flush=True)

    @classmethod
    def check_final_snapshot(cls):
        after = _snapshot(cls.engines, before_write=False)
        after_business_fp = sha256(
            json.dumps({t: after["tables"][t] for t in BUSINESS_TABLES}, sort_keys=True).encode()
        ).hexdigest()
        differences = {
            table: sorted(
                key
                for key in before_rows.keys() | after["tables"][table].keys()
                if before_rows.get(key) != after["tables"][table].get(key)
            )
            for table, before_rows in cls.before["tables"].items()
        }
        differences = {k: v for k, v in differences.items() if v}
        _require(not differences, f"Unexpected table differences after rollback: {differences}")
        _require(after_business_fp == cls.before_business_fp, "Business-data fingerprint changed after cleanup.")
        _require(after["seed_verified"], "Demo seed verification failed after test cleanup.")
        for key in ("identity", "version", "privileges", "fingerprint", "variant_sha256", "manifest_sha256"):
            _require(cls.before[key] == after[key], f"Post-test verification changed: {key}.")
        print(json.dumps({
            "check": "step8e2_post_test_snapshot",
            "business_10table_fp": after_business_fp,
            "full_12table_fp": after["fingerprint"],
            "matches_pre_staging_business_fp": after_business_fp == cls.before_business_fp,
        }, sort_keys=True), flush=True)

    def _open_write_connection(self, role):
        conn = self.engines[role].connect()
        self.addCleanup(conn.close)
        outer = conn.begin()
        self.addCleanup(outer.rollback)
        _require(conn.execute(_OTHER_CLIENTS).scalar_one() == 0, "Unexpected concurrent client sessions.")
        _require(
            conn.execute(select(func.pg_try_advisory_xact_lock(_DEMO_SEED_ADVISORY_LOCK_ID))).scalar_one(),
            "Advisory lock is held by another session.",
        )
        return conn

    def _stage_via_writer(self, mode="stage"):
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
            return writer.write_catalogue(self.candidates, mode=mode, target_db=TEST_DATABASE)

    def test_real_catalogue_staging_decimals_observations_idempotency_isolation_and_rollback(self):
        self.connection = self._open_write_connection(INGEST)
        self.reads = _SavepointReads(self.connection)
        self.repositories = RepositoryContainer(
            PostgreSQLProductRepository(self.reads),
            PostgreSQLOfferRepository(self.reads),
            PostgreSQLPriceHistoryRepository(self.reads),
        )
        # 1. Initial transactional staging of all 240 external products
        res1 = self._stage_via_writer(mode="stage")
        self.assertEqual(res1, {"mode": "stage", "inserted": 240, "updated": 0, "activated": 0, "unchanged": 0})

        # 2. Idempotent reapply produces zero inserts/updates and 240 unchanged
        res2 = self._stage_via_writer(mode="stage")
        self.assertEqual(res2, {"mode": "stage", "inserted": 0, "updated": 0, "activated": 0, "unchanged": 240})

        # 3. Verify persisted records, decimal precision, market observations, provenance & quarantine
        with self.reads.read_session() as session:
            ext_variants = session.scalars(
                select(ProductVariant).where(ProductVariant.data_origin == "external").order_by(ProductVariant.id)
            ).all()
            self.assertEqual(len(ext_variants), 240)
            self.assertTrue(all(not v.is_active_in_catalog for v in ext_variants))
            self.assertEqual(
                session.scalar(select(func.count(ProductVariant.id)).where(ProductVariant.is_demo.is_(True))),
                126,
            )

            by_orig = {}
            price_types = {}
            for variant in ext_variants:
                obs = (variant.migration_meta or {})[EXTERNAL_CATALOGUE_METADATA]["market_observation"]
                orig_id = obs["original_product_id"]
                by_orig[orig_id] = variant
                raw = self.raw_by_id[orig_id]
                self.assertEqual(obs["price"], raw.get("price_inr"))
                self.assertEqual(obs["mrp_inr"], raw.get("mrp_inr"))
                self.assertEqual(obs["price_retailer"], raw.get("price_retailer"))
                pt = obs.get("price_type") or "missing"
                price_types[pt] = price_types.get(pt, 0) + 1

            self.assertEqual(price_types, {"current_offer": 132, "MRP": 24, "missing": 84})

            # Exact decimal specs: config-verified promoted to ProductVariant; listing-reviewed retained in snapshot
            xb100 = by_orig["TW-IN-SPE-9F7CC6E2"]
            self.assertEqual(xb100.objective_specs["watts_rms"], 2.0)
            r50 = by_orig["TW-IN-CAM-2FE8022E"]
            self.assertEqual(r50.objective_specs["megapixels"], 24.2)

            m171 = by_orig["TW-IN-MIC-136C4761"]
            self.assertEqual(m171.objective_specs, {})
            self.assertEqual(session.get(IngestionRun, m171.created_by_run_id).summary_json["objective_specs"]["weight_g"], 70.5)
            go4 = by_orig["TW-IN-SPE-158B4922"]
            self.assertEqual(session.get(IngestionRun, go4.created_by_run_id).summary_json["objective_specs"]["watts_rms"], 4.2)

            ext_ids = [v.id for v in ext_variants]
            expected_prov = sum(len(c.current_evidence) for c in self.candidates)
            self.assertEqual(expected_prov, 787)
            self.assertEqual(session.scalar(select(func.count(FieldProvenance.id)).where(FieldProvenance.variant_id.in_(ext_ids))), expected_prov)
            self.assertEqual(session.scalar(select(func.count(QuarantineRecord.id)).where(QuarantineRecord.variant_id.in_(ext_ids))), 7)
            self.assertEqual(session.scalar(select(func.count(RetailerOffer.id)).where(RetailerOffer.variant_id.in_(ext_ids))), 0)
            self.assertEqual(session.scalar(select(func.count(PriceObservation.id)).where(PriceObservation.variant_id.in_(ext_ids))), 0)
            self.assertEqual(session.scalar(select(func.count(ProductEvaluation.id)).where(ProductEvaluation.variant_id.in_(ext_ids))), 0)

        # 4. Production repository & Flask API isolation + activation refusal
        self.assertEqual(self.repositories.products.count(), 126)
        self.assertEqual(self.runtime_repo.count(), 126)
        client = create_app(self.repositories).test_client()
        self.assertEqual(client.get("/api/health").get_json()["total_products"], 126)
        self.assertEqual(len(client.get("/api/products").get_json()["products"]), 126)
        self.assertEqual(client.get("/api/search?q=Victus").get_json()["total_matches"], 0)
        probe_id = by_orig["TW-IN-LAP-38699774"].id
        self.assertEqual(client.get(f"/api/products/{probe_id}").status_code, 404)
        self.assertEqual(client.post("/api/compare", json={"product_a_id": probe_id, "product_b_id": "lap-air-m3-13"}).status_code, 400)
        self.assertNotIn("ext6k-", client.get("/api/discoveries").get_data(as_text=True))

        with self.assertRaisesRegex(writer.ExternalIngestionError, "blocked candidates"):
            self._stage_via_writer(mode="activate")

        # 5. Rollback dependency analysis succeeds on staged state; ingest role cannot DELETE
        with Session(self.connection, join_transaction_mode="create_savepoint") as rb_session:
            plan = writer.analyze_external_rollback(rb_session, self.candidates)
            self.assertTrue(plan["can_rollback"])
            self.assertEqual(plan["eligible_deletions"]["product_variants"], 240)
            self.assertEqual(plan["eligible_deletions"]["quarantine_records"], 7)
            self.assertEqual(plan["eligible_deletions"]["field_provenance"], 787)
            self.assertEqual(plan["eligible_deletions"]["product_families"], 240)
            self.assertEqual(plan["eligible_deletions"]["brands"], 19)
            self.assertEqual(plan["eligible_deletions"]["categories"], 0)
            with self.assertRaises(Exception):
                writer.apply_external_rollback(rb_session, self.candidates)

    def test_migrator_dependency_safe_rollback_preserves_demo_rows(self):
        mig_conn = self._open_write_connection(MIGRATOR)
        with Session(mig_conn, join_transaction_mode="create_savepoint") as stage_session, stage_session.begin():
            res = writer.apply_catalogue(stage_session, self.candidates, mode="stage")
            self.assertEqual(res["inserted"], 240)

        with Session(mig_conn, join_transaction_mode="create_savepoint") as rb_session, rb_session.begin():
            plan = writer.analyze_external_rollback(rb_session, self.candidates)
            self.assertTrue(plan["can_rollback"])
            rb = writer.apply_external_rollback(rb_session, self.candidates)
            self.assertEqual(rb["status"], "rolled_back")

        with Session(mig_conn, join_transaction_mode="create_savepoint") as check_session:
            self.assertEqual(check_session.scalar(select(func.count(ProductVariant.id))), 126)
            self.assertEqual(
                check_session.scalar(select(func.count(ProductVariant.id)).where(ProductVariant.data_origin == "external")),
                0,
            )
            self.assertEqual(check_session.scalar(select(func.count(Brand.id))), 53)
            self.assertEqual(check_session.scalar(select(func.count(Category.id))), 12)
            self.assertEqual(check_session.scalar(select(func.count(ProductFamily.id))), 126)
            self.assertEqual(
                check_session.scalar(
                    select(func.count(IngestionRun.id)).where(
                        IngestionRun.id.in_(plan["target_run_ids"]),
                        IngestionRun.status == "rolled_back",
                    )
                ),
                240,
            )
            rb_tables, rb_business_fp = _business_tables_snapshot(mig_conn)
            self.assertEqual(rb_tables, self.before_business_tables)
            self.assertEqual(rb_business_fp, self.before_business_fp)
            print(json.dumps({
                "check": "step8e2_post_rollback_in_tx",
                "pre_staging_business_10table_fp": self.before_business_fp,
                "post_rollback_business_10table_fp": rb_business_fp,
                "business_fp_equal": rb_business_fp == self.before_business_fp,
            }, sort_keys=True), flush=True)
