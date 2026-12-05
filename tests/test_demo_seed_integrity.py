"""Offline integrity checks using mapped seed rows and a mocked SQLAlchemy session."""

from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import unittest
from unittest.mock import MagicMock, patch

from sqlalchemy.engine import URL
from sqlalchemy.sql import Select

from backend.demo_migration import pipeline
from backend.demo_migration.manifest import build_demo_source_manifest
from backend.demo_migration.mapper import map_and_validate_manifest


def _columns(spec, *resolved):
    return {name: deepcopy(value) for name, value in spec.items() if name not in resolved}


class Step4CSeedIntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = build_demo_source_manifest()
        cls.mapped = map_and_validate_manifest(cls.manifest)

    def setUp(self):
        mapped = self.mapped
        self.source = pipeline.DataSource(id=1, **mapped.source_spec)
        self.run = pipeline.IngestionRun(
            id=2,
            source_id=self.source.id,
            run_key="demo-seed:offline-fixture",
            run_type="demo_seed",
            status="completed",
            source_checksum_sha256=self.manifest.manifest_checksum_sha256,
            summary_json={"seed_version": self.manifest.seed_version},
        )
        lineage = {"source_id": self.source.id, "created_by_run_id": self.run.id, "ingestion_run_id": self.run.id}
        brands = {
            row["canonical_name"]: pipeline.Brand(id=index, **row)
            for index, row in enumerate(mapped.brands, 1)
        }
        retailers = {
            row["display_name"]: pipeline.Retailer(id=index, **row)
            for index, row in enumerate(mapped.retailers, 1)
        }
        quarantines = {
            row["conflict_dedup_key"]: pipeline.QuarantineRecord(
                id=index, **_columns(row, "brand_name", "retailer_name"),
                brand_id=brands[row["brand_name"]].id, **lineage,
            )
            for index, row in enumerate(mapped.quarantine_records, 1)
        }
        quarantine_ids = {key: row.id for key, row in quarantines.items()}
        self.rows = {
            pipeline.DataSource: [self.source],
            pipeline.IngestionRun: [self.run],
            pipeline.Category: [pipeline.Category(**row) for row in mapped.categories],
            pipeline.Brand: list(brands.values()),
            pipeline.Retailer: list(retailers.values()),
            pipeline.ProductFamily: [
                pipeline.ProductFamily(**_columns(row, "brand_name"), brand_id=brands[row["brand_name"]].id)
                for row in mapped.product_families
            ],
            pipeline.ProductVariant: [
                pipeline.ProductVariant(
                    **_columns(row, "brand_name"), brand_id=brands[row["brand_name"]].id,
                    primary_source_id=self.source.id, created_by_run_id=self.run.id, last_ingestion_run_id=self.run.id,
                )
                for row in mapped.product_variants
            ],
            pipeline.ProductEvaluation: [
                pipeline.ProductEvaluation(**_columns(row), **lineage) for row in mapped.product_evaluations
            ],
            pipeline.QuarantineRecord: list(quarantines.values()),
            pipeline.RetailerOffer: [
                pipeline.RetailerOffer(
                    **_columns(row, "retailer_name", "quarantine_dedup_key"),
                    retailer_id=retailers[row["retailer_name"]].id,
                    quarantine_record_id=quarantine_ids.get(row["quarantine_dedup_key"]),
                    **lineage,
                )
                for row in mapped.retailer_offers
            ],
            pipeline.PriceObservation: [
                pipeline.PriceObservation(
                    **_columns(row, "quarantine_dedup_key"),
                    quarantine_record_id=quarantine_ids.get(row["quarantine_dedup_key"]),
                    **lineage,
                )
                for row in mapped.price_observations
            ],
            pipeline.FieldProvenance: [
                pipeline.FieldProvenance(**_columns(row), **lineage) for row in mapped.field_provenance
            ],
        }
        self.session = MagicMock()
        self.session.execute.side_effect = self._read_fixture

        # SQL repository behavior has separate tests. Stub only the verification spot checks.
        self.enter_patch("get_variant_offers", target=pipeline.PostgreSQLOfferRepository, return_value=None)
        self.enter_patch("get_quarantined_entry", target=pipeline.PostgreSQLOfferRepository, return_value={})
        self.enter_patch("get_history", target=pipeline.PostgreSQLPriceHistoryRepository, return_value=[])
        self.enter_patch(
            "get_by_id", target=pipeline.PostgreSQLProductRepository,
            side_effect={
                "lap-air-m3-13": {},
                "hp-ath-m50x": {"evaluations": {"scores": {}}, "specs": {}},
            }.__getitem__,
        )
        price = self.enter_patch("resolve_effective_price")
        price.return_value = {"price_source": "reference_price", "is_verified_offer": False, "effective_price": 134900.0}

    def enter_patch(self, name, *, target=pipeline, **kwargs):
        patcher = patch.object(target, name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def _read_fixture(self, statement, *_):
        result = MagicMock()
        if isinstance(statement, Select):
            column = statement.column_descriptions[0]
            rows = self.rows[column["entity"]]
            result.scalars.return_value.all.return_value = rows
            result.scalar_one_or_none.return_value = rows[0] if rows else None
            if column["name"] == "count":
                result.scalar_one.return_value = len(rows)
        else:
            self.assertIn("pg_advisory_xact_lock", str(statement))
        return result

    def _verify(self, **kwargs):
        return pipeline._compare_migrated_state(self.session, self.manifest, self.mapped, **kwargs)

    def _analyze(self):
        return pipeline._analyze_seed_state(self.session, self.manifest, self.mapped)

    def test_pristine_seed_verifies_and_reapply_is_idempotent(self):
        report = self._verify()
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["product_ids_sha256"], "81753beeb937e913b4f5278d2893e00dc377aec560589b56d1d322901ae6f850")
        self.assertEqual(self.manifest.manifest_checksum_sha256, "afe53383cac528faaa8383b3cc69f2bd7889108e747d7495347f9438621da4f8")
        self.assertEqual(self._analyze()["status"], "already_seeded")

    def test_payload_edits_block_verification_and_reapply_without_count_changes(self):
        cases = (
            (pipeline.ProductVariant, "description", "later edit"),
            (pipeline.ProductEvaluation, "is_active", False),
            (pipeline.PriceObservation, "observed_price_amount", Decimal("1")),
            (pipeline.QuarantineRecord, "conflict_reason", "later edit"),
            (pipeline.FieldProvenance, "is_current", False),
        )
        for model, field, value in cases:
            self._assert_changed_field(model, field, value)
        offer = self.rows[pipeline.RetailerOffer][0]
        with patch.object(offer, "archived_at", datetime(2026, 12, 5, tzinfo=timezone.utc)):
            self._assert_changed_field(pipeline.RetailerOffer, "is_archived", True)
        with patch.object(offer, "seller_name", "Example Seller"):
            self._assert_changed_field(pipeline.RetailerOffer, "offer_scope", "marketplace_seller")

    def test_ingestion_lineage_edits_block_verification_and_reapply(self):
        self._assert_changed_field(pipeline.ProductVariant, "last_ingestion_run_id", 99)
        self._assert_changed_field(pipeline.ProductVariant, "primary_source_id", 99)
        for model in (
            pipeline.ProductEvaluation, pipeline.RetailerOffer, pipeline.PriceObservation,
            pipeline.QuarantineRecord, pipeline.FieldProvenance,
        ):
            for field in ("created_by_run_id", "ingestion_run_id", "source_id"):
                self._assert_changed_field(model, field, 99)

    def _assert_changed_field(self, model, field, value):
        with self.subTest(table=model.__tablename__, field=field), patch.object(self.rows[model][0], field, value):
            report = self._verify()
            self.assertFalse(report["ok"])
            self.assertTrue(any(
                issue["table"] == model.__tablename__ and field in issue.get("fields", ())
                for issue in report["changed"]
            ), report["changed"])
            plan = self._analyze()
            self.assertEqual(plan["status"], "blocked_by_conflicts")
            self.assertTrue(any(issue["table"] == model.__tablename__ for issue in plan["conflicts"]))

    def test_apply_refuses_payload_drift_before_any_writes(self):
        self.rows[pipeline.ProductEvaluation][0].is_active = False
        url = URL.create("postgresql+psycopg", database="techwisee_test")
        self.enter_patch("resolve_migration_target_url", return_value=url)
        self.enter_patch("_managed_engine", return_value=nullcontext(object()))
        self.enter_patch("Session", return_value=nullcontext(self.session))
        self.enter_patch("_validate_target_and_schema", return_value={})
        audit = self.enter_patch("_record_failed_audit_run")
        with self.assertRaisesRegex(pipeline.SeedConflictError, "product_evaluations"):
            pipeline.apply_demo_migration(
                target_db="techwisee_test", confirm_apply=True, manifest=self.manifest
            )
        self.session.add.assert_not_called()
        self.session.flush.assert_not_called()
        audit.assert_not_called()

    def test_duplicate_provenance_keys_do_not_hide_a_superseded_row(self):
        row = self.rows[pipeline.FieldProvenance][0]
        row.is_current = False
        row.superseded_at = datetime(2026, 12, 5, tzinfo=timezone.utc)
        replacement = pipeline.FieldProvenance(
            **self.mapped.field_provenance[0], source_id=self.source.id, created_by_run_id=99, ingestion_run_id=99
        )
        self.rows[pipeline.FieldProvenance].append(replacement)
        report = self._verify()
        self.assertFalse(report["ok"])
        self.assertTrue(any(
            issue["table"] == "field_provenance" and issue.get("reason") == "Duplicate seed record key."
            for issue in report["extra"]
        ))
        self.assertEqual(self._analyze()["status"], "blocked_by_conflicts")

    def test_shared_retailer_domain_and_integration_mode_can_be_enriched(self):
        retailer = self.rows[pipeline.Retailer][0]
        retailer.domain = "store.example"
        retailer.integration_mode = "authorized_api"
        report = self._verify()
        self.assertTrue(report["ok"], report)
        plan = self._analyze()
        self.assertEqual(plan["status"], "already_seeded")
        self.assertEqual(plan["existing_reused_references"]["retailers"], len(self.mapped.retailers))

    def test_retailer_identity_changes_still_block_verification_and_reapply(self):
        retailer = self.rows[pipeline.Retailer][0]
        for field, value in (("slug", "different-store"), ("display_name", "Other Store"),
                             ("default_currency", "USD"), ("country_code", "US")):
            with self.subTest(field=field), patch.object(retailer, field, value):
                report = self._verify()
                self.assertFalse(report["ok"])
                self.assertIn({"table": "retailers", "key": self.mapped.retailers[0]["display_name"]}, report["changed"])
                plan = self._analyze()
                self.assertEqual(plan["status"], "blocked_by_conflicts")
                self.assertTrue(any(issue["kind"] == "reference_conflict" for issue in plan["conflicts"]))

    def test_running_seed_passes_only_in_precommit_verification(self):
        self.run.status = "running"
        precommit = self._verify(expected_run_id=self.run.id)
        self.assertTrue(precommit["ok"], precommit)
        self.assertFalse(self._verify()["ok"])
        self.run.source_id = 99
        precommit = self._verify(expected_run_id=self.run.id)
        self.assertFalse(precommit["ok"])
        self.assertTrue(any(issue.get("field") == "source_id" for issue in precommit["conflicting"]))


if __name__ == "__main__":
    unittest.main()
