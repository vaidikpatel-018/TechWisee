"""Step 8E offline verification tests for the derived integration package and PostgreSQL staging/rollback readiness."""

from contextlib import redirect_stdout
import csv
from io import StringIO
import json
from pathlib import Path
from unittest import SkipTest, TestCase
from zipfile import ZipFile

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import create_app
from audit_step8d import _sheet_rows, audit_export, fingerprint
from backend.categories.registry import CATEGORIES
from backend.data.compat import EXTERNAL_CATALOGUE_METADATA
from backend.db.external_ingestion import (
    ExternalIngestionError,
    analyze_external_rollback,
    apply_catalogue,
    apply_external_rollback,
)
from backend.db.models import (
    Brand,
    Category,
    DataSource,
    FieldProvenance,
    IngestionRun,
    ProductFamily,
    ProductVariant,
    QuarantineRecord,
)
from backend.demo_migration.manifest import build_demo_source_manifest
from backend.demo_migration.mapper import map_and_validate_manifest
from backend.engine.recommender import recommend_diagnostic_products, recommend_products
from backend.normalization.external_catalogue import map_catalogue
from backend.normalization.external_ingestion_cli import main as external_cli_main
from backend.normalization.public_beta_adapter import (
    DEFAULT_PUBLIC_BETA_DIR,
    RESOLVED_PUBLIC_BETA_DIR,
    build_step6k_review,
    run_public_beta_dry_run,
)
from backend.normalization.public_beta_integration import (
    INTEGRATION_PUBLIC_BETA_DIR,
    build_integration_package,
)
from backend.repositories.postgres import PostgreSQLProductRepository
from backend.repositories.provider import (
    INTEGRATION_PREVIEW_MODE,
    RepositoryContainer,
    create_configured_repositories,
    create_default_repositories,
)
from test_external_ingestion_step6k import exact, mapped as map_external, policy, sqlite_fixture
from test_public_beta_step8d import _RESEARCH_SHA256


class Step8EUnitTests(TestCase):
    """Dataset-independent Step 8E SQLite ORM restage-after-rollback and activation gate tests."""

    def test_restage_after_rollback_allocates_revision_keys_and_blocks_rolled_back_activation(self):
        engine = sqlite_fixture()
        self.addCleanup(engine.dispose)
        elig, = map_external(exact("step8e-restage-ok"), source=policy())
        with Session(engine) as s, s.begin():
            self.assertEqual(apply_catalogue(s, [elig], mode="stage")["inserted"], 1)
        with Session(engine) as s, s.begin():
            apply_external_rollback(s, [elig])
        with self.assertRaisesRegex(ExternalIngestionError, "latest stored review"):
            with Session(engine) as s, s.begin():
                apply_catalogue(s, [elig], mode="activate")
        with Session(engine) as s, s.begin():
            self.assertEqual(apply_catalogue(s, [elig], mode="stage")["inserted"], 1)
        with Session(engine) as s:
            r2 = s.scalar(select(IngestionRun).where(IngestionRun.status != "rolled_back"))
            self.assertTrue(r2.run_key.endswith(":r2"))
        with Session(engine) as s, s.begin():
            self.assertEqual(apply_catalogue(s, [elig], mode="activate")["activated"], 1)


