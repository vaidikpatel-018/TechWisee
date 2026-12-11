"""Opt-in Step 6L checks against the existing disposable PostgreSQL seed.

Run this module alone with the PostgreSQL test opt-in and unittest failfast.
Production writer transactions commit or roll back savepoints. An outer transaction
owns all synthetic changes, including approved visibility, and is always rolled back.
"""

from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
import json
from unittest import TestCase
from unittest.mock import patch

from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app import create_app
from backend.data.compat import EXTERNAL_CATALOGUE_METADATA
from backend.db import external_ingestion as writer
from backend.db.gtin import compute_gs1_check_digit
from backend.db.models import DataSource, FieldProvenance, IngestionRun, ProductVariant, QuarantineRecord
from backend.db.session import ReadOnlySessionManager
from backend.demo_migration.manifest import build_demo_source_manifest
from backend.demo_migration.mapper import map_and_validate_manifest
from backend.demo_migration.pipeline import (
    _DEMO_SEED_ADVISORY_LOCK_ID, _EXPECTED_ALEMBIC_REVISION, _EXPECTED_APP_TABLES, _compare_migrated_state,
)
from backend.engine.recommender import assess_specification_recommendation, recommend_products
from backend.repositories.postgres import PostgreSQLOfferRepository, PostgreSQLPriceHistoryRepository, PostgreSQLProductRepository
from backend.repositories.provider import RepositoryContainer
from postgres_test_safety import (
    INGEST, MIGRATOR, READ_ONLY, TEST_DATABASE, UnsafeTestDatabaseError, _IDENTITY_SQL, load_verified_test_database,
)
from test_external_ingestion_step6k import exact, mapped, policy


NAMESPACE = "step6l-synthetic"
STAGING_TABLES = {"brands", "categories", "data_sources", "field_provenance", "ingestion_runs", "product_families",
                  "product_variants", "quarantine_records"}
TABLE_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
_OTHER_CLIENTS = text("""
    SELECT count(*) FROM pg_catalog.pg_stat_activity
    WHERE datname = pg_catalog.current_database() AND pid <> pg_catalog.pg_backend_pid()
      AND backend_type = 'client backend'
""")


def _require(condition, message):
    if not condition:
        raise UnsafeTestDatabaseError(message)


@contextmanager
def _engines():
    target = load_verified_test_database(verify_roles=True)
    engines = {}
    try:
        for role in (MIGRATOR, READ_ONLY, INGEST):
            engines[role] = target.guard_engine(create_engine(
                target.url_for(role), poolclass=NullPool, hide_parameters=True,
                connect_args={"connect_timeout": 5, "application_name": NAMESPACE,
                              "options": "-c statement_timeout=10000 -c lock_timeout=3000"},
            ))
        yield target, engines
    finally:
        for engine in engines.values():
            engine.dispose()


