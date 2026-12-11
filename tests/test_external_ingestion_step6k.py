"""Offline mapping, persistence and read isolation using the production ORM."""

from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
import json
import re
from unittest import TestCase
from unittest.mock import patch

from sqlalchemy import CheckConstraint, DefaultClause, JSON, MetaData, create_engine, event, func, select, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.types import BigInteger

from app import create_app
from backend.data.compat import EXTERNAL_CATALOGUE_METADATA
from backend.db.external_ingestion import ExternalIngestionError, apply_catalogue
from backend.db.gtin import is_valid_gs1_gtin14
from backend.db.models import Base, DataSource, FieldProvenance, IngestionRun, ProductEvaluation, ProductVariant, QuarantineRecord
from backend.normalization.external_catalogue import map_catalogue, mapping_preview
from backend.normalization.external_ingestion_cli import main
from backend.normalization.ingestion import dry_run
from backend.normalization.sources import ConfigurationReview, FieldEvidence, PermissionDecision
from backend.repositories.postgres import PostgreSQLProductRepository
from backend.repositories.provider import RepositoryContainer, create_default_repositories
from test_ingestion_step6c import Adapter, CHECKED, LAPTOP, OEM, PHONE, SOURCE_URL, record


@compiles(JSONB, "sqlite")
@compiles(ARRAY, "sqlite")
def _sqlite_json(_type, _compiler, **_kwargs):
    return "JSON"


@compiles(BigInteger, "sqlite")
def _sqlite_integer(_type, _compiler, **_kwargs):
    return "INTEGER"


class _Every:
    def __init__(self):
        self.value = True

    def step(self, value):
        self.value = self.value and value

    def finalize(self):
        return self.value


class _Any(_Every):
    def __init__(self):
        self.value = False

    def step(self, value):
        self.value = self.value or value


def sqlite_fixture():
    """Clone the relational constraints with SQLite equivalents for the PostgreSQL syntax."""
    engine = create_engine("sqlite+pysqlite:///:memory:")
    engine.dialect.colspecs = {**engine.dialect.colspecs, ARRAY: JSON}

    @event.listens_for(engine, "connect")
    def install_sqlite_equivalents(dbapi, _record):
        dbapi.execute("PRAGMA foreign_keys = ON")
        dbapi.create_function("btrim", 1, lambda value: value.strip(), deterministic=True)
        dbapi.create_function("jsonb_typeof", 1, lambda value: {dict: "object", list: "array"}.get(type(json.loads(value))),
                              deterministic=True)
        dbapi.create_function("fn_is_valid_gs1_gtin14", 1, is_valid_gs1_gtin14, deterministic=True)
        dbapi.create_aggregate("bool_and", 1, _Every)
        dbapi.create_aggregate("bool_or", 1, _Any)
        dbapi.create_collation("C", lambda left, right: (left > right) - (left < right))

    metadata = MetaData()
    for original in Base.metadata.sorted_tables:
        table = original.to_metadata(metadata)
        for column in table.c:
            default = column.server_default
            if type(default) is DefaultClause and "::" in str(default.arg):
                value = str(default.arg).replace("::jsonb", "").replace("'{}'::text[]", "'[]'")
                column.server_default = DefaultClause(text(value))
        for constraint in table.constraints:
            if isinstance(constraint, CheckConstraint):
                value = str(constraint.sqltext).replace("public.", "").replace("::jsonb", "")
                value = value.replace("country_code ~", "country_code REGEXP")
                value = re.sub(r"match_evidence \? '(\w+)'", r"(json_type(match_evidence, '$.\1') IS NOT NULL)", value)
                value = value.replace("EXTRACT(DAY FROM observed_date)", "CAST(strftime('%d', observed_date) AS INTEGER)")
                constraint.sqltext = text(value)
        for index in table.indexes:
            index.dialect_options["sqlite"]["where"] = index.dialect_options["postgresql"]["where"]
    metadata.create_all(engine)
    return engine


def policy(*, display=True, redistribution=True, source_id="fixture-oem"):
    return replace(OEM, source_id=source_id, policy_reference=SOURCE_URL, permissions={
        name: PermissionDecision("allowed" if allowed else "uncertain", SOURCE_URL, "Synthetic reviewed permissions")
        for name, allowed in {"local_storage": True, "normalization": True,
                              "public_display": display, "redistribution": redistribution}.items()
    })


def mapped(*items, source=None):
    plan, missing = map_catalogue(dry_run([Adapter(source or policy(), list(items))]))
    if missing:
        raise AssertionError(missing)
    return plan


