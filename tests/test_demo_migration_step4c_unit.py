"""
Step 4C Offline Unit Tests: Source Manifest Determinism, Mapping & CLI Guardrails.

Tests deterministic manifest checksums, exact catalogue product ID SHA-256 preservation,
relational mapping invariants, zero-fabrication guarantees, and fail-closed CLI guards
without substituting SQLite or fabricating live PostgreSQL execution.
"""

import copy
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
import unittest
from unittest.mock import MagicMock, patch

from psycopg import OperationalError as DriverOperationalError
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import URL
from sqlalchemy.exc import OperationalError, ProgrammingError

from backend.data.catalog import CANONICAL_PRODUCTS
from backend.demo_migration import (
    DEMO_SEED_VERSION,
    EXPECTED_CATALOG_PRODUCT_IDS_SHA256,
    DemoMigrationSafetyError,
    DemoMigrationValidationError,
    RollbackRefusedError,
    apply_demo_migration,
    build_demo_listing_id,
    build_demo_source_manifest,
    map_and_validate_manifest,
    map_availability_status,
    rollback_demo_migration,
)
from backend.demo_migration.cli import main as cli_main
from backend.demo_migration import pipeline
from backend.exceptions import DataSourceUnavailableError


class Step4CDemoMigrationUnitTests(unittest.TestCase):
    def test_source_manifest_determinism_and_expected_counts(self):
        mf1 = build_demo_source_manifest()
        mf2 = build_demo_source_manifest()

        self.assertEqual(mf1.seed_version, DEMO_SEED_VERSION)
        self.assertEqual(mf1.product_ids_sha256, EXPECTED_CATALOG_PRODUCT_IDS_SHA256)
        self.assertEqual(mf1.manifest_checksum_sha256, mf2.manifest_checksum_sha256)
        self.assertEqual(mf1.expected_counts, mf2.expected_counts)

        self.assertEqual(mf1.expected_counts["categories"], 12)
        self.assertEqual(mf1.expected_counts["brands"], 53)
        self.assertEqual(mf1.expected_counts["product_families"], 126)
        self.assertEqual(mf1.expected_counts["product_variants"], 126)
        self.assertEqual(mf1.expected_counts["product_evaluations"], 444)
        self.assertEqual(mf1.expected_counts["retailers"], 4)
        self.assertEqual(mf1.expected_counts["active_offer_variants"], 22)
        self.assertEqual(mf1.expected_counts["active_offers"], 75)
        self.assertEqual(mf1.expected_counts["quarantined_offer_variants"], 2)
        self.assertEqual(mf1.expected_counts["quarantined_offers"], 7)
        self.assertEqual(mf1.expected_counts["active_history_variants"], 11)
        self.assertEqual(mf1.expected_counts["active_price_observations"], 132)
        self.assertEqual(mf1.expected_counts["quarantined_history_variants"], 1)
        self.assertEqual(mf1.expected_counts["quarantined_price_observations"], 12)
        self.assertEqual(mf1.expected_counts["quarantine_records"], 3)

    def test_manifest_detects_source_mutation_in_checksum(self):
        baseline = build_demo_source_manifest()
        mutated_products = copy.deepcopy(CANONICAL_PRODUCTS)
        mutated_products[0]["price"] = mutated_products[0]["price"] + 100
        mutated = build_demo_source_manifest(products=mutated_products)

        self.assertEqual(mutated.product_ids_sha256, baseline.product_ids_sha256)
        self.assertNotEqual(mutated.manifest_checksum_sha256, baseline.manifest_checksum_sha256)

    def test_relational_mapping_preserves_honesty_ambiguities_and_sentinels(self):
        mf = build_demo_source_manifest()
        mapped = map_and_validate_manifest(mf)

        self.assertEqual(len(mapped.categories), 12)
        self.assertEqual(len(mapped.brands), 53)
        self.assertEqual(len(mapped.retailers), 4)
        self.assertEqual(len(mapped.product_families), 126)
        self.assertEqual(len(mapped.product_variants), 126)
        self.assertEqual(len(mapped.product_evaluations), 444)
        self.assertEqual(len(mapped.quarantine_records), 3)
        self.assertEqual(len(mapped.retailer_offers), 82)
        self.assertEqual(len(mapped.price_observations), 144)
        self.assertEqual(len(mapped.field_provenance), 165)

        # Conservative 1:1 product family mapping & zero fabricated external IDs
        by_id = {v["id"]: v for v in mapped.product_variants}
        for idx, p in enumerate(CANONICAL_PRODUCTS):
            v = by_id[p["id"]]
            self.assertEqual(v["catalog_position"], idx)
            self.assertEqual(v["family_id"], f"fam-{p['id']}")
            self.assertIsNone(v["gtin_14"])
            self.assertIsNone(v["mpn"])
            self.assertIsNone(v["manufacturer_model_number"])
            self.assertTrue(v["is_demo"])
            self.assertEqual(v["data_origin"], "demo")
            self.assertEqual(v["spec_verification"], "unverified")
            self.assertEqual(v["reference_price_currency"], "INR")

        # 5 binary-1024 storage values preserved without conversion
        binary_1024_ids = [
            v["id"]
            for v in mapped.product_variants
            if v["objective_specs"].get("storage_gb") == 1024
        ]
        self.assertEqual(
            binary_1024_ids,
            [
                "lap-zenbook-14",
                "lap-zephyrus-g14",
                "lap-legion-5i",
                "lap-framework-13",
                "lap-xps-16",
            ],
        )
        for pid in binary_1024_ids:
            self.assertEqual(by_id[pid]["signature_completeness"], "ambiguous")
            self.assertEqual(by_id[pid]["variant_identity_status"], "ambiguous")

        # Unknown laptop battery_wh values stay None / missing
        laptop_vars = [v for v in mapped.product_variants if v["category_id"] == "laptops"]
        self.assertEqual(len(laptop_vars), 12)
        for lv in laptop_vars:
            self.assertIsNone(lv["objective_specs"].get("battery_wh"))
            self.assertEqual(lv["spec_field_states"].get("battery_wh"), "missing")

        # Wired headphones & AC speakers never reintroduce removed sentinels
        for pid in ("hp-ath-m50x", "hp-beyer-dt770", "hp-senn-hd600"):
            self.assertIsNone(by_id[pid]["objective_specs"].get("battery_hours"))
            self.assertEqual(by_id[pid]["spec_field_states"].get("battery_hours"), "not_applicable")
        for e in mapped.product_evaluations:
            if e["variant_id"] in ("hp-ath-m50x", "hp-beyer-dt770", "hp-senn-hd600") and e["metric_key"] == "mic_score":
                self.assertEqual(e["metric_status"], "not_applicable")
                self.assertIsNone(e["metric_value"])
            self.assertIsNone(e["scale_min"])
            self.assertIsNone(e["evaluated_at"])
            self.assertEqual(e["verification_status"], "unverified")
            self.assertFalse(e["is_independent_benchmark"])

        # Offers: internal demo listing IDs, NULL check/verify timestamps, unverified
        for off in mapped.retailer_offers:
            self.assertTrue(off["retailer_listing_id"].startswith("demo-internal:"))
            self.assertIsNone(off["last_checked_at"])
            self.assertIsNone(off["last_verified_at"])
            self.assertIsNotNone(off["source_reported_at"])
            self.assertEqual(off["offer_verification"], "unverified")
            self.assertEqual(off["variant_match_confidence"], "demo_illustrative")
            self.assertFalse(off["discount_verified"])
            self.assertIsNone(off["seller_id_external"])
            self.assertIsNone(off["seller_name"])

        # Historical observations: monthly granularity, NULL observed_at, NULL retailer_id
        for obs in mapped.price_observations:
            self.assertEqual(obs["observation_granularity"], "month")
            self.assertEqual(obs["observed_date"].day, 1)
            self.assertIsNone(obs["observed_at"])
            self.assertIsNone(obs["retailer_id"])
            self.assertEqual(obs["verification_status"], "unverified")

        # Provenance: honest Python demo source locator without fabricated URLs or verified dates
        for fp in mapped.field_provenance:
            self.assertIsNone(fp["source_url"])
            self.assertIsNone(fp["verified_at"])
            self.assertIsNone(fp["verified_by"])
            self.assertEqual(fp["data_origin"], "demo")
            self.assertEqual(fp["verification_status"], "unverified")
            self.assertIn("backend/data/catalog.py", fp["source_locator"])

        # Quarantined offer labels stay isolated off product_variants
        self.assertIsNone(by_id["lap-zenbook-14"]["variant_label"])
        self.assertIsNone(by_id["lap-pavilion-aero"]["variant_label"])

    def test_mapper_rejects_sentinel_leak_and_pid_checksum_tampering(self):
        mutated = copy.deepcopy(CANONICAL_PRODUCTS)
        mutated[0]["id"] = "tampered-id"
        mf_bad_id = build_demo_source_manifest(products=mutated)
        with self.assertRaises(DemoMigrationValidationError):
            map_and_validate_manifest(mf_bad_id, require_canonical_pid_checksum=True)

        sentinel_leak = copy.deepcopy(CANONICAL_PRODUCTS)
        for p in sentinel_leak:
            if p["id"] == "hp-ath-m50x":
                p["objective_specs"]["battery_hours"] = 99
        mf_sentinel = build_demo_source_manifest(products=sentinel_leak)
        with self.assertRaises(DemoMigrationValidationError):
            map_and_validate_manifest(mf_sentinel, require_canonical_pid_checksum=False)

        self.assertEqual(map_availability_status("Unknown"), "unknown")
        self.assertEqual(
            build_demo_listing_id(scope="active", product_id="lap-air-m3-13", retailer_slug="croma", index=3),
            "demo-internal:active:lap-air-m3-13:croma:3",
        )

    def test_mutating_and_destructive_guards_refuse_missing_confirmation_or_target_db(self):
        with self.assertRaises(DemoMigrationSafetyError):
            apply_demo_migration(target_db="techwisee_test", confirm_apply=False)

        with patch.dict(os.environ, {"TECHWISEE_INGESTION_DATABASE_URL": "postgresql+psycopg://ing:pw@127.0.0.1:5432/techwisee_test"}):
            with self.assertRaises(DemoMigrationSafetyError):
                apply_demo_migration(target_db="", confirm_apply=True)

        with self.assertRaises(DemoMigrationSafetyError):
            rollback_demo_migration(target_db="techwisee_test", seed_version=DEMO_SEED_VERSION, confirm_rollback=False)

        with self.assertRaises(RollbackRefusedError):
            rollback_demo_migration(target_db="techwisee_test", seed_version=None, run_key=None, confirm_rollback=True)