def _role_privileges(connection):
    tables = sorted(_EXPECTED_APP_TABLES | {"alembic_version"})
    table_grants = connection.execute(text("""
        SELECT role, relation, privilege, has_table_privilege(role, 'public.' || relation, privilege) AS allowed
        FROM unnest(CAST(:roles AS text[])) AS role
        CROSS JOIN unnest(CAST(:tables AS text[])) AS relation
        CROSS JOIN unnest(CAST(:privileges AS text[])) AS privilege
        ORDER BY role, relation, privilege
    """), {"roles": [MIGRATOR, READ_ONLY, INGEST], "tables": tables, "privileges": list(TABLE_PRIVILEGES)}).all()
    extras = connection.execute(text("""
        SELECT rolname, rolsuper, rolcreaterole, rolcreatedb, rolcanlogin, rolreplication, rolbypassrls,
               has_schema_privilege(rolname, 'public', 'USAGE') AS schema_usage,
               has_schema_privilege(rolname, 'public', 'CREATE') AS schema_create,
               has_function_privilege(rolname, 'public.fn_is_valid_gs1_gtin14(character)', 'EXECUTE') AS gtin_execute
        FROM pg_catalog.pg_roles WHERE rolname = ANY(:roles) ORDER BY rolname
    """), {"roles": [MIGRATOR, READ_ONLY, INGEST]}).all()
    sequences = connection.execute(text("""
        SELECT role, sequencename,
               has_sequence_privilege(role, 'public.' || sequencename, 'USAGE') AS usage,
               has_sequence_privilege(role, 'public.' || sequencename, 'SELECT') AS can_select,
               has_sequence_privilege(role, 'public.' || sequencename, 'UPDATE') AS can_update,
               last_value
        FROM pg_catalog.pg_sequences CROSS JOIN unnest(CAST(:roles AS text[])) AS role
        WHERE schemaname = 'public' ORDER BY role, sequencename
    """), {"roles": [MIGRATOR, READ_ONLY, INGEST]}).all()
    grants = {(role, table, permission): allowed for role, table, permission, allowed in table_grants}
    for table in _EXPECTED_APP_TABLES:
        _require(grants[READ_ONLY, table, "SELECT"] and grants[INGEST, table, "SELECT"],
                 f"Required SELECT privilege is absent on public.{table}.")
        _require(not any(grants[READ_ONLY, table, privilege] for privilege in TABLE_PRIVILEGES[1:]),
                 f"Runtime role has unexpected write privileges on public.{table}.")
        _require(not any(grants[INGEST, table, privilege] for privilege in ("DELETE", "TRUNCATE", "TRIGGER")),
                 f"Ingestion role has unexpected destructive privileges on public.{table}.")
    for table in STAGING_TABLES:
        _require(all(grants[INGEST, table, privilege] for privilege in ("INSERT", "UPDATE")),
                 f"Required ingestion write privilege is absent on public.{table}.")
    _require(grants[MIGRATOR, "alembic_version", "SELECT"] and not any(
        grants[role, "alembic_version", privilege] for role in (READ_ONLY, INGEST) for privilege in TABLE_PRIVILEGES
    ), "Alembic revision access differs from the fixture contract.")
    _require({row.rolname for row in extras} == {MIGRATOR, READ_ONLY, INGEST}, "Expected test roles are missing.")
    for row in extras:
        if row.rolname != MIGRATOR:
            _require(row.rolcanlogin and row.schema_usage and row.gtin_execute and not any((
                row.rolsuper, row.rolcreaterole, row.rolcreatedb, row.rolreplication, row.rolbypassrls, row.schema_create,
            )), f"Unexpected privilege attributes for {row.rolname}.")
    for table in STAGING_TABLES - {"categories", "product_families", "product_variants"}:
        _require(any(row.role == INGEST and row.sequencename == f"{table}_id_seq" and row.usage and not row.can_update
                     for row in sequences), f"Ingestion sequence privileges are unexpected for public.{table}.")
    return ([tuple(row) for row in table_grants], [tuple(row) for row in extras],
            [tuple(row[:-1]) for row in sequences]), {row.sequencename: row.last_value for row in sequences}