def exact(key="notebook", **changes):
    return record(key, {**LAPTOP, **changes}, exact=True)


class ExternalIngestionTests(TestCase):
    def setUp(self):
        self.engine = sqlite_fixture()
        self.addCleanup(self.engine.dispose)

    @contextmanager
    def read_session(self):
        with Session(self.engine) as session:
            yield session

    def write(self, candidates, mode="stage"):
        with Session(self.engine) as session, session.begin():
            return apply_catalogue(session, candidates, mode=mode)

    def close_request_session(self, _error):
        pass

    def test_verified_configuration_without_exact_retail_is_provisional(self):
        fields = {**PHONE, "mpn": None, "manufacturer_model": "FIX-IN-PHONE", "product_family": "Fixture Phone",
                  "software_years": 7}
        entry = record("phone", fields, exact=True)
        evidence = {**entry.evidence, "software_years": replace(entry.evidence["software_years"], scope="family")}
        reviewed = replace(entry, evidence=evidence, configuration_review=ConfigurationReview(
            evidence=FieldEvidence(SOURCE_URL, "review", "configuration", CHECKED),
            rationale="Checked the exact Indian configuration.", applicable_fields=("software_years",),
            regional_differences_resolved=True,
        ))
        item, = mapped(reviewed)
        self.assertEqual(item.snapshot["configuration"]["status"], "verified_configuration")
        self.assertEqual(item.values["variant_identity_status"], "provisional_spec_match")
        self.assertIsNone(item.values["gtin_14"])
        self.assertIsNone(item.values["mpn"])
        self.assertNotIn("software_years", item.values["objective_specs"])
        self.assertEqual(item.snapshot["field_provenance"]["software_years"][0]["scope"], "family")
        self.assertFalse(item.activation_blockers)

    def test_public_routes_cannot_find_a_staged_product(self):
        first, = mapped(exact(weight_kg=1.4, width_mm=315, length_mm=234, thickness_mm=17, battery_hours=11))
        second, = mapped(exact("other", model="Another Laptop", gtin=None, mpn="ANOTHER-IN"))
        memory = create_default_repositories()
        client = create_app(RepositoryContainer(PostgreSQLProductRepository(self), memory.offers, memory.price_history)).test_client()
        self.write([first, second])
        search = "/api/search?q=Fixture%20Laptop&category=laptops"
        comparison = {"product_a_id": first.variant_id, "product_b_id": second.variant_id}
        survey = {"category_id": "laptops", "answers": {"usage": "programming", "ram": "16", "storage": "512"}}
        for response in (client.get(search), client.get("/api/discoveries"), client.post("/api/recommend", json=survey)):
            self.assertEqual(response.status_code, 200)
            self.assertNotIn(first.variant_id, response.get_data(as_text=True))
        self.assertEqual(client.post("/api/compare", json=comparison).status_code, 400)
        self.write([first, second], "activate")
        self.assertIn(first.variant_id, client.get(search).get_data(as_text=True))
        self.assertEqual(client.post("/api/compare", json=comparison).status_code, 200)
        self.assertIn(first.variant_id, client.post("/api/recommend", json=survey).get_data(as_text=True))
        self.assertNotIn(first.variant_id, client.get("/api/discoveries").get_data(as_text=True))

    def test_family_evidence_is_archived_without_configuration_facts(self):
        entry = exact()
        family = replace(entry, evidence={key: replace(claim, scope="family") for key, claim in entry.evidence.items()})
        item, = mapped(family)
        self.assertEqual(item.values["variant_identity_status"], "ambiguous")
        self.assertEqual(item.values["objective_specs"], {})
        self.assertIsNone(item.values["mpn"])
        self.write([item])
        with self.read_session() as session:
            run = session.scalar(select(IngestionRun))
            observed, = run.summary_json["field_provenance"]["ram_gb"]
            self.assertEqual((observed["scope"], observed["normalized_value"]), ("family", 16))
            self.assertEqual(session.scalar(select(func.count(FieldProvenance.id))), 0)
        self.assertIsNone(PostgreSQLProductRepository(self).get_by_id(item.variant_id))

    def test_staging_and_activation_share_snapshot_without_public_leak(self):
        item, = mapped(exact())
        self.assertFalse(item.activation_blockers)
        repo = PostgreSQLProductRepository(self)
        with self.assertRaisesRegex(ExternalIngestionError, "latest stored review"):
            self.write([item], "activate")
        self.assertEqual(self.write([item])["inserted"], 1)
        with Session(self.engine) as session, session.begin():
            variant = session.get(ProductVariant, item.variant_id)
            self.assertFalse(variant.is_active_in_catalog)
            self.assertIsNone(variant.rating)
            self.assertIsNone(variant.review_count)
            self.assertIsNone(variant.reference_price_amount)
            self.assertEqual(session.scalar(select(func.count(ProductEvaluation.id))), 0)
            variant.is_active_in_catalog = True
        self.assertEqual(repo.list_all(), [])
        self.assertEqual(repo.list_by_category("laptops"), [])
        self.assertEqual(repo.get_by_ids([item.variant_id]), {})
        self.assertEqual(repo.count(), 0)
        self.assertEqual(repo.get_category_counts(), {})
        self.assertEqual(self.write([item], "activate")["activated"], 1)
        self.assertEqual(self.write([item], "activate")["unchanged"], 1)
        public = repo.get_by_id(item.variant_id)
        self.assertEqual(public["objective_specs"]["ram_gb"], 16)
        self.assertEqual(public["specification_attribution"]["ram_gb"]["attribution"], OEM.attribution)
        self.assertNotIn(EXTERNAL_CATALOGUE_METADATA, public["migration_meta"])
        self.assertIsNone(public["price"])
        self.assertIsNone(public["rating"])
        self.assertFalse(any(value is not None for value in public["evaluations"]["scores"].values()))
        with Session(self.engine) as session, session.begin():
            variant = session.get(ProductVariant, item.variant_id)
            session.get(DataSource, variant.primary_source_id).is_active = False
        self.assertIsNone(repo.get_by_id(item.variant_id))

    def test_activation_refuses_a_changed_public_projection(self):
        item, = mapped(exact())
        self.write([item])
        changed = replace(item, public_values={**item.public_values, "objective_specs": {"ram_gb": 256}})
        with self.assertRaisesRegex(ExternalIngestionError, "eligible staging revision"):
            self.write([changed], "activate")
        self.assertIsNone(PostgreSQLProductRepository(self).get_by_id(item.variant_id))

    def test_missing_required_or_pending_rights_allow_staging_only(self):
        for entry, source, blocker in (
            (exact(), policy(display=False), "publication_rights_not_cleared"),
            (exact(battery_wh=None), policy(), "required_spec_without_public_configuration_evidence:battery_wh"),
        ):
            with self.subTest(blocker=blocker):
                item, = mapped(entry, source=source)
                preview = mapping_preview([item], [])
                self.assertEqual((preview["can_stage"], preview["can_activate"]), (1, 0))
                self.assertTrue(any(reason.startswith(blocker) for reason in item.activation_blockers))
                self.write([item])
                with self.assertRaisesRegex(ExternalIngestionError, "blocked candidates"):
                    self.write([item], "activate")
        first_party_only, = mapped(exact(), source=policy(redistribution=False))
        preview_fp = mapping_preview([first_party_only], [])
        self.assertEqual((preview_fp["can_stage"], preview_fp["can_activate"]), (1, 1))
        self.assertTrue(first_party_only.snapshot["publication_capabilities"]["search_and_discovery"])
        self.assertFalse(first_party_only.snapshot["publication_capabilities"]["third_party_redistribution"])

    def test_replaying_revision_is_idempotent_and_updates_preserve_history(self):
        first, = mapped(exact())
        later, = mapped(replace(exact(battery_wh="65 Wh"), revision="r2"))
        refreshed, = mapped(replace(exact(), retrieved_at="2026-12-06T11:00:00+05:30"))
        self.assertEqual(first.stage_key, refreshed.stage_key)
        self.assertEqual(self.write([first])["inserted"], 1)
        self.assertEqual(self.write([refreshed])["unchanged"], 1)
        self.write([first], "activate")
        self.assertEqual(self.write([later])["updated"], 1)
        self.assertEqual(self.write([first])["unchanged"], 1)
        with self.assertRaisesRegex(ExternalIngestionError, "latest stored review"):
            self.write([first], "activate")
        with self.read_session() as session:
            rows = session.scalars(select(FieldProvenance).where(FieldProvenance.field_key == "battery_wh")
                                   .order_by(FieldProvenance.id)).all()
            self.assertEqual([row.raw_value_text for row in rows], ["60 Wh", "65 Wh"])
            self.assertEqual(rows[0].superseded_by_id, rows[1].id)
            self.assertFalse(rows[0].is_current)
            self.assertTrue(rows[1].is_current)
            self.assertEqual(session.scalar(select(func.count(IngestionRun.id))), 3)
            variant = session.get(ProductVariant, first.variant_id)
            self.assertFalse(variant.is_active_in_catalog)
        self.assertEqual(self.write([later], "activate")["activated"], 1)

    def test_conflicts_stay_quarantined_even_after_a_clean_snapshot_is_staged(self):
        entry = exact()
        candidate, = mapped(entry, exact("other", battery_wh="65 Wh"))
        self.assertIn("unresolved_quarantine", candidate.activation_blockers)
        self.write([candidate])
        with self.read_session() as session:
            quarantine = session.scalar(select(QuarantineRecord))
            self.assertEqual((quarantine.entity_scope, quarantine.status), ("spec_conflict", "quarantined"))
            run = session.scalar(select(IngestionRun))
            self.assertEqual(len(run.summary_json["field_provenance"]["battery_wh"]), 2)
        clear, = mapped(entry)
        self.assertEqual(clear.variant_id, candidate.variant_id)
        self.write([clear])
        with self.assertRaisesRegex(ExternalIngestionError, "unresolved quarantine"):
            self.write([clear], "activate")
        self.assertIsNone(PostgreSQLProductRepository(self).get_by_id(clear.variant_id))

    def test_collision_cannot_overwrite_a_demo_row_and_rolls_back_batch(self):
        old, = mapped(exact())
        self.write([old])
        with Session(self.engine) as session, session.begin():
            variant = session.get(ProductVariant, old.variant_id)
            variant.is_demo = True
            variant.data_origin = "demo"
            variant.variant_identity_status = "unverified_demo"
            variant.spec_verification = "unverified"
            variant.is_active_in_catalog = True
        alternative, = mapped(exact("collision"))
        independent, = mapped(exact("independent", model="Other Laptop", gtin=None, mpn="OTHER-IN"))
        with self.assertRaisesRegex(ExternalIngestionError, "Existing product collision"):
            self.write([independent, alternative])
        with self.assertRaisesRegex(ExternalIngestionError, "ownership"):
            self.write([old])
        with self.read_session() as session:
            self.assertEqual(session.scalar(select(func.count(ProductVariant.id))), 1)
            self.assertEqual(session.scalar(select(func.count(IngestionRun.id))), 1)
            self.assertEqual(session.get(ProductVariant, old.variant_id).data_origin, "demo")

    def test_failure_after_insert_rolls_back_source_and_evidence(self):
        item, = mapped(exact())
        with patch("backend.db.external_ingestion._record_quarantine", side_effect=RuntimeError("injected")):
            with self.assertRaisesRegex(RuntimeError, "injected"):
                self.write([item])
        with self.read_session() as session:
            for model in (ProductVariant, DataSource, FieldProvenance, IngestionRun):
                self.assertEqual(session.scalar(select(func.count()).select_from(model)), 0)

    def test_command_is_offline_by_default_and_refuses_blocked_writes_early(self):
        report = dry_run([Adapter(policy(display=False), [exact()])])
        with patch("backend.normalization.external_ingestion_cli._review", return_value=report), patch(
            "backend.normalization.external_ingestion_cli.write_catalogue",
        ) as write:
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(main(["fixture.json"]), 0)
            self.assertEqual(json.loads(output.getvalue())["can_stage"], 1)
            with redirect_stderr(StringIO()) as errors:
                self.assertEqual(main(["fixture.json", "--activate", "--target-db", "synthetic"]), 2)
            self.assertEqual(json.loads(errors.getvalue())["can_activate"], 0)
            write.assert_not_called()

    def test_command_sanitizes_storage_failures(self):
        report = dry_run([Adapter(policy(), [exact()])])
        error = OperationalError("insert", {"secret": "fixture-secret"}, RuntimeError("fixture-driver-error"))
        with patch("backend.normalization.external_ingestion_cli._review", return_value=report), patch(
            "backend.normalization.external_ingestion_cli.write_catalogue", side_effect=error,
        ), redirect_stderr(StringIO()) as errors:
            self.assertEqual(main(["fixture.json", "--stage", "--target-db", "synthetic"]), 1)
        self.assertIn("No batch changes were committed", errors.getvalue())
        self.assertNotIn("fixture-secret", errors.getvalue())
        self.assertNotIn("fixture-driver-error", errors.getvalue())