class Step4CCliAndRollbackTests(unittest.TestCase):
    _SECRET = "placeholder-secret"
    _SQL = "SELECT private_column FROM private_table"

    def _run_cli(self, args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            result = cli_main(args)
        return result, stdout.getvalue(), stderr.getvalue()

    def _assert_cli_error(self, args, kind):
        code, stdout, stderr = self._run_cli(args)
        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertNotIn(self._SECRET, stderr)
        self.assertNotIn(self._SQL, stderr)
        self.assertEqual(json.loads(stderr)["error"], kind)

    def test_cli_sanitizes_connection_and_database_errors_across_commands(self):
        driver_error = DriverOperationalError(f"connection password={self._SECRET}")
        connection_error = OperationalError(self._SQL, {"secret": self._SECRET}, driver_error)
        query_error = ProgrammingError(self._SQL, {"secret": self._SECRET}, RuntimeError(self._SECRET))
        cases = (
            ("dry_run_demo_migration", ["dry-run"], connection_error, "DatabaseConnectionError"),
            ("verify_demo_migration", ["verify"], DataSourceUnavailableError(self._SECRET), "DatabaseConnectionError"),
            ("preview_demo_rollback", ["rollback-preview"], driver_error, "DatabaseConnectionError"),
            ("rollback_demo_migration", ["rollback", "--target-db", "techwisee_test", "--confirm-rollback"],
             query_error, "DatabaseOperationError"),
        )
        for function, args, error, kind in cases:
            with self.subTest(command=args[0]), patch(f"backend.demo_migration.cli.{function}", side_effect=error):
                self._assert_cli_error(args, kind)

    def test_cli_sanitizes_malformed_database_configuration(self):
        bad_url = f"postgresql+psycopg://fake@localhost:not-a-port/techwisee_test?password={self._SECRET}"
        with patch.dict(os.environ, {"TECHWISEE_TEST_DATABASE_URL": bad_url}):
            self._assert_cli_error(
                ["verify", "--database-url-env", "TECHWISEE_TEST_DATABASE_URL"], "DatabaseConfigurationError"
            )

    def test_read_only_command_reports_session_connection_failure_as_json(self):
        error = OperationalError(None, None, DriverOperationalError(f"connection password={self._SECRET}"))
        url = URL.create("postgresql+psycopg", database="techwisee_test")
        with (
            patch.object(pipeline, "resolve_migration_target_url", return_value=url),
            patch.object(pipeline, "_managed_engine") as engine,
            patch.object(pipeline, "Session") as session,
        ):
            session.return_value.__enter__.return_value.execute.side_effect = error
            self._assert_cli_error(["dry-run"], "DatabaseConnectionError")
        engine.assert_called_once_with(url, readonly=True)

    def test_cli_sanitizes_wrapped_apply_error_and_failure_audit(self):
        error = ProgrammingError(self._SQL, {"secret": self._SECRET}, RuntimeError(self._SECRET))
        url = URL.create("postgresql+psycopg", database="techwisee_test")
        with (
            patch.object(pipeline, "resolve_migration_target_url", return_value=url),
            patch.object(pipeline, "_managed_engine"),
            patch.object(pipeline, "Session"),
            patch.object(pipeline, "_validate_target_and_schema"),
            patch.object(pipeline, "_analyze_seed_state", return_value={"conflicts": [], "status": "ready_to_apply"}),
            patch.object(pipeline, "_find_demo_source", side_effect=error),
            patch.object(pipeline, "_record_failed_audit_run", return_value="demo-seed:failed:test") as audit,
        ):
            self._assert_cli_error(
                ["apply", "--target-db", "techwisee_test", "--confirm-apply"], "DatabaseOperationError"
            )
        audit.assert_called_once()
        self.assertEqual(audit.call_args.args[2], "Demo migration failed (ProgrammingError).")

    def test_cli_success_parses_all_commands_and_emits_structured_output(self):
        cases = (
            ("dry-run", "dry_run_demo_migration", [], {"conflicts": []}),
            ("verify", "verify_demo_migration", [], {"ok": True}),
            ("rollback-preview", "preview_demo_rollback", ["--run-key", "seed-run"], {"can_rollback": True}),
            ("apply", "apply_demo_migration", ["--confirm-apply"], {"status": "seeded"}),
            ("rollback", "rollback_demo_migration", ["--run-key", "seed-run", "--confirm-rollback"],
             {"status": "rolled_back"}),
        )
        for command, function, flags, result in cases:
            args = [command, "--target-db", "techwisee_test", "--database-url-env", "TECHWISEE_TEST_DATABASE_URL"]
            with self.subTest(command=command), patch(f"backend.demo_migration.cli.{function}", return_value=result) as call:
                code, stdout, stderr = self._run_cli(args + flags)
                self.assertEqual((code, json.loads(stdout), stderr), (0, result, ""))
                call.assert_called_once()
                options = call.call_args.kwargs
                self.assertEqual(options["target_db"], "techwisee_test")
                self.assertEqual(options["database_url_env"], "TECHWISEE_TEST_DATABASE_URL")
                if command in ("rollback-preview", "rollback"):
                    self.assertEqual(options["run_key"], "seed-run")
                    self.assertIsNone(options["seed_version"])
                else:
                    self.assertEqual(options["manifest"].seed_version, DEMO_SEED_VERSION)
                for flag in ("confirm_apply", "confirm_rollback"):
                    if f"--{flag.replace('_', '-')}" in flags:
                        self.assertIs(options[flag], True)

    def test_cli_completed_checks_report_conflicts_or_blockers_with_code_two(self):
        for command, function, result in (
            ("dry-run", "dry_run_demo_migration", {"conflicts": [{"table": "product_variants"}]}),
            ("verify", "verify_demo_migration", {"ok": False}),
            ("rollback-preview", "preview_demo_rollback", {"can_rollback": False}),
        ):
            with self.subTest(command=command), patch(f"backend.demo_migration.cli.{function}", return_value=result):
                code, stdout, stderr = self._run_cli([command])
                self.assertEqual((code, json.loads(stdout), stderr), (2, result, ""))

    def test_cli_missing_mutation_confirmation_refuses_before_engine_creation(self):
        for command in ("apply", "rollback"):
            with self.subTest(command=command), patch.object(pipeline, "_managed_engine") as engine:
                self._assert_cli_error(
                    [command, "--target-db", "techwisee_test", "--seed-version", DEMO_SEED_VERSION],
                    "DemoMigrationSafetyError",
                )
                engine.assert_not_called()

    def test_cli_rejects_target_mismatch_before_schema_or_mutation_queries(self):
        with (
            patch.object(pipeline, "resolve_migration_target_url"),
            patch.object(pipeline, "_managed_engine"),
            patch.object(pipeline, "Session") as session,
        ):
            db = session.return_value.__enter__.return_value
            db.execute.return_value.scalar_one.side_effect = ["techwisee_test", "techwisee_migrator"]
            self._assert_cli_error(["apply", "--target-db", "techwisee", "--confirm-apply"], "DemoMigrationSafetyError")
        self.assertEqual([str(call.args[0]) for call in db.execute.call_args_list],
                         ["SELECT current_database()", "SELECT current_user"])

    def test_cli_refuses_ineligible_run_by_key_without_building_a_rollback_plan(self):
        for command, flags in (("rollback-preview", []), ("rollback", ["--confirm-rollback"])):
            with (
                self.subTest(command=command),
                patch.object(pipeline, "resolve_migration_target_url"),
                patch.object(pipeline, "_managed_engine"),
                patch.object(pipeline, "_validate_target_and_schema"),
                patch.object(pipeline, "_analyze_rollback_plan") as plan,
                patch.object(pipeline, "Session") as session,
            ):
                db = session.return_value.__enter__.return_value
                db.execute.return_value.scalars.return_value.all.return_value = []
                self._assert_cli_error(
                    [command, "--target-db", "techwisee_test", "--run-key", "ineligible", *flags],
                    "RollbackRefusedError",
                )
                plan.assert_not_called()

    def test_both_selectors_only_query_completed_demo_runs_and_demo_sources(self):
        for selector, value, parameter in (
            ("run_key", "sample-run", "run_key_1"),
            ("seed_version", DEMO_SEED_VERSION, "param_1"),
        ):
            with self.subTest(selector=selector):
                session = MagicMock()
                eligible_run = pipeline.IngestionRun(run_type="demo_seed", status="completed_with_warnings")
                session.execute.return_value.scalars.return_value.all.return_value = [eligible_run]
                selection = {"seed_version": None, "run_key": None}
                selection[selector] = value
                selected = pipeline._resolve_target_seed_run(session, **selection)
                self.assertIs(selected, eligible_run)
                session.execute.assert_called_once()
                query = session.execute.call_args.args[0].compile(dialect=postgresql.dialect())
                self.assertEqual(query.params["status_1"], ["completed", "completed_with_warnings"])
                self.assertEqual(query.params["run_type_1"], "demo_seed")
                self.assertEqual(query.params["source_kind_1"], "demo_seed")
                self.assertEqual(query.params["default_data_origin_1"], "demo")
                self.assertEqual(query.params[parameter], value)
                self.assertIn("JOIN data_sources ON data_sources.id = ingestion_runs.source_id", str(query))

    def test_rollback_lookup_refuses_missing_or_ambiguous_eligible_runs(self):
        session = MagicMock()
        matches = session.execute.return_value.scalars.return_value
        matches.all.return_value = []
        with self.assertRaisesRegex(RollbackRefusedError, "No matching completed demo seed run"):
            pipeline._resolve_target_seed_run(session, seed_version=None, run_key="ineligible-run")
        matches.all.return_value = [object(), object()]
        with self.assertRaisesRegex(RollbackRefusedError, "specify --run-key"):
            pipeline._resolve_target_seed_run(session, seed_version=DEMO_SEED_VERSION, run_key=None)


if __name__ == "__main__":
    unittest.main()