def _snapshot(engines, *, before_write=True):
    with engines[MIGRATOR].connect().execution_options(
        isolation_level="REPEATABLE READ", postgresql_readonly=True,
    ) as connection:
        _require(connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on",
                 "Test snapshot requires a read-only transaction.")
        _require(connection.execute(_OTHER_CLIENTS).scalar_one() == 0, "Unrelated sessions are present on the test database.")
        identity = tuple(connection.execute(text(_IDENTITY_SQL)).one())
        revision = connection.exec_driver_sql("SELECT version_num FROM public.alembic_version ORDER BY 1").scalars().all()
        _require(revision == [_EXPECTED_ALEMBIC_REVISION], "The disposable database Alembic revision is unexpected.")
        privileges, sequences = _role_privileges(connection)
        tables = {}
        for table in sorted(_EXPECTED_APP_TABLES):
            rows = connection.exec_driver_sql(f'SELECT id, row_to_json(r)::text FROM public.{table} AS r ORDER BY id').all()
            tables[table] = {str(key): sha256(payload.encode()).hexdigest() for key, payload in rows}
        residuals = connection.execute(text("""
            SELECT id FROM public.product_variants WHERE id LIKE :prefix OR full_name ILIKE :namespace
            ORDER BY id
        """), {"prefix": "ext6k-%", "namespace": f"%{NAMESPACE}%"}).scalars().all()
        if before_write:
            _require(not residuals, f"Unexpected external or residual test product IDs: {residuals}.")
        manifest = build_demo_source_manifest()
        mapped_manifest = map_and_validate_manifest(manifest)
        with Session(connection) as session:
            seed = _compare_migrated_state(session, manifest, mapped_manifest)
        if before_write:
            _require(seed["ok"], "The existing disposable database seed failed canonical verification.")
        fingerprint = sha256(json.dumps(tables, sort_keys=True).encode()).hexdigest()
        return {"identity": identity, "version": revision[0], "server_version": connection.exec_driver_sql(
                    "SHOW server_version").scalar_one(), "privileges": privileges,
                "fingerprint": fingerprint, "tables": tables, "sequences": sequences,
                "variant_sha256": seed["product_ids_sha256"], "manifest_sha256": manifest.manifest_checksum_sha256,
                "seed_verified": seed["ok"], "residuals": residuals,
                "superseded": connection.exec_driver_sql(
                    "SELECT count(*) FROM public.field_provenance WHERE superseded_by_id IS NOT NULL").scalar_one()}


def _runtime_repo(engine):
    return PostgreSQLProductRepository(ReadOnlySessionManager(engine))


def _report(stage, snapshot, **other):
    database, role, login, address, port, started_at, oid = snapshot["identity"]
    print(json.dumps({"check": stage, "database": database, "migrator_role": role, "login": login,
                      "server_address": address, "server_port": port, "postmaster_started_at": str(started_at),
                      "database_oid": oid, "server_version": snapshot["server_version"], "alembic": snapshot["version"],
                      "verified_roles": [MIGRATOR, READ_ONLY, INGEST], "other_client_sessions": 0,
                      "table_counts": {table: len(rows) for table, rows in snapshot["tables"].items()},
                      "table_fingerprint": snapshot["fingerprint"], "demo_product_ids_sha256": snapshot["variant_sha256"],
                      "demo_manifest_sha256": snapshot["manifest_sha256"], "superseded_provenance": snapshot["superseded"],
                      **other}, sort_keys=True), flush=True)


def preflight_only():
    with _engines() as (_, engines):
        snapshot = _snapshot(engines)
        _require(_runtime_repo(engines[READ_ONLY]).count() == 126, "Runtime role cannot read the full demo catalogue.")
        _report("read_only_preflight", snapshot)


def _barcode(number):
    body = f"0206{number:09d}"
    return body + compute_gs1_check_digit(body)


def _record(suffix, *, rich=False, same_identifier=None, **fields):
    code = f"{NAMESPACE}-{same_identifier or suffix}"
    optional = {"weight_kg": 1.4, "width_mm": 315, "length_mm": 234, "thickness_mm": 17,
                "battery_hours": 11} if rich else {}
    defaults = {"brand": "Step6L Synthetic Lab", "model": code, "mpn": code, "gtin": None}
    return exact(f"{NAMESPACE}-{suffix}", **(defaults | optional | fields))


def _plan(*entries, display=True):
    return mapped(*entries, source=policy(source_id=NAMESPACE, display=display))


class _SavepointReads:
    def __init__(self, connection):
        self.connection = connection

    @contextmanager
    def read_session(self):
        with Session(self.connection, join_transaction_mode="create_savepoint") as session:
            yield session

    def close_request_session(self, _error):
        pass