class Step8EIntegrationTests(TestCase):
    @classmethod
    def setUpClass(cls):
        for data_dir in (DEFAULT_PUBLIC_BETA_DIR, RESOLVED_PUBLIC_BETA_DIR):
            if not data_dir.exists() or not any(data_dir.iterdir()):
                raise SkipTest(f"Optional local private dataset directory absent: {data_dir}")
        cls.build_summary = build_integration_package(RESOLVED_PUBLIC_BETA_DIR, INTEGRATION_PUBLIC_BETA_DIR)
        cls.audit = audit_export(INTEGRATION_PUBLIC_BETA_DIR)
        cls.repos, _ = create_configured_repositories({"TECHWISEE_CATALOGUE_PREVIEW": INTEGRATION_PREVIEW_MODE})
        cls.dry = run_public_beta_dry_run(INTEGRATION_PUBLIC_BETA_DIR)

    def test_provenance_reconciled_and_workbook_sources_complete(self):
        self.assertEqual(self.audit["products"], 240)
        self.assertEqual(self.audit["unique_ids"], 240)
        self.assertEqual(self.audit["complete_products"], 233)
        self.assertEqual(self.audit["required_present"], 1193)
        self.assertEqual(self.audit["state_sidecar_stale_records"], 0)
        self.assertEqual(self.audit["state_sidecar_stale_fields"], 0)
        self.assertEqual(self.audit["provenance_issues"], [])
        self.assertEqual(self.audit["csv_mismatch_count"], 0)
        self.assertEqual(self.audit["workbook"]["mismatch_count"], 0)
        self.assertEqual(self.audit["workbook"]["source_ids_listed"], 619)
        self.assertEqual(self.audit["workbook"]["canonical_sources_omitted"], 0)
        self.assertEqual(self.audit["workbook"]["unknown_source_ids"], [])

        # Confirm clickable external hyperlink relationships exist for every added Source evidence row
        with ZipFile(INTEGRATION_PUBLIC_BETA_DIR / "techwisee_catalogue.xlsx") as book:
            rows = _sheet_rows(book, 15)
            rels = book.read("xl/worksheets/_rels/sheet15.xml.rels").decode("utf-8")
        self.assertGreaterEqual(len(rows), 648)
        self.assertIn("https://", rels)

        # Verify decimal values, qualifiers, genuine False, not_applicable and missing fields preserved
        cat = json.loads((INTEGRATION_PUBLIC_BETA_DIR / "techwisee_catalogue.json").read_text("utf-8"))
        by_id = {p["id"]: p for p in cat}
        self.assertEqual(by_id["TW-IN-MIC-136C4761"]["objective_specs"]["weight_g"], 70.5)
        self.assertEqual(by_id["TW-IN-SPE-9F7CC6E2"]["objective_specs"]["watts_rms"], 2.0)
        self.assertIn("4 ohms", by_id["TW-IN-SPE-9F7CC6E2"]["supplemental_facts"]["watts_rms_measurement_qualifier"])
        self.assertEqual(by_id["TW-IN-SPE-158B4922"]["objective_specs"]["watts_rms"], 4.2)
        self.assertEqual(by_id["TW-IN-CAM-2FE8022E"]["objective_specs"]["megapixels"], 24.2)
        self.assertIs(by_id["TW-IN-HEA-1CADA71E"]["objective_specs"]["is_wireless"], False)
        self.assertEqual(by_id["TW-IN-SMA-37C1745D"]["spec_field_states"]["discrete_gpu"], "not_applicable")
        self.assertEqual(by_id["TW-IN-MIC-A5E12273"]["spec_field_states"]["polling_hz"], "missing")

        # Machine-readable changelog & source reuse summary exist cleanly
        with (INTEGRATION_PUBLIC_BETA_DIR / "catalogue_changelog.csv").open("r", encoding="utf-8-sig") as fh:
            changes = list(csv.DictReader(fh))
        self.assertEqual(sum(c["change_type"] == "provenance_state_reconciled" for c in changes), 381)
        self.assertEqual(sum(c["change_type"] == "workbook_source_evidence_added" for c in changes), 148)
        reuse = json.loads((INTEGRATION_PUBLIC_BETA_DIR / "source_reuse_summary.json").read_text("utf-8"))
        self.assertEqual(reuse["total_canonical_sources"], 619)
        self.assertEqual(reuse["reuse_status_counts"], {"unresolved": 619})

    def test_source_research_hashes_remain_unchanged(self):
        actual = {
            f"{directory.name}/{name}": checksum
            for directory in (DEFAULT_PUBLIC_BETA_DIR, RESOLVED_PUBLIC_BETA_DIR)
            for name, checksum in fingerprint(directory).items()
        }
        self.assertEqual(actual, _RESEARCH_SHA256)

    def test_step6k_dry_run_and_sqlite_staging_idempotency_isolation_and_rollback(self):
        self.assertEqual(self.dry["disposition_summary"]["representable"], 240)
        self.assertEqual(self.dry["disposition_summary"]["can_stage_private"], 240)
        self.assertEqual(self.dry["disposition_summary"]["accepted_for_public_activation"], 0)
        self.assertEqual(self.dry["disposition_summary"]["quarantined_conflicts"], 7)

        # CLI dry-run supports --public-beta integration package cleanly
        buf = StringIO()
        with redirect_stdout(buf):
            self.assertEqual(external_cli_main(["--public-beta", str(INTEGRATION_PUBLIC_BETA_DIR)]), 0)
        cli_preview = json.loads(buf.getvalue())
        self.assertEqual((cli_preview["representable"], cli_preview["can_stage"], cli_preview["can_activate"]), (240, 240, 0))

        engine = sqlite_fixture()
        self.addCleanup(engine.dispose)

        # Seed all 126 demo variants first to verify zero collisions & full demo preservation
        mf = build_demo_source_manifest()
        mapped = map_and_validate_manifest(mf)
        with Session(engine) as s, s.begin():
            src = DataSource(
                source_key="demo-seed", display_name="Demo", source_kind="demo_seed",
                default_data_origin="demo", trust_tier="unverified",
            )
            s.add(src)
            s.flush()
            run = IngestionRun(
                source_id=src.id, run_key="demo-1", run_type="demo_seed",
                status="completed", schema_version="step2b_v1",
            )
            s.add(run)
            s.flush()
            for c in mapped.categories:
                s.add(Category(**c))
            bmap = {}
            for b in mapped.brands:
                row = Brand(**b)
                s.add(row)
                s.flush()
                bmap[b["canonical_name"]] = row.id
            for f in mapped.product_families:
                s.add(ProductFamily(
                    id=f["id"], category_id=f["category_id"], brand_id=bmap[f["brand_name"]],
                    family_name=f["family_name"], normalized_name=f["normalized_name"],
                    series_code=f["series_code"],
                ))
            s.flush()
            for v in mapped.product_variants:
                kw = {k: val for k, val in v.items() if k != "brand_name"}
                kw["brand_id"] = bmap[v["brand_name"]]
                kw["primary_source_id"] = src.id
                kw["created_by_run_id"] = run.id
                kw["last_ingestion_run_id"] = run.id
                s.add(ProductVariant(**kw))

        # Transactional staging of all 240 candidates + idempotent reapply
        with Session(engine) as s, s.begin():
            res1 = apply_catalogue(s, self.dry["candidates"], mode="stage")
        self.assertEqual(res1, {"mode": "stage", "inserted": 240, "updated": 0, "activated": 0, "unchanged": 0})
        with Session(engine) as s, s.begin():
            res2 = apply_catalogue(s, self.dry["candidates"], mode="stage")
        self.assertEqual(res2, {"mode": "stage", "inserted": 0, "updated": 0, "activated": 0, "unchanged": 240})

        # Verify decimal measurements + Step 8C/8E price observation JSONB preserved, 0 active external rows
        c_m171 = next(
            c for c in self.dry["candidates"]
            if c.snapshot["market_observation"]["original_product_id"] == "TW-IN-MIC-136C4761"
        )
        c_xb100 = next(
            c for c in self.dry["candidates"]
            if c.snapshot["market_observation"]["original_product_id"] == "TW-IN-SPE-9F7CC6E2"
        )
        with Session(engine) as s:
            v_m171 = s.get(ProductVariant, c_m171.variant_id)
            self.assertFalse(v_m171.is_active_in_catalog)
            # Listing-reviewed records archive unverified specs in snapshot JSONB until configuration review
            self.assertEqual(v_m171.objective_specs, {})
            run_m171 = s.get(IngestionRun, v_m171.created_by_run_id)
            self.assertEqual(run_m171.summary_json["objective_specs"]["weight_g"], 70.5)
            obs = v_m171.migration_meta[EXTERNAL_CATALOGUE_METADATA]["market_observation"]
            self.assertEqual((obs["price"], obs["mrp_inr"], obs["price_retailer"]), (549, 1999, "computechstore.in"))

            # Cross-checked records promote verified decimal configuration specs into ProductVariant & FieldProvenance
            v_xb100 = s.get(ProductVariant, c_xb100.variant_id)
            self.assertEqual(v_xb100.objective_specs["watts_rms"], 2.0)
            self.assertEqual(s.scalar(select(func.count(QuarantineRecord.id))), 7)
            self.assertEqual(s.scalar(select(func.count(ProductVariant.id)).where(ProductVariant.is_demo.is_(True))), 126)

        # Public Flask routes backed by PostgreSQLProductRepository never expose staged external rows
        class _Mgr:
            def read_session(self):
                return Session(engine)

            def close_request_session(self, _err):
                pass

        mem = create_default_repositories()
        client = create_app(RepositoryContainer(PostgreSQLProductRepository(_Mgr()), mem.offers, mem.price_history)).test_client()
        self.assertEqual(client.get("/api/health").get_json()["total_products"], 126)
        self.assertEqual(len(client.get("/api/products").get_json()["products"]), 126)
        self.assertNotIn("TW-IN-LAP-38699774", client.get("/api/search?q=Victus").get_json())

        # Dependency-safe rollback deletes external rows cleanly while keeping all 126 demo rows intact
        with Session(engine) as s:
            plan = analyze_external_rollback(s, self.dry["candidates"])
            self.assertTrue(plan["can_rollback"])
            self.assertEqual(plan["eligible_deletions"]["product_variants"], 240)
            self.assertEqual(plan["eligible_deletions"]["quarantine_records"], 7)
        with Session(engine) as s, s.begin():
            rb = apply_external_rollback(s, self.dry["candidates"])
            self.assertEqual(rb["status"], "rolled_back")
        with Session(engine) as s:
            self.assertEqual(s.scalar(select(func.count(ProductVariant.id))), 126)
            self.assertEqual(s.scalar(select(func.count(ProductVariant.id)).where(ProductVariant.data_origin == "external")), 0)
            self.assertEqual(s.scalar(select(func.count(FieldProvenance.id))), 0)
            self.assertEqual(s.scalar(select(func.count(QuarantineRecord.id))), 0)
            self.assertEqual(
                s.scalar(select(func.count(IngestionRun.id)).where(IngestionRun.status == "rolled_back")),
                240,
            )

        # Re-staging the same package after rollback succeeds cleanly while retaining rolled_back audit rows
        with Session(engine) as s:
            prior_runs = {
                r.id: (r.run_key, r.finished_at)
                for r in s.scalars(select(IngestionRun).where(IngestionRun.status == "rolled_back")).all()
            }
        with Session(engine) as s, s.begin():
            restage = apply_catalogue(s, self.dry["candidates"], mode="stage")
        self.assertEqual(restage, {"mode": "stage", "inserted": 240, "updated": 0, "activated": 0, "unchanged": 0})
        with Session(engine) as s, s.begin():
            restage_idempotent = apply_catalogue(s, self.dry["candidates"], mode="stage")
        self.assertEqual(restage_idempotent, {"mode": "stage", "inserted": 0, "updated": 0, "activated": 0, "unchanged": 240})
        with Session(engine) as s:
            r2_runs = s.scalars(select(IngestionRun).where(IngestionRun.status != "rolled_back", IngestionRun.run_type == "catalog_sync")).all()
            self.assertEqual(len(r2_runs), 240)
            self.assertTrue(all(r.run_key.endswith(":r2") for r in r2_runs))
            for rid, (rkey, fin) in prior_runs.items():
                old_row = s.get(IngestionRun, rid)
                self.assertEqual((old_row.run_key, old_row.status, old_row.finished_at), (rkey, "rolled_back", fin))
            plan2 = analyze_external_rollback(s, self.dry["candidates"])
            self.assertEqual(set(plan2["target_run_ids"]), {r.id for r in r2_runs})
            self.assertFalse(set(plan2["target_run_ids"]) & set(prior_runs))
        with Session(engine) as s, s.begin():
            rb2 = apply_external_rollback(s, self.dry["candidates"])
            self.assertEqual(rb2["status"], "rolled_back")
        with Session(engine) as s:
            self.assertEqual(s.scalar(select(func.count(IngestionRun.id)).where(IngestionRun.status == "rolled_back")), 480)

        # Eligible candidate cannot activate on rolled-back history, and activates cleanly only after restage
        elig, = map_external(exact("step8e-restage-ok"), source=policy())
        with Session(engine) as s, s.begin():
            self.assertEqual(apply_catalogue(s, [elig], mode="stage")["inserted"], 1)
        with Session(engine) as s, s.begin():
            apply_external_rollback(s, [elig])
        with self.assertRaisesRegex(ExternalIngestionError, "latest stored review"):
            with Session(engine) as s, s.begin():
                apply_catalogue(s, [elig], mode="activate")
        with Session(engine) as s, s.begin():
            self.assertEqual(apply_catalogue(s, [elig], mode="stage")["inserted"], 1)
        with Session(engine) as s, s.begin():
            self.assertEqual(apply_catalogue(s, [elig], mode="activate")["activated"], 1)

    def test_preview_diagnostics_and_image_gates_preserved_in_integration_mode(self):
        self.assertEqual(self.repos.products.count(), 240)
        shure = self.repos.products.get_by_id("TW-IN-MIC-DC066F10")
        self.assertEqual(shure["image_attribution"]["license"], "CC BY-SA 4.0")
        self.assertEqual(sum(bool(p["image_attribution"]) for p in self.repos.products.list_all()), 1)

        # Gaming ₹70k & zero production recommendation invariants hold cleanly on integration package
        diag = recommend_diagnostic_products("laptops", {"usage": "gaming", "budget": 70000}, repositories=self.repos)
        self.assertEqual(diag["summary"]["indicative_spec_match_count"], 1)
        self.assertEqual(diag["diagnostic_recommendations"][0]["id"], "TW-IN-LAP-38699774")
        prod = recommend_products("laptops", {"usage": "gaming", "budget": 70000}, repositories=self.repos)
        self.assertEqual(prod["recommendations"], [])
