"""
Step 4C Live PostgreSQL Integration Tests (Disposable `techwisee_test` Only).

Executes real PostgreSQL transactions against `TECHWISEE_TEST_DATABASE_URL`
(never SQLite, never development `techwisee`) covering:
- Dry-run & verify zero-write invariants
- Full deterministic 12-table migration, ordering & checksum preservation
- Repeated idempotent seeding, concurrent advisory-lock protection & changed-checksum refusal
- Injected mid-migration failure & atomic rollback (with isolated failure audit record)
- Existing external-record conflict protection
- Quarantine payload preservation & exclusion across repositories and engines
- Seed-specific rollback safety, external dependency refusal, shared reference preservation
- Database role permission boundaries (`techwisee_app_ro`, `techwisee_ingest`, `techwisee_migrator`)
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import copy
from datetime import date, datetime, timezone
from decimal import Decimal
from functools import partial
from io import StringIO
import json
import os
import threading
import unittest
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from app import create_app
from backend.data.catalog import CANONICAL_PRODUCTS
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
from backend.demo_migration import (
    DEMO_SEED_VERSION,
    EXPECTED_CATALOG_PRODUCT_IDS_SHA256,
    ChecksumMismatchError,
    ConcurrentSeedLockError,
    DemoMigrationError,
    DemoMigrationSafetyError,
    ExternalDataConflictError,
    RollbackRefusedError,
    SeedConflictError,
    apply_demo_migration,
    build_demo_source_manifest,
    dry_run_demo_migration,
    preview_demo_rollback,
    rollback_demo_migration,
    verify_demo_migration,
)
from backend.demo_migration import pipeline as migration_pipeline
from backend.demo_migration.cli import main as cli_main
from backend.demo_migration.mapper import map_and_validate_manifest
from backend.demo_migration.pipeline import _DEMO_SEED_ADVISORY_LOCK_ID
from backend.engine.budget_policy import resolve_effective_price
from backend.engine.price_radar import get_price_radar_for_product, list_price_radar_highlights
from backend.engine.price_timing import predict_best_time_to_buy
from backend.engine.recommender import recommend_products
from backend.repositories import (
    DataSourceUnavailableError,
    PostgreSQLOfferRepository,
    PostgreSQLPriceHistoryRepository,
    PostgreSQLProductRepository,
    RepositoryContainer,
    create_default_repositories,
)
from postgres_test_safety import (
    INGEST,
    MIGRATOR,
    READ_ONLY,
    TEST_DATABASE,
    alembic_test_connection,
    load_verified_test_database,
    restore_test_role_grants,
)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class PostgresDemoFixture:
    @classmethod
    def setUpClass(cls) -> None:
        cls.target = load_verified_test_database(verify_roles=True)
        cls.admin_url = cls.target.url_for(MIGRATOR)
        cls.test_db_name = TEST_DATABASE
        guard_pipeline_engines = patch.object(
            migration_pipeline,
            "_managed_engine",
            new=partial(cls.target.migration_engine, migration_pipeline._managed_engine),
        )
        guard_pipeline_engines.start()
        cls.addClassCleanup(guard_pipeline_engines.stop)

        cls.alembic_cfg = Config(os.path.join(REPO_ROOT, "alembic.ini"))
        cls.alembic_cfg.set_main_option("script_location", os.path.join(REPO_ROOT, "alembic"))
        cls.admin_engine = cls.target.guard_engine(
            create_engine(cls.admin_url, isolation_level="READ COMMITTED", future=True)
        )
        cls.addClassCleanup(cls.admin_engine.dispose)
        with alembic_test_connection(cls.alembic_cfg, cls.admin_engine) as conn:
            command.upgrade(cls.alembic_cfg, "head")
            restore_test_role_grants(conn)

    @classmethod
    def reset_test_catalogue(cls) -> None:
        with cls.admin_engine.begin() as conn:
            conn.execute(
                text(
                    "TRUNCATE TABLE field_provenance, price_observations, retailer_offers, "
                    "product_evaluations, quarantine_records, product_variants, "
                    "product_families, ingestion_runs, retailers, data_sources, brands, categories "
                    "RESTART IDENTITY CASCADE"
                )
            )
    def setUp(self) -> None:
        self.reset_test_catalogue()
        self.open_read_repositories()

    def open_read_repositories(self) -> None:
        self.ro_manager = ReadOnlySessionManager(
            self.target.guard_engine(create_readonly_engine(DatabaseConfig(url=self.target.url_for(READ_ONLY))))
        )
        self.repos = RepositoryContainer(
            products=PostgreSQLProductRepository(self.ro_manager),
            offers=PostgreSQLOfferRepository(self.ro_manager),
            price_history=PostgreSQLPriceHistoryRepository(self.ro_manager),
        )

    def tearDown(self) -> None:
        if hasattr(self, "ro_manager"):
            self.ro_manager.dispose()


class Step4CDemoMigrationIntegrationTests(PostgresDemoFixture, unittest.TestCase):
    _models = (
        Category, Brand, ProductFamily, ProductVariant, ProductEvaluation, Retailer,
        RetailerOffer, PriceObservation, QuarantineRecord, DataSource, IngestionRun, FieldProvenance,
    )

    def _table_counts(self) -> dict[str, int]:
        with Session(self.admin_engine) as s:
            return {
                model.__tablename__: int(s.execute(select(func.count()).select_from(model)).scalar_one())
                for model in self._models
            }

    def _table_snapshot(self):
        with self.admin_engine.connect() as conn:
            return {
                model.__tablename__: conn.execute(text(
                    f"SELECT to_jsonb(r)::text FROM public.{model.__tablename__} AS r ORDER BY 1"
                )).scalars().all()
                for model in self._models
            }

    def test_live_cli_operations_use_only_verified_test_roles(self):
        passwords = [self.target.url_for(role).password for role in (MIGRATOR, READ_ONLY, INGEST)]

        def run(command, *flags, target=TEST_DATABASE, expected_code=0):
            stdout, stderr = StringIO(), StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = cli_main([command, "--target-db", target, *flags])
            self.assertFalse(any(
                secret and secret in stdout.getvalue() + stderr.getvalue() for secret in passwords
            ), "CLI exposed a database password")
            self.assertEqual(code, expected_code, stderr.getvalue())
            if code == 1:
                self.assertEqual(stdout.getvalue(), "")
                return json.loads(stderr.getvalue())
            self.assertEqual(stderr.getvalue(), "")
            result = json.loads(stdout.getvalue())
            self.assertEqual(result["target"]["database"], TEST_DATABASE)
            return result

        env = {
            name: self.target.url_for(role).render_as_string(hide_password=False)
            for name, role in (
                ("TECHWISEE_DATABASE_URL", READ_ONLY),
                ("TECHWISEE_INGESTION_DATABASE_URL", INGEST),
                ("TECHWISEE_TEST_DATABASE_URL", MIGRATOR),
            )
        }
        with patch.dict(os.environ, env):
            empty = self._table_snapshot()
            self.assertEqual(run("apply", expected_code=1)["error"], "DemoMigrationSafetyError")
            self.assertEqual(
                run("rollback", "--seed-version", DEMO_SEED_VERSION, expected_code=1)["error"],
                "DemoMigrationSafetyError",
            )
            dry = run("dry-run")
            self.assertEqual(dry["target"]["role"], READ_ONLY)
            self.assertEqual(dry["status"], "ready_to_apply")
            self.assertFalse(run("verify", expected_code=2)["ok"])
            self.assertEqual(self._table_snapshot(), empty)
            invalid = run("apply", "--confirm-apply", target="techwisee", expected_code=1)
            self.assertEqual(invalid["error"], "DemoMigrationSafetyError")
            self.assertEqual(self._table_snapshot(), empty)

            applied = run("apply", "--confirm-apply")
            self.assertEqual(applied["target"]["role"], INGEST)
            self.assertEqual(applied["status"], "seeded")
            seeded = self._table_snapshot()
            verified = run("verify")
            self.assertEqual(verified["target"]["role"], READ_ONLY)
            self.assertTrue(verified["ok"])
            self.assertEqual(self._table_snapshot(), seeded)
            preview = run("rollback-preview", "--run-key", applied["run_key"])
            self.assertEqual(preview["target"]["role"], READ_ONLY)
            self.assertTrue(preview["can_rollback"])
            self.assertEqual(self._table_snapshot(), seeded)

            guarded_factory = migration_pipeline._managed_engine

            @contextmanager
            def disconnect_verified_connection(url, **kwargs):
                with guarded_factory(url, **kwargs) as engine:
                    def close_driver(conn, *_):
                        conn.connection.driver_connection.close()
                    event.listen(engine, "before_cursor_execute", close_driver, once=True)
                    yield engine

            with patch.object(migration_pipeline, "_managed_engine", new=disconnect_verified_connection):
                unavailable = run("verify", expected_code=1)
            self.assertEqual(unavailable["error"], "DatabaseConnectionError")
            self.assertEqual(self._table_snapshot(), seeded)

            rollback_args = ("--database-url-env", "TECHWISEE_TEST_DATABASE_URL",
                             "--run-key", applied["run_key"], "--confirm-rollback")
            invalid = run("rollback", *rollback_args, target="techwisee", expected_code=1)
            self.assertEqual(invalid["error"], "DemoMigrationSafetyError")
            self.assertEqual(self._table_snapshot(), seeded)
            rolled_back = run("rollback", *rollback_args)
            self.assertEqual(rolled_back["target"]["role"], MIGRATOR)
            self.assertEqual(rolled_back["status"], "rolled_back")
            after = self._table_snapshot()
            self.assertEqual(len(after["ingestion_runs"]), 1)
            self.assertEqual(json.loads(after["ingestion_runs"][0])["status"], "rolled_back")
            self.assertEqual(
                run("rollback", *rollback_args, expected_code=1)["error"], "RollbackRefusedError"
            )
            self.assertEqual(self._table_snapshot(), after)

    def test_live_integrity_rejects_drift_and_allows_shared_retailer_enrichment(self):
        args = {"target_db": self.test_db_name, "database_url": self.admin_url}
        seeded = apply_demo_migration(**args, confirm_apply=True)
        with Session(self.admin_engine) as session, session.begin():
            retailer = session.scalars(select(Retailer).order_by(Retailer.id).limit(1)).one()
            retailer.domain = "enriched-retailer.example"
            retailer.integration_mode = "authorized_api"
        self.assertTrue(verify_demo_migration(**args)["ok"])
        self.assertEqual(apply_demo_migration(**args, confirm_apply=True)["status"], "already_seeded")
        with Session(self.admin_engine) as session, session.begin():
            changed_evaluation = session.scalars(select(ProductEvaluation).order_by(ProductEvaluation.id).limit(1)).one()
            changed_evaluation.is_active = False
        drifted = self._table_snapshot()
        with self.assertRaisesRegex(SeedConflictError, "is_active"):
            apply_demo_migration(**args, confirm_apply=True)
        self.assertEqual(self._table_snapshot(), drifted)

        with Session(self.admin_engine) as session, session.begin():
            seed_run = session.get(IngestionRun, seeded["run_id"])
            patch_run = IngestionRun(source_id=seed_run.source_id, run_key="test-lineage-patch",
                                     run_type="manual_patch", status="completed", schema_version="step2b_v1")
            session.add(patch_run)
            session.flush()
            variant = session.scalars(select(ProductVariant).order_by(ProductVariant.catalog_position).limit(1)).one()
            variant.last_ingestion_run_id = patch_run.id
            for model in (ProductEvaluation, RetailerOffer, PriceObservation, QuarantineRecord, FieldProvenance):
                child = session.scalars(select(model).order_by(model.id).limit(1)).one()
                child.ingestion_run_id = patch_run.id
        verification = verify_demo_migration(**args)
        self.assertFalse(verification["ok"])
        changes = {(issue["table"], field) for issue in verification["changed"] for field in issue.get("fields", [])}
        self.assertIn(("product_variants", "last_ingestion_run_id"), changes)
        for table in ("product_evaluations", "retailer_offers", "price_observations", "quarantine_records", "field_provenance"):
            self.assertIn((table, "ingestion_run_id"), changes)
        self.assertEqual(dry_run_demo_migration(**args)["status"], "blocked_by_conflicts")

    def test_provenance_supersession_blocks_rollback_without_changing_records(self):
        seeded = apply_demo_migration(target_db=self.test_db_name, confirm_apply=True, database_url=self.admin_url)
        for owned_points_outward in (False, True):
            with self.subTest(owned_points_outward=owned_points_outward):
                with Session(self.admin_engine) as s, s.begin():
                    owned = s.scalars(select(FieldProvenance).where(
                        FieldProvenance.created_by_run_id == seeded["run_id"]
                    ).order_by(FieldProvenance.id).limit(1)).one()
                    external_source = DataSource(
                        source_key="external_provenance", display_name="External provenance",
                        source_kind="manufacturer_feed", default_data_origin="external", trust_tier="official_oem",
                    )
                    s.add(external_source)
                    s.flush()
                    external_run = IngestionRun(
                        source_id=external_source.id, run_key="external-provenance",
                        run_type="catalog_sync", status="completed", schema_version="step2b_v1",
                    )
                    s.add(external_run)
                    s.flush()
                    now = datetime.now(timezone.utc)
                    if owned_points_outward:
                        owned.is_current = False
                        owned.superseded_at = now
                        s.flush()
                    external = FieldProvenance(
                        variant_id=owned.variant_id, field_group=owned.field_group, field_key=owned.field_key,
                        source_id=external_source.id, created_by_run_id=external_run.id, ingestion_run_id=external_run.id,
                        field_state="present", data_origin="external", verification_status="unverified",
                        is_current=owned_points_outward, evidence_hash="e" * 64,
                        superseded_at=None if owned_points_outward else now,
                        superseded_by_id=None if owned_points_outward else owned.id,
                    )
                    s.add(external)
                    s.flush()
                    if owned_points_outward:
                        owned.superseded_by_id = external.id
                    owned_id, external_id, run_id, source_id = owned.id, external.id, external_run.id, external_source.id

                before = self._table_snapshot()
                preview = preview_demo_rollback(
                    run_key=seeded["run_key"], target_db=self.test_db_name, database_url=self.admin_url
                )
                self.assertFalse(preview["can_rollback"])
                reason = "supersession dependency" if owned_points_outward else "external provenance"
                self.assertTrue(any(reason in blocker["reason"] for blocker in preview["blockers"]))
                with self.assertRaises(RollbackRefusedError):
                    rollback_demo_migration(
                        run_key=seeded["run_key"], target_db=self.test_db_name,
                        database_url=self.admin_url, confirm_rollback=True,
                    )
                self.assertEqual(self._table_snapshot(), before)

                # Remove only the synthetic test dependency before constructing the next one.
                with Session(self.admin_engine) as s, s.begin():
                    owned = s.get(FieldProvenance, owned_id)
                    owned.superseded_by_id = None
                    s.flush()
                    s.delete(s.get(FieldProvenance, external_id))
                    s.flush()
                    owned.is_current = True
                    owned.superseded_at = None
                    s.delete(s.get(IngestionRun, run_id))
                    s.flush()
                    s.delete(s.get(DataSource, source_id))

    def test_rollback_plan_locks_variant_and_provenance_fk_targets(self):
        seeded = apply_demo_migration(target_db=self.test_db_name, confirm_apply=True, database_url=self.admin_url)
        with Session(self.admin_engine) as holder, holder.begin():
            run = holder.get(IngestionRun, seeded["run_id"])
            plan = migration_pipeline._analyze_rollback_plan(holder, run, lock_rows=True)
            self.assertTrue(plan["can_rollback"])
            for model, key in (
                (ProductVariant, plan["_locked_variant_ids"][0]),
                (FieldProvenance, plan["_locked_provenance_ids"][0]),
            ):
                # Key-share is the lock PostgreSQL uses to check an incoming FK.
                with self.subTest(table=model.__tablename__):
                    with self.assertRaises(OperationalError) as blocked, self.admin_engine.begin() as contender:
                        contender.execute(text("SET LOCAL lock_timeout = '250ms'"))
                        contender.execute(select(model.id).where(model.id == key).with_for_update(read=True, key_share=True))
                    self.assertEqual(blocked.exception.orig.sqlstate, "55P03")

    def test_seeded_backend_parity_smoke(self):
        apply_demo_migration(target_db=self.test_db_name, confirm_apply=True, database_url=self.admin_url)
        memory = create_default_repositories()
        memory_client, postgres_client = create_app(memory).test_client(), create_app(self.repos).test_client()
        mapped = map_and_validate_manifest(build_demo_source_manifest())
        by_id = {spec["id"]: spec for spec in mapped.product_variants}

        def canonicalize(value, *, postgres):
            if isinstance(value, list):
                return [canonicalize(item, postgres=postgres) for item in value]
            if not isinstance(value, dict):
                return value
            result = dict(value)
            if postgres and "objective_specs" in result and result.get("id") in by_id:
                spec = by_id[result["id"]]
                for key in (
                    "family_id", "manufacturer_model_number", "mpn", "gtin_14", "region_code", "variant_label",
                    "variant_identity_status", "signature_completeness", "reference_price_currency",
                ):
                    self.assertEqual(result.pop(key), spec[key], (spec["id"], key))
                trust = dict(result["trust"])
                self.assertEqual(trust.pop("variant_identity_status"), spec["variant_identity_status"])
                result["trust"] = trust
            if {"retailer", "listing_url", "last_verified"} <= result.keys() and result["last_verified"]:
                # PostgreSQL returns timestamptz in the connection timezone.
                stamp = datetime.fromisoformat(result["last_verified"].replace("Z", "+00:00"))
                self.assertIsNotNone(stamp.utcoffset())
                result["last_verified"] = stamp.astimezone(timezone.utc).isoformat()
            return {key: canonicalize(item, postgres=postgres) for key, item in result.items()}

        def get_pair(path, payload=None):
            with patch("app.predict_best_time_to_buy", side_effect=partial(
                predict_best_time_to_buy, current_date=date(2026, 12, 4)
            )):
                pair = [
                    client.get(path) if payload is None else client.post(path, json=payload)
                    for client in (memory_client, postgres_client)
                ]
            for response in pair:
                self.assertEqual(response.status_code, 200, (path, response.get_json()))
            return [canonicalize(response.get_json(), postgres=bool(index)) for index, response in enumerate(pair)]

        self.assertEqual(memory.products.get_category_counts(), self.repos.products.get_category_counts())
        self.assertEqual(len(self.repos.products.get_category_counts()), 12)
        expected_ids = {row["id"] for row in CANONICAL_PRODUCTS}
        catalogues = get_pair("/api/products")
        for catalogue in catalogues:
            self.assertEqual(catalogue["total"], 126)
            self.assertEqual({row["id"] for row in catalogue["products"]}, expected_ids)
            catalogue["products"].sort(key=lambda row: row["id"])
        self.assertEqual(*catalogues)

        for path, payload in (
            ("/api/recommend", {"category_id": "smartphones", "answers": {"usage": "photography", "budget": "70k_115k"},
                                "mandatory_flags": {"budget": True}}),
            ("/api/search?q=macbok", None),
            ("/api/compare", {"product_a_id": "lap-air-m3-13", "product_b_id": "lap-nitro-v15"}),
            ("/api/products/ph-iphone-16-pro/price-radar", None),
            ("/api/products/lap-air-m3-13/best-time-to-buy", None),
        ):
            with self.subTest(path=path):
                memory_result, postgres_result = get_pair(path, payload)
                self.assertEqual(memory_result, postgres_result)
                if path == "/api/recommend":
                    self.assertTrue(postgres_result["recommendations"])

        for pid in ("lap-zenbook-14", "lap-pavilion-aero"):
            with self.subTest(quarantined_product=pid):
                in_memory, in_postgres = get_pair(f"/api/products/{pid}/price-radar")
                self.assertEqual(in_memory, in_postgres)
                self.assertTrue(in_postgres["price_radar"]["is_quarantined"])
                self.assertEqual(in_postgres["price_radar"]["offers"], [])
                self.assertIsNone(self.repos.offers.get_variant_offers(pid))
        in_memory, in_postgres = get_pair("/api/products/lap-zenbook-14/best-time-to-buy")
        self.assertEqual(in_memory, in_postgres)
        self.assertTrue(in_postgres["best_time_to_buy"]["is_history_quarantined"])
        self.assertEqual(self.repos.price_history.get_history("lap-zenbook-14"), [])

    def test_dry_run_apply_verify_idempotency_and_quarantine_exclusion(self):
        # 1. Dry-run performs zero writes
        dry = dry_run_demo_migration(target_db=self.test_db_name, database_url=self.admin_url)
        self.assertTrue(dry["readonly"])
        self.assertEqual(dry["status"], "ready_to_apply")
        self.assertEqual(dry["expected_inserts"]["product_variants"], 126)
        self.assertEqual(dry["expected_inserts"]["product_evaluations"], 444)
        self.assertEqual(dry["expected_inserts"]["retailer_offers"], 82)
        self.assertEqual(dry["expected_inserts"]["price_observations"], 144)
        self.assertEqual(dry["expected_inserts"]["quarantine_records"], 3)
        self.assertEqual(sum(self._table_counts().values()), 0)

        # Target mismatch refuses safely
        with self.assertRaises(DemoMigrationSafetyError):
            apply_demo_migration(
                target_db="techwisee",
                confirm_apply=True,
                database_url=self.admin_url,
            )
        self.assertEqual(sum(self._table_counts().values()), 0)

        # 2. Apply full deterministic demo migration
        applied = apply_demo_migration(
            target_db=self.test_db_name,
            confirm_apply=True,
            database_url=self.admin_url,
        )
        self.assertEqual(applied["status"], "seeded")
        self.assertTrue(applied["verification"]["ok"])

        counts = self._table_counts()
        self.assertEqual(counts["categories"], 12)
        self.assertEqual(counts["brands"], 53)
        self.assertEqual(counts["product_families"], 126)
        self.assertEqual(counts["product_variants"], 126)
        self.assertEqual(counts["product_evaluations"], 444)
        self.assertEqual(counts["retailers"], 4)
        self.assertEqual(counts["retailer_offers"], 82)
        self.assertEqual(counts["price_observations"], 144)
        self.assertEqual(counts["quarantine_records"], 3)
        self.assertEqual(counts["data_sources"], 1)
        self.assertEqual(counts["ingestion_runs"], 1)
        self.assertEqual(counts["field_provenance"], 165)

        # 3. Verify read-only command passes with zero writes
        ver = verify_demo_migration(target_db=self.test_db_name, database_url=self.admin_url)
        self.assertTrue(ver["ok"])
        self.assertTrue(ver["readonly"])
        self.assertEqual(ver["product_ids_sha256"], EXPECTED_CATALOG_PRODUCT_IDS_SHA256)
        self.assertEqual(ver["counts"]["retailer_offers_active"], 75)
        self.assertEqual(ver["counts"]["retailer_offers_quarantined"], 7)
        self.assertEqual(ver["counts"]["price_observations_active"], 132)
        self.assertEqual(ver["counts"]["price_observations_quarantined"], 12)
        self.assertEqual(self._table_counts(), counts)

        # 4. Repeated identical seed execution creates zero duplicates
        again = apply_demo_migration(
            target_db=self.test_db_name,
            confirm_apply=True,
            database_url=self.admin_url,
        )
        self.assertEqual(again["status"], "already_seeded")
        self.assertEqual(again["records_inserted"], 0)
        self.assertEqual(self._table_counts(), counts)

        # 5. Quarantine exclusion & demo pricing honesty across live repositories & engines
        for q_pid in ("lap-zenbook-14", "lap-pavilion-aero"):
            self.assertIsNone(self.repos.offers.get_variant_offers(q_pid, include_quarantined=False))
            q_entry = self.repos.offers.get_variant_offers(q_pid, include_quarantined=True)
            assert q_entry is not None
            self.assertTrue(q_entry["is_quarantined"])
            prod = self.repos.products.get_by_id(q_pid)
            assert prod is not None
            radar = get_price_radar_for_product(prod, repositories=self.repos)
            self.assertFalse(radar["has_radar_data"])
            self.assertTrue(radar["is_quarantined"])
            eff = resolve_effective_price(prod, repositories=self.repos)
            self.assertEqual(eff["price_source"], "reference_price")
            self.assertFalse(eff["is_verified_offer"])

        self.assertEqual(self.repos.price_history.get_history("lap-zenbook-14", include_quarantined=False), [])
        q_hist = self.repos.price_history.get_history("lap-zenbook-14", include_quarantined=True)
        self.assertEqual(len(q_hist), 12)
        zen = self.repos.products.get_by_id("lap-zenbook-14")
        assert zen is not None
        timing_zen = predict_best_time_to_buy(zen, current_date=date(2026, 12, 4), repositories=self.repos)
        self.assertTrue(timing_zen["is_history_quarantined"])
        self.assertEqual(timing_zen["prediction_scope"], "seasonal_only")

        highlights = list_price_radar_highlights(repositories=self.repos)
        self.assertEqual(highlights["total"], 22)
        self.assertEqual(highlights["quarantined_count"], 2)
        rec = recommend_products("laptops", {"usage": "programming", "budget": 135000}, {"budget": True}, repositories=self.repos)
        for item in rec["recommendations"]:
            self.assertFalse(item["price_resolution"]["is_verified_offer"])
            self.assertEqual(item["price_resolution"]["price_source"], "reference_price")

    def test_concurrent_seed_protection_and_changed_checksum_refusal(self):
        # Concurrent threads running apply simultaneously serialize cleanly via pg_advisory_xact_lock
        barrier = threading.Barrier(2)

        def _worker():
            barrier.wait(timeout=10)
            return apply_demo_migration(
                target_db=self.test_db_name,
                confirm_apply=True,
                database_url=self.admin_url,
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_worker)
            f2 = pool.submit(_worker)
            r1, r2 = f1.result(timeout=30), f2.result(timeout=30)

        statuses = sorted([r1["status"], r2["status"]])
        self.assertEqual(statuses, ["already_seeded", "seeded"])
        counts = self._table_counts()
        self.assertEqual(counts["product_variants"], 126)
        self.assertEqual(counts["ingestion_runs"], 1)

        # Non-blocking advisory lock check while another non-autocommit connection holds the lock
        lock_eng = self.target.guard_engine(create_engine(self.admin_url, future=True))
        try:
            with lock_eng.connect() as lock_conn:
                with lock_conn.begin():
                    lock_conn.execute(
                        text("SELECT pg_advisory_xact_lock(:k)"),
                        {"k": _DEMO_SEED_ADVISORY_LOCK_ID},
                    )
                    with self.assertRaises(ConcurrentSeedLockError):
                        apply_demo_migration(
                            target_db=self.test_db_name,
                            confirm_apply=True,
                            database_url=self.admin_url,
                            wait_for_lock=False,
                        )
        finally:
            lock_eng.dispose()

        # Changed source checksum refuses silent overwrite
        mutated_products = copy.deepcopy(CANONICAL_PRODUCTS)
        mutated_products[0]["price"] = mutated_products[0]["price"] + 500
        mutated_manifest = build_demo_source_manifest(products=mutated_products)

        dry_chg = dry_run_demo_migration(
            target_db=self.test_db_name,
            database_url=self.admin_url,
            manifest=mutated_manifest,
        )
        self.assertEqual(dry_chg["status"], "blocked_by_conflicts")
        self.assertEqual(dry_chg["conflicts"][0]["kind"], "checksum_mismatch")

        with self.assertRaises(ChecksumMismatchError):
            apply_demo_migration(
                target_db=self.test_db_name,
                confirm_apply=True,
                database_url=self.admin_url,
                manifest=mutated_manifest,
            )

        # Different seed_version refuses silent overwrite while existing active seed exists
        v2_manifest = build_demo_source_manifest(seed_version="step4c_demo_seed_v2")
        with self.assertRaises(DemoMigrationError):
            apply_demo_migration(
                target_db=self.test_db_name,
                confirm_apply=True,
                database_url=self.admin_url,
                manifest=v2_manifest,
            )

    def test_injected_mid_migration_failure_rolls_back_atomically_and_allows_retry(self):
        def _boom(stage: str, _session: Session) -> None:
            if stage == "after_evaluations":
                raise RuntimeError("Injected failure after evaluations flush")

        with self.assertRaises(DemoMigrationError) as failure:
            apply_demo_migration(
                target_db=self.test_db_name,
                confirm_apply=True,
                database_url=self.admin_url,
                _on_stage=_boom,
            )
        self.assertIsInstance(failure.exception.__cause__, RuntimeError)
        self.assertEqual(str(failure.exception.__cause__), "Injected failure after evaluations flush")

        counts = self._table_counts()
        # Zero partial domain rows committed
        for tbl in (
            "categories",
            "brands",
            "product_families",
            "product_variants",
            "product_evaluations",
            "retailers",
            "retailer_offers",
            "price_observations",
            "quarantine_records",
            "field_provenance",
        ):
            self.assertEqual(counts[tbl], 0, f"Partial rows leaked into {tbl}!")

        # Isolated secondary failure audit record captured honestly
        with Session(self.admin_engine) as s:
            failed_runs = s.execute(select(IngestionRun)).scalars().all()
            self.assertEqual(len(failed_runs), 1)
            self.assertEqual(failed_runs[0].status, "failed")
            self.assertEqual(failed_runs[0].error_message, "Demo migration failed (RuntimeError).")
            self.assertEqual(failed_runs[0].summary_json["transaction_boundary"], "isolated_failure_audit")

        # Retry succeeds cleanly afterward
        retry = apply_demo_migration(
            target_db=self.test_db_name,
            confirm_apply=True,
            database_url=self.admin_url,
        )
        self.assertEqual(retry["status"], "seeded")
        self.assertEqual(self._table_counts()["product_variants"], 126)

    def test_external_record_protection_and_safe_rollback_with_shared_references(self):
        # 1. Pre-existing external variant with colliding ID blocks demo seeding cleanly
        with Session(self.admin_engine) as s:
            cat = Category(id="laptops", name="Laptops", slug="laptops", display_order=1, active_schema_version="step2b_v1", detailed_normalization=True)
            brand = Brand(slug="apple", canonical_name="Apple", aliases=[])
            src = DataSource(source_key="ext_oem", display_name="OEM Official", source_kind="manufacturer_feed", default_data_origin="external", trust_tier="official_oem")
            s.add_all([cat, brand, src])
            s.flush()
            fam = ProductFamily(id="ext-fam-mac", category_id="laptops", brand_id=brand.id, family_name="MacBook Air", normalized_name="macbook air")
            s.add(fam)
            s.flush()
            s.add(
                ProductVariant(
                    id="lap-air-m3-13",
                    family_id="ext-fam-mac",
                    category_id="laptops",
                    brand_id=brand.id,
                    primary_source_id=src.id,
                    model="MacBook Air 13 Verified External",
                    full_name="Apple MacBook Air 13 Verified External",
                    internal_dedup_key="ext-m3-13",
                    signature_completeness="complete",
                    variant_identity_status="verified_exact_variant",
                    image_path="/static/images/cat-laptops.jpg",
                    reference_price_amount=Decimal("129900.00"),
                    reference_price_currency="INR",
                    reference_price_type="official_mrp",
                    reference_price_origin="external",
                    reference_price_verification="verified",
                    is_demo=False,
                    data_origin="external",
                    spec_verification="verified",
                    schema_version="step2b_v1",
                    schema_normalization_level="detailed_schema_mapped",
                )
            )
            s.commit()

        with self.assertRaises(ExternalDataConflictError):
            apply_demo_migration(
                target_db=self.test_db_name,
                confirm_apply=True,
                database_url=self.admin_url,
            )
        with Session(self.admin_engine) as s:
            ext_v = s.execute(select(ProductVariant).where(ProductVariant.id == "lap-air-m3-13")).scalar_one()
            self.assertFalse(ext_v.is_demo)
            self.assertEqual(ext_v.data_origin, "external")

        # 2. Clean database -> apply demo seed -> add separate external variant sharing laptops/Apple/Amazon India
        self.setUp()
        seeded = apply_demo_migration(
            target_db=self.test_db_name,
            confirm_apply=True,
            database_url=self.admin_url,
        )
        run_id = seeded["run_id"]

        with Session(self.admin_engine) as s:
            apple_id = s.execute(select(Brand.id).where(Brand.canonical_name == "Apple")).scalar_one()
            amazon_id = s.execute(select(Retailer.id).where(Retailer.display_name == "Amazon India")).scalar_one()
            ext_src = DataSource(source_key="ext_feed", display_name="Ext Feed", source_kind="retailer_api", default_data_origin="external", trust_tier="verified_feed")
            s.add(ext_src)
            s.flush()
            ext_fam = ProductFamily(id="ext-fam-custom", category_id="laptops", brand_id=apple_id, family_name="External Custom Pro", normalized_name="external custom pro")
            s.add(ext_fam)
            s.flush()
            ext_var = ProductVariant(
                id="ext-apple-custom-1",
                family_id="ext-fam-custom",
                category_id="laptops",
                brand_id=apple_id,
                primary_source_id=ext_src.id,
                model="External Custom Pro",
                full_name="Apple External Custom Pro",
                internal_dedup_key="ext-apple-custom-1",
                signature_completeness="complete",
                variant_identity_status="verified_exact_variant",
                image_path="/static/images/cat-laptops.jpg",
                is_demo=False,
                data_origin="external",
                spec_verification="verified",
                schema_version="step2b_v1",
                schema_normalization_level="detailed_schema_mapped",
                catalog_position=500,
            )
            s.add(ext_var)
            s.flush()
            s.add(
                RetailerOffer(
                    variant_id="ext-apple-custom-1",
                    retailer_id=amazon_id,
                    source_id=ext_src.id,
                    retailer_listing_id="EXT-ASIN-999",
                    listing_url="https://retailer.example/ext-999",
                    offer_scope="platform_selected",
                    item_condition="new",
                    variant_config_fingerprint="ext-cfg",
                    price_amount=Decimal("99000.00"),
                    currency="INR",
                    is_demo=False,
                    data_origin="external",
                    offer_verification="unverified",
                    variant_match_confidence="unconfirmed",
                )
            )
            s.commit()

        # Rollback succeeds cleanly on demo-owned rows while preserving shared Apple, laptops, Amazon India, and ext-apple-custom-1
        prev_ok = preview_demo_rollback(
            seed_version=DEMO_SEED_VERSION,
            target_db=self.test_db_name,
            database_url=self.admin_url,
        )
        self.assertTrue(prev_ok["can_rollback"])
        self.assertEqual(prev_ok["eligible_deletions"]["product_variants"], 126)
        self.assertIn("laptops", prev_ok["preserved_shared_reference_ids"]["categories"])
        self.assertIn(apple_id, prev_ok["preserved_shared_reference_ids"]["brands"])
        self.assertIn(amazon_id, prev_ok["preserved_shared_reference_ids"]["retailers"])

        rb = rollback_demo_migration(
            target_db=self.test_db_name,
            seed_version=DEMO_SEED_VERSION,
            confirm_rollback=True,
            database_url=self.admin_url,
        )
        self.assertEqual(rb["status"], "rolled_back")
        after_counts = self._table_counts()
        self.assertEqual(after_counts["product_variants"], 1)  # ext-apple-custom-1 intact
        self.assertEqual(after_counts["retailer_offers"], 1)   # EXT-ASIN-999 intact
        self.assertEqual(after_counts["categories"], 1)        # laptops preserved
        self.assertEqual(after_counts["brands"], 1)            # Apple preserved
        self.assertEqual(after_counts["retailers"], 1)         # Amazon India preserved
        self.assertEqual(after_counts["product_evaluations"], 0)
        self.assertEqual(after_counts["price_observations"], 0)
        self.assertEqual(after_counts["quarantine_records"], 0)
        self.assertEqual(after_counts["field_provenance"], 0)
        with Session(self.admin_engine) as s:
            run_row = s.execute(select(IngestionRun).where(IngestionRun.id == run_id)).scalar_one()
            self.assertEqual(run_row.status, "rolled_back")

        # 3. External dependency directly referencing a demo variant blocks rollback completely
        self.setUp()
        seeded2 = apply_demo_migration(
            target_db=self.test_db_name,
            confirm_apply=True,
            database_url=self.admin_url,
        )
        with Session(self.admin_engine) as s:
            amazon_id = s.execute(select(Retailer.id).where(Retailer.display_name == "Amazon India")).scalar_one()
            ext_src = DataSource(source_key="ext_offer_src", display_name="Partner Offer", source_kind="retailer_api", default_data_origin="external", trust_tier="verified_feed")
            s.add(ext_src)
            s.flush()
            s.add(
                RetailerOffer(
                    variant_id="lap-air-m3-13",
                    retailer_id=amazon_id,
                    source_id=ext_src.id,
                    retailer_listing_id="EXT-DEP-ON-DEMO-1",
                    listing_url="https://partner.example/lap-air",
                    offer_scope="platform_selected",
                    item_condition="new",
                    price_amount=Decimal("119900.00"),
                    currency="INR",
                    is_demo=False,
                    data_origin="external",
                    offer_verification="unverified",
                    variant_match_confidence="unconfirmed",
                )
            )
            s.commit()

        prev_blocked = preview_demo_rollback(
            seed_version=DEMO_SEED_VERSION,
            target_db=self.test_db_name,
            database_url=self.admin_url,
        )
        self.assertFalse(prev_blocked["can_rollback"])
        self.assertTrue(len(prev_blocked["blockers"]) >= 1)

        with self.assertRaises(RollbackRefusedError):
            rollback_demo_migration(
                target_db=self.test_db_name,
                seed_version=DEMO_SEED_VERSION,
                confirm_rollback=True,
                database_url=self.admin_url,
            )
        self.assertEqual(self._table_counts()["product_variants"], 126)

        # 4. Subsequent modification by another ingestion run also blocks rollback cleanly
        self.setUp()
        seeded3 = apply_demo_migration(
            target_db=self.test_db_name,
            confirm_apply=True,
            database_url=self.admin_url,
        )
        with Session(self.admin_engine) as s:
            other_src = DataSource(source_key="manual_patch_src", display_name="Manual Patch", source_kind="manual_curation", default_data_origin="editorial", trust_tier="provisional")
            s.add(other_src)
            s.flush()
            other_run = IngestionRun(source_id=other_src.id, run_key="patch-run-1", run_type="manual_patch", status="completed", schema_version="step2b_v1")
            s.add(other_run)
            s.flush()
            v_mod = s.execute(select(ProductVariant).where(ProductVariant.id == "lap-air-m3-13")).scalar_one()
            v_mod.last_ingestion_run_id = other_run.id
            s.commit()

        prev_mod = preview_demo_rollback(
            seed_version=DEMO_SEED_VERSION,
            target_db=self.test_db_name,
            database_url=self.admin_url,
        )
        self.assertFalse(prev_mod["can_rollback"])
        self.assertTrue(any("Modified by subsequent run" in b["reason"] for b in prev_mod["blockers"]))
        with self.assertRaises(RollbackRefusedError):
            rollback_demo_migration(
                target_db=self.test_db_name,
                seed_version=DEMO_SEED_VERSION,
                confirm_rollback=True,
                database_url=self.admin_url,
            )
        self.assertEqual(self._table_counts()["product_variants"], 126)

    def test_database_permission_boundaries_across_ro_ingest_and_migrator(self):
        ro_test_url = self.target.url_for(READ_ONLY)
        ingest_test_url = self.target.url_for(INGEST)

        # Read-only role can dry-run, CANNOT apply or rollback
        dry_ro = dry_run_demo_migration(target_db=self.test_db_name, database_url=ro_test_url)
        self.assertEqual(dry_ro["status"], "ready_to_apply")

        with self.assertRaises(DemoMigrationError):
            apply_demo_migration(
                target_db=self.test_db_name,
                confirm_apply=True,
                database_url=ro_test_url,
            )

        # Least-privilege ingestion role CAN apply, CANNOT delete/rollback or mutate price_observations
        seeded_ing = apply_demo_migration(
            target_db=self.test_db_name,
            confirm_apply=True,
            database_url=ingest_test_url,
        )
        self.assertEqual(seeded_ing["status"], "seeded")
        self.assertEqual(seeded_ing["target"]["role"], "techwisee_ingest")

        # Read-only role CAN verify and serve Flask app cleanly
        ver_ro = verify_demo_migration(target_db=self.test_db_name, database_url=ro_test_url)
        self.assertTrue(ver_ro["ok"])
        self.assertEqual(ver_ro["target"]["role"], "techwisee_app_ro")

        ro_mgr = ReadOnlySessionManager(
            self.target.guard_engine(create_readonly_engine(DatabaseConfig(url=ro_test_url)))
        )
        try:
            ro_repos = RepositoryContainer(
                products=PostgreSQLProductRepository(ro_mgr),
                offers=PostgreSQLOfferRepository(ro_mgr),
                price_history=PostgreSQLPriceHistoryRepository(ro_mgr),
            )
            client = create_app(ro_repos).test_client()
            health = client.get("/api/health").get_json()
            self.assertEqual(health["total_products"], 126)
            self.assertEqual(health["data_origin"], "demo")
            self.assertEqual(health["data_source"], "TechWisee Demo Reference Catalog")
            with self.assertRaises(DataSourceUnavailableError):
                with ro_mgr.read_session() as s_ro:
                    s_ro.execute(text("DELETE FROM product_variants"))
        finally:
            ro_mgr.dispose()

        # Ingestion role CANNOT update/delete append-only price_observations or run rollback
        ing_eng = self.target.guard_engine(create_engine(ingest_test_url, future=True))
        try:
            with self.assertRaises(ProgrammingError):
                with ing_eng.begin() as conn:
                    conn.execute(text("UPDATE price_observations SET observed_price_amount = 1.00"))
            with self.assertRaises(ProgrammingError):
                with ing_eng.begin() as conn:
                    conn.execute(text("DELETE FROM price_observations"))
        finally:
            ing_eng.dispose()

        with self.assertRaises(ProgrammingError):
            rollback_demo_migration(
                target_db=self.test_db_name,
                seed_version=DEMO_SEED_VERSION,
                confirm_rollback=True,
                database_url=ingest_test_url,
            )
        self.assertEqual(self._table_counts()["product_variants"], 126)

        # Authorized migrator role CAN rollback cleanly and allow re-apply
        rb = rollback_demo_migration(
            target_db=self.test_db_name,
            seed_version=DEMO_SEED_VERSION,
            confirm_rollback=True,
            database_url=self.admin_url,
        )
        self.assertEqual(rb["status"], "rolled_back")
        self.assertEqual(self._table_counts()["product_variants"], 0)
        self.assertEqual(self._table_counts()["ingestion_runs"], 1)  # audit row preserved!

        # Clean re-apply after rollback succeeds
        reseeded = apply_demo_migration(
            target_db=self.test_db_name,
            confirm_apply=True,
            database_url=ingest_test_url,
        )
        self.assertEqual(reseeded["status"], "seeded")
        self.assertEqual(self._table_counts()["product_variants"], 126)


if __name__ == "__main__":
    unittest.main()