class PostgresExternalIngestionStep6LTests(TestCase):
    @classmethod
    def setUpClass(cls):
        managers = _engines()
        cls.target, cls.engines = managers.__enter__()
        cls.addClassCleanup(managers.__exit__, None, None, None)
        cls.before = _snapshot(cls.engines)
        cls.runtime_repo = _runtime_repo(cls.engines[READ_ONLY])
        _require(cls.runtime_repo.count() == 126, "Runtime role cannot read the full demo catalogue.")
        cls.addClassCleanup(cls.check_final_snapshot)
        _report("live_preflight", cls.before)

    @classmethod
    def check_final_snapshot(cls):
        after = _snapshot(cls.engines, before_write=False)
        differences = {}
        for table, before_rows in cls.before["tables"].items():
            after_rows = after["tables"][table]
            changed = sorted(key for key in before_rows.keys() | after_rows.keys()
                             if before_rows.get(key) != after_rows.get(key))
            if changed:
                differences[table] = changed
        _require(not differences, f"Unexpected data after the outer rollback, by table and row ID: {differences}.")
        _require(not after["residuals"], f"Residual test product IDs: {after['residuals']}.")
        _require(after["seed_verified"], "The disposable database seed failed post-test canonical verification.")
        for key in ("identity", "version", "privileges", "fingerprint", "variant_sha256", "manifest_sha256", "superseded"):
            _require(cls.before[key] == after[key], f"Post-test verification changed: {key}.")
        _report("post_test", after, application_tables_unchanged=True, privileges_unchanged=True,
                sequence_counters_advanced=sorted(name for name, value in after["sequences"].items()
                                                  if cls.before["sequences"].get(name) != value))

    def setUp(self):
        self.connection = self.engines[INGEST].connect()
        self.addCleanup(self.connection.close)
        outer = self.connection.begin()
        self.addCleanup(outer.rollback)
        _require(self.connection.execute(_OTHER_CLIENTS).scalar_one() == 0,
                 "Unrelated sessions appeared before the write fixture.")
        _require(self.connection.exec_driver_sql("SHOW transaction_isolation").scalar_one() == "read committed",
                 "The write fixture isolation differs from the external writer contract.")
        _require(self.connection.execute(select(func.pg_try_advisory_xact_lock(_DEMO_SEED_ADVISORY_LOCK_ID))).scalar_one(),
                 "Another catalogue mutation holds the shared advisory lock.")
        self.reads = _SavepointReads(self.connection)
        self.repositories = RepositoryContainer(PostgreSQLProductRepository(self.reads),
                                                PostgreSQLOfferRepository(self.reads), PostgreSQLPriceHistoryRepository(self.reads))

    def write(self, items, mode="stage"):
        @contextmanager
        def bound_engine(url):
            self.target.check_url(url)
            yield self.engines[INGEST]

        def bound_session(engine):
            self.assertIs(engine, self.engines[INGEST])
            return Session(self.connection, join_transaction_mode="create_savepoint")

        with (patch.object(writer, "load_ingestion_database_url", return_value=self.target.url_for(INGEST)),
              patch.object(writer, "_managed_engine", bound_engine), patch.object(writer, "Session", bound_session)):
            return writer.write_catalogue(items, mode=mode, target_db=TEST_DATABASE)

    def test_private_staging_persists_checked_jsonb_and_stays_invisible(self):
        item, = _plan(_record("private", gtin=_barcode(1)))
        self.assertEqual(self.write([item])["inserted"], 1)
        with self.reads.read_session() as session:
            variant = session.get(ProductVariant, item.variant_id)
            run = session.get(IngestionRun, variant.created_by_run_id)
            self.assertFalse(variant.is_active_in_catalog)
            self.assertEqual(variant.gtin_14, _barcode(1))
            self.assertEqual(variant.migration_meta[EXTERNAL_CATALOGUE_METADATA]["configuration_key"],
                             run.summary_json["configuration"]["key"])
            self.assertEqual(run.summary_json["source_permissions"][NAMESPACE]["decisions"]["redistribution"]["status"],
                             "allowed")
            self.assertEqual(variant.family.category_id, variant.category_id)
            self.assertEqual(variant.family.brand_id, variant.brand_id)
            self.assertIsNone(variant.rating)
            self.assertIsNone(variant.reference_price_amount)
            self.assertEqual(variant.evaluations, [])
        repo = self.repositories.products
        self.assertIsNone(repo.get_by_id(item.variant_id))
        self.assertEqual(repo.get_by_ids([item.variant_id]), {})
        self.assertEqual(repo.count(), 126)
        client = create_app(self.repositories).test_client()
        for response in (client.get(f"/api/search?q={NAMESPACE}"), client.get("/api/discoveries"),
                         client.post("/api/recommend", json={"category_id": "laptops"})):
            self.assertEqual(response.status_code, 200)
            self.assertNotIn(item.variant_id, response.get_data(as_text=True))
        comparison = {"product_a_id": item.variant_id, "product_b_id": "lap-air-m3-13"}
        self.assertEqual(client.post("/api/compare", json=comparison).status_code, 400)

    def test_idempotency_and_same_field_provenance_supersession(self):
        original = _record("supersession")
        first, = _plan(original)
        revised, = _plan(replace(_record("supersession", battery_wh="65 Wh"), revision="step6l-r2"))
        self.assertEqual(self.write([first])["inserted"], 1)
        self.assertEqual(self.write([first])["unchanged"], 1)
        self.assertEqual(self.write([revised])["updated"], 1)
        self.assertEqual(self.write([first])["unchanged"], 1)
        with self.assertRaisesRegex(writer.ExternalIngestionError, "latest stored review"):
            self.write([first], "activate")
        with self.reads.read_session() as session:
            rows = session.scalars(select(FieldProvenance).where(
                FieldProvenance.variant_id == first.variant_id, FieldProvenance.field_key == "battery_wh",
            ).order_by(FieldProvenance.id)).all()
            self.assertEqual([row.raw_value_text for row in rows], ["60 Wh", "65 Wh"])
            prior, current = rows
            self.assertEqual((prior.is_current, prior.superseded_by_id), (False, current.id))
            self.assertEqual((current.is_current, current.verification_status), (True, "verified"))
            self.assertEqual(prior.source_id, current.source_id)
            run = session.get(IngestionRun, current.ingestion_run_id)
            claim, = run.summary_json["field_provenance"]["battery_wh"]
            self.assertEqual((claim["revision"], claim["scope"], claim["normalized_value"]),
                             ("step6l-r2", "exact_variant", 65))

    def test_conflicting_identifiers_and_demo_identity_are_protected(self):
        row, = _plan(_record("first", gtin=_barcode(2)))
        clone, = _plan(_record("collision", gtin=_barcode(2)))
        self.write([row])
        with self.assertRaisesRegex(writer.ExternalIngestionError, "collision on GTIN"):
            self.write([clone])
        original = self.runtime_repo.get_by_id("lap-air-m3-13")
        demo_collision, = _plan(exact(f"{NAMESPACE}-demo-collision", brand=original["brand"], model=original["model"],
                                      gtin=None, mpn=f"{NAMESPACE}-demo-collision",
                                      ram_gb=original["objective_specs"]["ram_gb"],
                                      storage_gb=original["objective_specs"]["storage_gb"]))
        with self.assertRaisesRegex(writer.ExternalIngestionError, "Existing product collision"):
            self.write([demo_collision])
        self.assertEqual(self.repositories.products.get_by_id(original["id"]), original)
        with self.reads.read_session() as session:
            self.assertIsNone(session.get(ProductVariant, clone.variant_id))
            self.assertIsNone(session.get(ProductVariant, demo_collision.variant_id))

    def test_injected_second_candidate_failure_rolls_back_the_full_writer_batch(self):
        items = _plan(_record("rollback-1"), _record("rollback-2"))
        with patch.object(writer, "_record_quarantine", side_effect=[None, RuntimeError("Step 6L injected failure")]):
            with self.assertRaisesRegex(RuntimeError, "Step 6L injected failure"):
                self.write(items)
        with self.reads.read_session() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(ProductVariant).where(
                ProductVariant.id.in_([item.variant_id for item in items]),
            )), 0)
            self.assertIsNone(session.scalar(select(DataSource.id).where(DataSource.display_name == NAMESPACE)))
            self.assertIsNone(session.scalar(select(IngestionRun.id).where(
                IngestionRun.run_key.in_([item.stage_key for item in items]),
            )))
            self.assertIsNone(session.scalar(select(FieldProvenance.id).where(
                FieldProvenance.variant_id.in_([item.variant_id for item in items]),
            )))

    def test_approved_products_use_public_repositories_and_questionnaire_gates(self):
        strong, = _plan(_record("approved", rich=True, gtin=_barcode(3)))
        sparse, = _plan(_record("sparse"))
        unapproved, = _plan(_record("unapproved-rich", rich=True, gtin=_barcode(4)))
        self.write([strong, sparse, unapproved])
        self.assertEqual(self.write([strong, sparse], "activate")["activated"], 2)
        self.assertEqual(self.write([strong, sparse], "activate")["unchanged"], 2)
        products = self.repositories.products.get_by_ids([strong.variant_id, sparse.variant_id, unapproved.variant_id])
        self.assertEqual(set(products), {strong.variant_id, sparse.variant_id})
        self.assertEqual(products[strong.variant_id]["specification_attribution"]["ram_gb"]["source_id"], NAMESPACE)
        self.assertNotIn(EXTERNAL_CATALOGUE_METADATA, products[strong.variant_id]["migration_meta"])
        self.assertEqual(self.runtime_repo.get_by_ids([strong.variant_id, sparse.variant_id, unapproved.variant_id]), {})
        answers = {"usage": "programming", "priority": "portability"}
        assessments = {}
        for item, expected, coverage in ((strong, True, .6867), (sparse, False, .4617)):
            assessment = assess_specification_recommendation(products[item.variant_id], answers, {})
            self.assertEqual(assessment["evidence_eligible"], expected)
            self.assertAlmostEqual(assessment["evidence_coverage"], coverage, places=4)
            assessments[item.variant_id] = assessment
        self.assertLess(assessments[sparse.variant_id]["suitability_score"],
                        assessments[sparse.variant_id]["known_suitability"] * 100)
        self.assertGreater(assessments[strong.variant_id]["suitability_score"],
                           assessments[sparse.variant_id]["suitability_score"])
        unapproved_proj = {
            "id": unapproved.variant_id, "data_origin": "external", "category": "laptops",
            "objective_specs": unapproved.public_values["objective_specs"],
            "capabilities": unapproved.public_values["capabilities"],
            "spec_field_states": unapproved.public_values["spec_field_states"], "specs": {},
        }
        self.assertTrue(assess_specification_recommendation(unapproved_proj, answers, {})["evidence_eligible"])
        result = recommend_products("laptops", answers, {}, limit=50, repositories=self.repositories)
        recommended = {item["id"] for item in result["recommendations"]}
        self.assertIn(strong.variant_id, recommended)
        self.assertNotIn(sparse.variant_id, recommended)
        self.assertNotIn(unapproved.variant_id, recommended)
        hard_fail = assess_specification_recommendation(products[strong.variant_id], {**answers, "ram": "32"}, {"ram": True})
        self.assertFalse(hard_fail["constraints_satisfied"])
        required = recommend_products("laptops", {**answers, "ram": "32"}, {"ram": True}, limit=50,
                                      repositories=self.repositories)
        self.assertNotIn(strong.variant_id, {item["id"] for item in required["recommendations"]})

    def test_shared_writer_lock_excludes_a_second_verified_connection(self):
        with self.engines[INGEST].connect() as contender:
            self.assertFalse(contender.execute(select(func.pg_try_advisory_xact_lock(_DEMO_SEED_ADVISORY_LOCK_ID))).scalar_one())

    def test_quarantine_and_uncleared_rights_block_activation(self):
        conflict, = _plan(_record("conflict", same_identifier="quarantine"),
                          _record("other-conflict", same_identifier="quarantine", battery_wh="65 Wh"))
        pending, = _plan(_record("pending"), display=False)
        self.write([conflict])
        self.write([pending])
        with self.reads.read_session() as session:
            row = session.scalar(select(QuarantineRecord).where(QuarantineRecord.variant_id == conflict.variant_id))
            self.assertEqual((row.entity_scope, row.status), ("spec_conflict", "quarantined"))
        for item in (conflict, pending):
            with self.assertRaisesRegex(writer.ExternalIngestionError, "blocked candidates"):
                self.write([item], "activate")
            self.assertIsNone(self.repositories.products.get_by_id(item.variant_id))
