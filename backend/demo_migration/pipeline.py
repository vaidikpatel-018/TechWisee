"""
Transactional Demo Migration, Integrity Verification & Safe Rollback Engine (Step 4C).

Transaction boundaries:
- `dry_run`, `verify`, and `preview_rollback` run strictly inside `REPEATABLE READ` +
  `READ ONLY` snapshots and perform zero persistent database writes.
- `apply_demo_migration` executes all domain inserts inside a single atomic `READ COMMITTED`
  transaction protected by `pg_advisory_xact_lock`, verifying post-insertion integrity
  before commit. On any failure, all domain writes roll back atomically; if failure occurs
  after entering the domain transaction, a separate isolated audit transaction records
  `ingestion_runs.status = 'failed'` without touching domain tables.
- `rollback_demo_migration` requires explicit target database, seed identity, and
  confirmation using an explicitly authorized administrative/migrator connection.
"""

from contextlib import contextmanager
import copy
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Set, Tuple
import uuid

from sqlalchemy import create_engine, delete, func, select, text
from sqlalchemy.engine import Engine, URL
from sqlalchemy.orm import Session

from backend.db.config import (
    DatabaseConfig,
    DatabaseConfigurationError,
    _normalize_postgresql_url,
    ensure_dotenv_loaded,
    load_ingestion_database_url,
    load_migration_database_url,
    load_runtime_database_config,
    load_test_database_url,
)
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
from backend.db.session import create_readonly_engine
from backend.demo_migration.manifest import (
    DEMO_SEED_VERSION,
    DemoSourceManifest,
    build_demo_source_manifest,
    compute_product_ids_checksum,
)
from backend.demo_migration.mapper import (
    DemoMigrationValidationError,
    MappedDemoDataset,
    map_and_validate_manifest,
)
from backend.engine.budget_policy import resolve_effective_price
from backend.repositories import (
    PostgreSQLOfferRepository,
    PostgreSQLPriceHistoryRepository,
    PostgreSQLProductRepository,
    RepositoryContainer,
)

ensure_dotenv_loaded()

# Fixed deterministic 64-bit advisory lock ID for demo migration serialization
_DEMO_SEED_ADVISORY_LOCK_ID = 42026120401
_EXPECTED_ALEMBIC_REVISION = "0001_initial_postgresql_schema"
_EXPECTED_APP_TABLES = frozenset({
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
})


class DemoMigrationError(RuntimeError):
    """Base error for Step 4C demo migration, verification, and rollback."""


class DemoMigrationSafetyError(DemoMigrationError):
    """Raised when target database identity, schema revision, or confirmation checks fail."""


class ChecksumMismatchError(DemoMigrationError):
    """Raised when an existing seed run has a different source manifest checksum."""


class ExternalDataConflictError(DemoMigrationError):
    """Raised when demo seeding encounters pre-existing external or verified records."""


class SeedConflictError(DemoMigrationError):
    """Raised when conflicting active seed runs or modified demo records exist."""


class ConcurrentSeedLockError(DemoMigrationError):
    """Raised when non-blocking advisory lock acquisition detects an active concurrent seed."""


class IntegrityVerificationError(DemoMigrationError):
    """Raised when post-migration or read-only verification detects discrepancies."""


class RollbackRefusedError(DemoMigrationError):
    """Raised when rollback ownership, safety, or external dependency checks fail."""


def resolve_migration_target_url(
    *,
    role_mode: str,
    database_url: Optional[str | URL] = None,
    database_url_env: Optional[str] = None,
    environ: Optional[Dict[str, str]] = None,
) -> URL:
    """
    Resolve explicit PostgreSQL URL for a specific migration/verification role:
    - `read`: `TECHWISEE_DATABASE_URL` (least-privilege `techwisee_app_ro`)
    - `ingest`: `TECHWISEE_INGESTION_DATABASE_URL` (`techwisee_ingest`, no DELETE)
    - `admin`: `TECHWISEE_MIGRATION_DATABASE_URL` (`techwisee_migrator`, controlled rollback)
    """
    if database_url is not None:
        if isinstance(database_url, URL):
            return _normalize_postgresql_url(
                database_url.render_as_string(hide_password=False), label="database_url"
            )
        return _normalize_postgresql_url(database_url, label="database_url")

    if database_url_env:
        env_key = database_url_env.strip()
        if env_key == "TECHWISEE_TEST_DATABASE_URL":
            url = load_test_database_url(environ)
            if url is None:
                raise DatabaseConfigurationError("TECHWISEE_TEST_DATABASE_URL is not configured.")
            return url
        if env_key == "TECHWISEE_MIGRATION_DATABASE_URL":
            return load_migration_database_url(environ)
        if env_key == "TECHWISEE_INGESTION_DATABASE_URL":
            return load_ingestion_database_url(environ)
        if env_key == "TECHWISEE_DATABASE_URL":
            return load_runtime_database_config(environ).url
        raise DatabaseConfigurationError(f"Unsupported database URL environment key: {env_key!r}.")

    if role_mode == "read":
        return load_runtime_database_config(environ).url
    if role_mode == "ingest":
        return load_ingestion_database_url(environ)
    if role_mode == "admin":
        return load_migration_database_url(environ)
    raise ValueError(f"Unsupported role_mode: {role_mode!r}.")


@contextmanager
def _managed_engine(
    url: URL,
    *,
    readonly: bool = False,
    statement_timeout_ms: int = 15000,
) -> Iterator[Engine]:
    if readonly:
        eng = create_readonly_engine(
            DatabaseConfig(url=url, pool_size=2, max_overflow=2, statement_timeout_ms=statement_timeout_ms)
        )
    else:
        eng = create_engine(
            url,
            pool_pre_ping=True,
            pool_size=2,
            max_overflow=2,
            connect_args={"options": f"-c statement_timeout={statement_timeout_ms}"},
            future=True,
        )
    try:
        yield eng
    finally:
        eng.dispose()


def _validate_target_and_schema(
    session: Session,
    *,
    expected_target_db: Optional[str],
    require_target_db: bool,
) -> Dict[str, Any]:
    if require_target_db and (not expected_target_db or not expected_target_db.strip()):
        raise DemoMigrationSafetyError(
            "An explicit --target-db name is required before executing mutating or destructive operations."
        )

    actual_db = str(session.execute(text("SELECT current_database()")).scalar_one())
    actual_user = str(session.execute(text("SELECT current_user")).scalar_one())

    if expected_target_db and actual_db != expected_target_db.strip():
        raise DemoMigrationSafetyError(
            f"Target database mismatch: expected {expected_target_db!r}, connected to {actual_db!r}."
        )

    present_tables = {
        row[0]
        for row in session.execute(
            text(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
            )
        ).all()
    }
    missing_tables = sorted(_EXPECTED_APP_TABLES - present_tables)
    if missing_tables:
        raise DemoMigrationSafetyError(
            f"Database {actual_db!r} is missing migrated schema tables: {missing_tables}."
        )

    alembic_rev: Optional[str] = None
    can_read_alembic = bool(
        session.execute(
            text(
                "SELECT CASE WHEN to_regclass('public.alembic_version') IS NULL "
                "THEN false ELSE has_table_privilege(current_user, 'public.alembic_version', 'SELECT') END"
            )
        ).scalar_one()
    )
    if can_read_alembic:
        revs = [r[0] for r in session.execute(text("SELECT version_num FROM alembic_version")).all()]
        if revs != [_EXPECTED_ALEMBIC_REVISION]:
            raise DemoMigrationSafetyError(
                f"Unexpected Alembic revision in {actual_db!r}: {revs!r} "
                f"(expected [{_EXPECTED_ALEMBIC_REVISION!r}])."
            )
        alembic_rev = revs[0]

    return {
        "database": actual_db,
        "role": actual_user,
        "alembic_revision": alembic_rev,
    }


def _find_demo_source(session: Session, source_key: str) -> Optional[DataSource]:
    return session.execute(
        select(DataSource).where(DataSource.source_key == source_key)
    ).scalar_one_or_none()


def _find_active_seed_runs(session: Session, source_id: int) -> List[IngestionRun]:
    return list(
        session.execute(
            select(IngestionRun)
            .where(
                IngestionRun.source_id == source_id,
                IngestionRun.run_type == "demo_seed",
                IngestionRun.status.in_(("running", "completed", "completed_with_warnings")),
            )
            .order_by(IngestionRun.id.asc())
        )
        .scalars()
        .all()
    )


def _next_run_key(session: Session, seed_version: str, manifest_sha: str) -> str:
    prefix = f"demo-seed:{seed_version}:{manifest_sha[:12]}"
    existing_count = int(
        session.execute(
            select(func.count(IngestionRun.id)).where(
                IngestionRun.run_key.like(f"{prefix}:%")
            )
        ).scalar_one()
        or 0
    )
    return f"{prefix}:{existing_count + 1}"


def _retailer_identity_conflicts(retailer: Retailer, spec: Dict[str, Any]) -> bool:
    # Shared retailer domains and integration settings may be enriched independently.
    return any(
        getattr(retailer, field) != spec[field]
        for field in ("slug", "display_name", "country_code", "default_currency")
    )


def _analyze_seed_state(
    session: Session,
    manifest: DemoSourceManifest,
    mapped: MappedDemoDataset,
) -> Dict[str, Any]:
    """
    Shared inspection logic used identically by `dry_run` (read-only) and `apply` (locked).
    Returns planned inserts, reused references, existing owned rows, and any conflicts.
    """
    conflicts: List[Dict[str, Any]] = []
    source = _find_demo_source(session, manifest.source_key)
    existing_matching_run: Optional[IngestionRun] = None

    if source is not None:
        if source.source_kind != "demo_seed" or source.default_data_origin != "demo":
            conflicts.append(
                {
                    "kind": "external_conflict",
                    "table": "data_sources",
                    "key": manifest.source_key,
                    "reason": "Source key exists with non-demo metadata.",
                }
            )
        else:
            active_runs = _find_active_seed_runs(session, source.id)
            for run in active_runs:
                if run.status == "running":
                    conflicts.append(
                        {
                            "kind": "seed_conflict",
                            "table": "ingestion_runs",
                            "key": run.run_key,
                            "reason": "An active 'running' demo_seed ingestion run exists.",
                        }
                    )
                    continue
                run_seed_ver = (run.summary_json or {}).get("seed_version")
                if run_seed_ver == manifest.seed_version:
                    if run.source_checksum_sha256 != manifest.manifest_checksum_sha256:
                        conflicts.append(
                            {
                                "kind": "checksum_mismatch",
                                "table": "ingestion_runs",
                                "key": run.run_key,
                                "existing_checksum": run.source_checksum_sha256,
                                "incoming_checksum": manifest.manifest_checksum_sha256,
                                "reason": (
                                    f"Existing active seed {manifest.seed_version!r} has checksum "
                                    f"{run.source_checksum_sha256}, refusing silent overwrite for "
                                    f"changed checksum {manifest.manifest_checksum_sha256}."
                                ),
                            }
                        )
                    elif existing_matching_run is None:
                        existing_matching_run = run
                    else:
                        conflicts.append({
                            "kind": "seed_conflict",
                            "table": "ingestion_runs",
                            "key": run.run_key,
                            "reason": "Multiple completed runs match the active demo seed.",
                        })
                else:
                    conflicts.append(
                        {
                            "kind": "seed_version_conflict",
                            "table": "ingestion_runs",
                            "key": run.run_key,
                            "existing_seed_version": run_seed_ver,
                            "reason": (
                                f"Active seed version {run_seed_ver!r} exists; explicitly roll back "
                                f"before applying {manifest.seed_version!r}."
                            ),
                        }
                    )

    # Shared reference inspections
    existing_cats = {
        c.id: c
        for c in session.execute(select(Category)).scalars().all()
    }
    cat_inserts = 0
    cat_reused = 0
    for c_spec in mapped.categories:
        ec = existing_cats.get(c_spec["id"])
        if ec is None:
            if any(x.slug == c_spec["slug"] or x.display_order == c_spec["display_order"] for x in existing_cats.values()):
                conflicts.append(
                    {
                        "kind": "reference_conflict",
                        "table": "categories",
                        "key": c_spec["id"],
                        "reason": "Category slug or display_order already claimed by another category.",
                    }
                )
            else:
                cat_inserts += 1
        else:
            if (
                ec.name != c_spec["name"]
                or ec.slug != c_spec["slug"]
                or ec.display_order != c_spec["display_order"]
            ):
                conflicts.append(
                    {
                        "kind": "reference_conflict",
                        "table": "categories",
                        "key": c_spec["id"],
                        "reason": "Existing category metadata differs from demo registry.",
                    }
                )
            else:
                cat_reused += 1

    existing_brands = session.execute(select(Brand)).scalars().all()
    brand_by_norm = {b.canonical_name.strip().lower(): b for b in existing_brands}
    brand_by_slug = {b.slug: b for b in existing_brands}
    brand_inserts = 0
    brand_reused = 0
    for b_spec in mapped.brands:
        eb = brand_by_norm.get(b_spec["canonical_name"].strip().lower())
        if eb is None:
            if b_spec["slug"] in brand_by_slug:
                conflicts.append(
                    {
                        "kind": "reference_conflict",
                        "table": "brands",
                        "key": b_spec["canonical_name"],
                        "reason": f"Brand slug {b_spec['slug']!r} already claimed by a different brand.",
                    }
                )
            else:
                brand_inserts += 1
        else:
            if eb.canonical_name != b_spec["canonical_name"]:
                conflicts.append(
                    {
                        "kind": "reference_conflict",
                        "table": "brands",
                        "key": b_spec["canonical_name"],
                        "reason": f"Existing brand {eb.canonical_name!r} casing conflicts with {b_spec['canonical_name']!r}.",
                    }
                )
            else:
                brand_reused += 1

    existing_retailers = session.execute(select(Retailer)).scalars().all()
    ret_by_name = {r.display_name: r for r in existing_retailers}
    ret_by_slug = {r.slug: r for r in existing_retailers}
    ret_inserts = 0
    ret_reused = 0
    for r_spec in mapped.retailers:
        er = ret_by_name.get(r_spec["display_name"]) or ret_by_slug.get(r_spec["slug"])
        if er is None:
            ret_inserts += 1
        else:
            if _retailer_identity_conflicts(er, r_spec):
                conflicts.append(
                    {
                        "kind": "reference_conflict",
                        "table": "retailers",
                        "key": r_spec["display_name"],
                        "reason": "Existing retailer conflicts with demo retailer definition.",
                    }
                )
            else:
                ret_reused += 1

    existing_families = {f.id: f for f in session.execute(select(ProductFamily)).scalars().all()}
    fam_inserts = 0
    fam_reused = 0
    for f_spec in mapped.product_families:
        ef = existing_families.get(f_spec["id"])
        if ef is None:
            fam_inserts += 1
        else:
            eb = brand_by_norm.get(f_spec["brand_name"].strip().lower())
            if (
                ef.category_id != f_spec["category_id"]
                or eb is None
                or ef.brand_id != eb.id
                or ef.family_name != f_spec["family_name"]
            ):
                conflicts.append(
                    {
                        "kind": "reference_conflict",
                        "table": "product_families",
                        "key": f_spec["id"],
                        "reason": "Existing product_family differs from demo mapping.",
                    }
                )
            else:
                fam_reused += 1

    # Domain records inspection
    demo_pids = [v["id"] for v in mapped.product_variants]
    existing_variants = {
        v.id: v
        for v in session.execute(
            select(ProductVariant).where(
                (ProductVariant.id.in_(demo_pids))
                | (ProductVariant.catalog_position.in_(list(range(len(demo_pids)))))
            )
        )
        .scalars()
        .all()
    }

    owned_run_id = existing_matching_run.id if existing_matching_run is not None else None
    variant_inserts = 0
    variant_existing_owned = 0
    for v_spec in mapped.product_variants:
        ev = existing_variants.get(v_spec["id"])
        pos_clash = next(
            (
                x
                for x in existing_variants.values()
                if x.catalog_position == v_spec["catalog_position"] and x.id != v_spec["id"]
            ),
            None,
        )
        if pos_clash is not None:
            conflicts.append(
                {
                    "kind": "external_conflict" if not pos_clash.is_demo else "seed_conflict",
                    "table": "product_variants",
                    "key": v_spec["id"],
                    "reason": (
                        f"catalog_position={v_spec['catalog_position']} already occupied by "
                        f"{pos_clash.id!r} (is_demo={pos_clash.is_demo})."
                    ),
                }
            )
            continue

        if ev is None:
            if owned_run_id is not None:
                conflicts.append(
                    {
                        "kind": "seed_conflict",
                        "table": "product_variants",
                        "key": v_spec["id"],
                        "reason": "Active seed run exists, but expected demo product variant is missing.",
                    }
                )
            else:
                variant_inserts += 1
        else:
            if (
                not ev.is_demo
                or ev.data_origin != "demo"
                or ev.spec_verification != "unverified"
                or owned_run_id is None
                or ev.created_by_run_id != owned_run_id
                or ev.last_ingestion_run_id != owned_run_id
            ):
                conflicts.append(
                    {
                        "kind": "external_conflict" if (not ev.is_demo or ev.data_origin != "demo") else "seed_conflict",
                        "table": "product_variants",
                        "key": v_spec["id"],
                        "reason": (
                            f"Product variant {v_spec['id']!r} already exists "
                            f"(is_demo={ev.is_demo}, data_origin={ev.data_origin!r}, "
                            f"created_by_run_id={ev.created_by_run_id}, last_ingestion_run_id={ev.last_ingestion_run_id})."
                        ),
                    }
                )
            else:
                variant_existing_owned += 1

    # Detect listing and quarantine key collisions, including rows outside the demo source.
    q_dedup_keys = [q["conflict_dedup_key"] for q in mapped.quarantine_records]
    existing_q_conflicts = session.execute(
        select(QuarantineRecord).where(QuarantineRecord.conflict_dedup_key.in_(q_dedup_keys))
    ).scalars().all()
    for eq in existing_q_conflicts:
        if owned_run_id is None or eq.created_by_run_id != owned_run_id or eq.data_origin != "demo":
            conflicts.append(
                {
                    "kind": "external_conflict" if eq.data_origin != "demo" else "seed_conflict",
                    "table": "quarantine_records",
                    "key": eq.conflict_dedup_key,
                    "reason": "Quarantine dedup key already exists outside active matching seed run.",
                }
            )

    listing_ids = [o["retailer_listing_id"] for o in mapped.retailer_offers]
    existing_offers = session.execute(
        select(RetailerOffer).where(RetailerOffer.retailer_listing_id.in_(listing_ids))
    ).scalars().all()
    for eo in existing_offers:
        if owned_run_id is None or eo.created_by_run_id != owned_run_id or not eo.is_demo:
            conflicts.append(
                {
                    "kind": "external_conflict" if not eo.is_demo else "seed_conflict",
                    "table": "retailer_offers",
                    "key": eo.retailer_listing_id,
                    "reason": "Demo listing identifier already exists outside active matching seed run.",
                }
            )

    # Count expected rows for an existing seed, then compare their payload and lineage.
    if owned_run_id is not None:
        eval_existing = int(
            session.execute(
                select(func.count(ProductEvaluation.id)).where(ProductEvaluation.created_by_run_id == owned_run_id)
            ).scalar_one() or 0
        )
        obs_existing = int(
            session.execute(
                select(func.count(PriceObservation.id)).where(PriceObservation.created_by_run_id == owned_run_id)
            ).scalar_one() or 0
        )
        prov_existing = int(
            session.execute(
                select(func.count(FieldProvenance.id)).where(FieldProvenance.created_by_run_id == owned_run_id)
            ).scalar_one() or 0
        )
        offer_existing = len(existing_offers)
        q_existing = len(existing_q_conflicts)
        if eval_existing != len(mapped.product_evaluations):
            conflicts.append({"kind": "seed_conflict", "table": "product_evaluations", "key": "count", "reason": f"Expected {len(mapped.product_evaluations)} evaluations, found {eval_existing}."})
        if offer_existing != len(mapped.retailer_offers):
            conflicts.append({"kind": "seed_conflict", "table": "retailer_offers", "key": "count", "reason": f"Expected {len(mapped.retailer_offers)} offers, found {offer_existing}."})
        if obs_existing != len(mapped.price_observations):
            conflicts.append({"kind": "seed_conflict", "table": "price_observations", "key": "count", "reason": f"Expected {len(mapped.price_observations)} observations, found {obs_existing}."})
        if q_existing != len(mapped.quarantine_records):
            conflicts.append({"kind": "seed_conflict", "table": "quarantine_records", "key": "count", "reason": f"Expected {len(mapped.quarantine_records)} quarantine_records, found {q_existing}."})
        if prov_existing != len(mapped.field_provenance):
            conflicts.append({"kind": "seed_conflict", "table": "field_provenance", "key": "count", "reason": f"Expected {len(mapped.field_provenance)} provenance rows, found {prov_existing}."})
        expected_inserts = {
            "data_sources": 0,
            "ingestion_runs": 0,
            "categories": 0,
            "brands": 0,
            "retailers": 0,
            "product_families": 0,
            "product_variants": 0,
            "product_evaluations": 0,
            "quarantine_records": 0,
            "retailer_offers": 0,
            "price_observations": 0,
            "field_provenance": 0,
        }
        existing_owned_counts = {
            "product_variants": variant_existing_owned,
            "product_evaluations": eval_existing,
            "quarantine_records": q_existing,
            "retailer_offers": offer_existing,
            "price_observations": obs_existing,
            "field_provenance": prov_existing,
        }
        if not conflicts:
            report = _compare_migrated_state(session, manifest, mapped)
            for issue_type in ("missing", "extra", "changed", "conflicting"):
                for issue in report[issue_type]:
                    fields = issue.get("fields")
                    conflicts.append({
                        **issue,
                        "kind": "seed_conflict",
                        "reason": issue.get("reason") or (
                            f"Seed-owned fields differ: {', '.join(fields)}."
                            if fields else f"Seed integrity check failed ({issue_type})."
                        ),
                    })
            if not report["ok"] and not conflicts:
                conflicts.append({
                    "kind": "seed_conflict",
                    "table": "product_variants",
                    "key": "product_ids_sha256",
                    "reason": "Seed product ID checksum differs from the manifest.",
                })
    else:
        expected_inserts = {
            "data_sources": 1 if source is None else 0,
            "ingestion_runs": 1,
            "categories": cat_inserts,
            "brands": brand_inserts,
            "retailers": ret_inserts,
            "product_families": fam_inserts,
            "product_variants": variant_inserts,
            "product_evaluations": len(mapped.product_evaluations),
            "quarantine_records": len(mapped.quarantine_records),
            "retailer_offers": len(mapped.retailer_offers),
            "price_observations": len(mapped.price_observations),
            "field_provenance": len(mapped.field_provenance),
        }
        existing_owned_counts = {
            "product_variants": 0,
            "product_evaluations": 0,
            "quarantine_records": 0,
            "retailer_offers": 0,
            "price_observations": 0,
            "field_provenance": 0,
        }

    status = (
        "blocked_by_conflicts"
        if conflicts
        else ("already_seeded" if existing_matching_run is not None else "ready_to_apply")
    )
    return {
        "status": status,
        "existing_matching_run_id": owned_run_id,
        "existing_matching_run_key": existing_matching_run.run_key if existing_matching_run else None,
        "expected_inserts": expected_inserts,
        "existing_reused_references": {
            "data_sources": 1 if source is not None else 0,
            "categories": cat_reused,
            "brands": brand_reused,
            "retailers": ret_reused,
            "product_families": fam_reused,
        },
        "existing_seed_owned": existing_owned_counts,
        "conflicts": conflicts,
    }


def _raise_for_conflicts(conflicts: List[Dict[str, Any]]) -> None:
    if not conflicts:
        return
    kinds = {c["kind"] for c in conflicts}
    summary = "; ".join(f"{c['table']}[{c['key']}]: {c['reason']}" for c in conflicts[:5])
    if "checksum_mismatch" in kinds:
        raise ChecksumMismatchError(summary)
    if "external_conflict" in kinds or "reference_conflict" in kinds:
        raise ExternalDataConflictError(summary)
    raise SeedConflictError(summary)


def _seed_field_changes(
    row: Any, spec: Dict[str, Any], *, resolved_fields: Tuple[str, ...] = (), **column_values: Any
) -> List[str]:
    # Compare mapped columns and resolved foreign keys, excluding database-generated values.
    expected = {key: value for key, value in spec.items() if key not in resolved_fields}
    expected.update(column_values)
    return [key for key, value in expected.items() if getattr(row, key) != value]


def _seed_child_rows(session: Session, model: Any, source_id: int, run: Optional[IngestionRun]) -> List[Any]:
    # Include rows still linked to this run even if their source was changed.
    scope = model.source_id == source_id
    if run is not None:
        scope = scope | (model.created_by_run_id == run.id) | (model.ingestion_run_id == run.id)
    return list(session.execute(select(model).where(scope)).scalars().all())


def _index_seed_children(rows, key, table, extra):
    indexed = {}
    for row in rows:
        row_key = key(row)
        if row_key in indexed:
            extra.append({"table": table, "key": str(row_key), "reason": "Duplicate seed record key."})
        indexed[row_key] = row
    return indexed


def _compare_migrated_state(
    session: Session,
    manifest: DemoSourceManifest,
    mapped: MappedDemoDataset,
    *,
    expected_run_id: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Compare live PostgreSQL records against `manifest` and `mapped` (read-only).
    Returns detailed missing/extra/changed/conflicting diagnostics and repository isolation checks.
    """
    missing: List[Dict[str, Any]] = []
    extra: List[Dict[str, Any]] = []
    changed: List[Dict[str, Any]] = []
    conflicting: List[Dict[str, Any]] = []

    source = _find_demo_source(session, manifest.source_key)
    if source is None:
        missing.append({"table": "data_sources", "key": manifest.source_key})
        return {
            "ok": False,
            "missing": missing,
            "extra": extra,
            "changed": changed,
            "conflicting": conflicting,
            "counts": {},
            "product_ids_sha256": None,
            "product_ids_sha256_ok": False,
            "quarantine_isolation_ok": False,
            "repo_eval_roundtrip_ok": False,
        }
    if source.source_kind != "demo_seed" or source.default_data_origin != "demo":
        conflicting.append({"table": "data_sources", "key": manifest.source_key, "reason": "Source is not a demo seed."})

    run: Optional[IngestionRun] = None
    if expected_run_id is not None:
        run = session.execute(select(IngestionRun).where(IngestionRun.id == expected_run_id)).scalar_one_or_none()
    else:
        matching_runs = [
            candidate for candidate in _find_active_seed_runs(session, source.id)
            if (candidate.summary_json or {}).get("seed_version") == manifest.seed_version
        ]
        if matching_runs:
            run = matching_runs[0]
        if len(matching_runs) > 1:
            conflicting.append({
                "table": "ingestion_runs",
                "key": manifest.seed_version,
                "reason": "Multiple active runs match the demo seed.",
            })

    if run is None:
        missing.append({"table": "ingestion_runs", "key": manifest.seed_version})
    else:
        if run.source_checksum_sha256 != manifest.manifest_checksum_sha256:
            changed.append(
                {
                    "table": "ingestion_runs",
                    "key": run.run_key,
                    "field": "source_checksum_sha256",
                    "expected": manifest.manifest_checksum_sha256,
                    "actual": run.source_checksum_sha256,
                }
            )
        expected_statuses = ("completed", "completed_with_warnings") if expected_run_id is None else ("running",)
        for field, actual, expected in (
            ("source_id", run.source_id, source.id),
            ("run_type", run.run_type, "demo_seed"),
            ("seed_version", (run.summary_json or {}).get("seed_version"), manifest.seed_version),
        ):
            if actual != expected:
                conflicting.append({"table": "ingestion_runs", "key": run.run_key, "field": field, "actual": actual})
        if run.status not in expected_statuses:
            conflicting.append({"table": "ingestion_runs", "key": run.run_key, "field": "status", "actual": run.status})

    child_lineage = {"source_id": source.id}
    if run is not None:
        child_lineage.update(created_by_run_id=run.id, ingestion_run_id=run.id)

    # Categories
    db_cats = {c.id: c for c in session.execute(select(Category)).scalars().all()}
    for c_spec in mapped.categories:
        dc = db_cats.get(c_spec["id"])
        if dc is None:
            missing.append({"table": "categories", "key": c_spec["id"]})
        elif (
            dc.name != c_spec["name"]
            or dc.display_order != c_spec["display_order"]
            or dc.active_schema_version != c_spec["active_schema_version"]
            or bool(dc.detailed_normalization) != bool(c_spec["detailed_normalization"])
        ):
            changed.append({"table": "categories", "key": c_spec["id"]})

    # Brands
    db_brands = {b.canonical_name: b for b in session.execute(select(Brand)).scalars().all()}
    for b_spec in mapped.brands:
        if b_spec["canonical_name"] not in db_brands:
            missing.append({"table": "brands", "key": b_spec["canonical_name"]})

    # Verify retailer identity without treating shared metadata enrichment as seed drift.
    db_retailers = {r.display_name: r for r in session.execute(select(Retailer)).scalars().all()}
    retailers_by_slug = {r.slug: r for r in db_retailers.values()}
    for r_spec in mapped.retailers:
        dr = db_retailers.get(r_spec["display_name"]) or retailers_by_slug.get(r_spec["slug"])
        if dr is None:
            missing.append({"table": "retailers", "key": r_spec["display_name"]})
        elif _retailer_identity_conflicts(dr, r_spec):
            changed.append({"table": "retailers", "key": r_spec["display_name"]})

    # Check source variants and rows whose ownership still points at the seed run.
    variant_scope = ProductVariant.primary_source_id == source.id
    variant_lineage = {"primary_source_id": source.id}
    if run is not None:
        variant_scope = (
            variant_scope | (ProductVariant.created_by_run_id == run.id) | (ProductVariant.last_ingestion_run_id == run.id)
        )
        variant_lineage.update(created_by_run_id=run.id, last_ingestion_run_id=run.id)
    demo_variants = session.execute(
        select(ProductVariant)
        .where(variant_scope)
        .order_by(ProductVariant.catalog_position.asc().nullslast(), ProductVariant.id.asc())
    ).scalars().all()
    db_var_by_id = {v.id: v for v in demo_variants}
    expected_var_by_id = {v["id"]: v for v in mapped.product_variants}

    for pid in expected_var_by_id:
        if pid not in db_var_by_id:
            missing.append({"table": "product_variants", "key": pid})
    for pid in db_var_by_id:
        if pid not in expected_var_by_id:
            extra.append({"table": "product_variants", "key": pid})

    for v in demo_variants:
        exp = expected_var_by_id.get(v.id)
        if exp is None:
            continue
        brand = db_brands.get(exp["brand_name"])
        mismatches = _seed_field_changes(
            v, exp, resolved_fields=("brand_name",), brand_id=brand.id if brand else None, **variant_lineage
        )
        if mismatches:
            changed.append({"table": "product_variants", "key": v.id, "fields": mismatches})

    actual_pid_sha = compute_product_ids_checksum([{"id": v.id} for v in demo_variants])
    pid_sha_ok = actual_pid_sha == manifest.product_ids_sha256

    # Evaluations
    db_evals = _seed_child_rows(session, ProductEvaluation, source.id, run)
    eval_by_key = _index_seed_children(
        db_evals, lambda e: (e.variant_id, e.metric_key, e.scoring_version), "product_evaluations", extra
    )
    exp_eval_by_key = {(e["variant_id"], e["metric_key"], e["scoring_version"]): e for e in mapped.product_evaluations}
    for k in exp_eval_by_key:
        if k not in eval_by_key:
            missing.append({"table": "product_evaluations", "key": f"{k[0]}.{k[1]}"})
    for k in eval_by_key:
        if k not in exp_eval_by_key:
            extra.append({"table": "product_evaluations", "key": f"{k[0]}.{k[1]}"})
    for k, exp in exp_eval_by_key.items():
        de = eval_by_key.get(k)
        if de is None:
            continue
        mismatches = _seed_field_changes(de, exp, **child_lineage)
        if mismatches:
            changed.append({"table": "product_evaluations", "key": f"{k[0]}.{k[1]}", "fields": mismatches})

    # Quarantine records
    db_quars = _seed_child_rows(session, QuarantineRecord, source.id, run)
    q_by_key = _index_seed_children(db_quars, lambda q: q.conflict_dedup_key, "quarantine_records", extra)
    exp_q_by_key = {q["conflict_dedup_key"]: q for q in mapped.quarantine_records}
    for k in exp_q_by_key:
        if k not in q_by_key:
            missing.append({"table": "quarantine_records", "key": k})
    for k in q_by_key:
        if k not in exp_q_by_key:
            extra.append({"table": "quarantine_records", "key": k})
    for k, exp in exp_q_by_key.items():
        dq = q_by_key.get(k)
        if dq is None:
            continue
        brand = db_brands.get(exp["brand_name"])
        retailer = db_retailers.get(exp["retailer_name"])
        mismatches = _seed_field_changes(
            dq, exp, resolved_fields=("brand_name", "retailer_name"),
            brand_id=brand.id if brand else None, retailer_id=retailer.id if retailer else None,
            resolved_at=None, resolved_by=None, resolution_notes=None, **child_lineage,
        )
        if mismatches:
            changed.append({"table": "quarantine_records", "key": k, "fields": mismatches})

    # Retailer offers
    db_offers = _seed_child_rows(session, RetailerOffer, source.id, run)
    off_by_key = _index_seed_children(db_offers, lambda o: o.retailer_listing_id, "retailer_offers", extra)
    exp_off_by_key = {o["retailer_listing_id"]: o for o in mapped.retailer_offers}
    for k in exp_off_by_key:
        if k not in off_by_key:
            missing.append({"table": "retailer_offers", "key": k})
    for k in off_by_key:
        if k not in exp_off_by_key:
            extra.append({"table": "retailer_offers", "key": k})
    for k, exp in exp_off_by_key.items():
        do = off_by_key.get(k)
        if do is None:
            continue
        retailer = db_retailers.get(exp["retailer_name"])
        quarantine = q_by_key.get(exp["quarantine_dedup_key"])
        mismatches = _seed_field_changes(
            do, exp, resolved_fields=("retailer_name", "quarantine_dedup_key"),
            retailer_id=retailer.id if retailer else None, quarantine_record_id=quarantine.id if quarantine else None,
            **child_lineage,
        )
        if mismatches:
            changed.append({"table": "retailer_offers", "key": k, "fields": mismatches})

    # Price observations
    db_obs = _seed_child_rows(session, PriceObservation, source.id, run)
    obs_by_key = _index_seed_children(
        db_obs, lambda o: (o.variant_id, o.observed_date, o.is_quarantined), "price_observations", extra
    )
    exp_obs_by_key = {
        (o["variant_id"], o["observed_date"], o["is_quarantined"]): o
        for o in mapped.price_observations
    }
    for k in exp_obs_by_key:
        if k not in obs_by_key:
            missing.append({"table": "price_observations", "key": f"{k[0]}@{k[1].isoformat()}"})
    for k in obs_by_key:
        if k not in exp_obs_by_key:
            extra.append({"table": "price_observations", "key": f"{k[0]}@{k[1].isoformat()}"})
    for k, exp in exp_obs_by_key.items():
        d_obs = obs_by_key.get(k)
        if d_obs is None:
            continue
        quarantine = q_by_key.get(exp["quarantine_dedup_key"])
        mismatches = _seed_field_changes(
            d_obs, exp, resolved_fields=("quarantine_dedup_key",),
            quarantine_record_id=quarantine.id if quarantine else None, **child_lineage,
        )
        if mismatches:
            changed.append({"table": "price_observations", "key": f"{k[0]}@{k[1].isoformat()}", "fields": mismatches})

    # Field provenance
    db_prov = _seed_child_rows(session, FieldProvenance, source.id, run)
    prov_by_key = _index_seed_children(
        db_prov, lambda fp: (fp.variant_id, fp.field_group, fp.field_key), "field_provenance", extra
    )
    exp_prov_by_key = {(fp["variant_id"], fp["field_group"], fp["field_key"]): fp for fp in mapped.field_provenance}
    for k in exp_prov_by_key:
        if k not in prov_by_key:
            missing.append({"table": "field_provenance", "key": f"{k[0]}.{k[1]}.{k[2]}"})
    for k in prov_by_key:
        if k not in exp_prov_by_key:
            extra.append({"table": "field_provenance", "key": f"{k[0]}.{k[1]}.{k[2]}"})
    for k, exp in exp_prov_by_key.items():
        dfp = prov_by_key.get(k)
        if dfp is None:
            continue
        mismatches = _seed_field_changes(dfp, exp, superseded_at=None, superseded_by_id=None, **child_lineage)
        if mismatches:
            changed.append({"table": "field_provenance", "key": f"{k[0]}.{k[1]}.{k[2]}", "fields": mismatches})

    # Repository quarantine isolation & evaluation round-trip check
    class _FixedSessionMgr:
        @contextmanager
        def read_session(self):
            yield session

    repos = RepositoryContainer(
        products=PostgreSQLProductRepository(_FixedSessionMgr()),  # type: ignore[arg-type]
        offers=PostgreSQLOfferRepository(_FixedSessionMgr()),  # type: ignore[arg-type]
        price_history=PostgreSQLPriceHistoryRepository(_FixedSessionMgr()),  # type: ignore[arg-type]
    )

    quarantine_isolation_ok = True
    for q_pid in manifest.quarantined_offers:
        if repos.offers.get_variant_offers(q_pid, include_quarantined=False) is not None:
            quarantine_isolation_ok = False
            conflicting.append({"table": "retailer_offers", "key": q_pid, "reason": "Quarantined offer leaked into active offers."})
        if repos.offers.get_quarantined_entry(q_pid) is None:
            quarantine_isolation_ok = False
            missing.append({"table": "quarantine_records", "key": q_pid, "reason": "Quarantined offer entry missing from repo."})

    for qh_pid in manifest.quarantined_history:
        if repos.price_history.get_history(qh_pid, include_quarantined=False) != []:
            quarantine_isolation_ok = False
            conflicting.append({"table": "price_observations", "key": qh_pid, "reason": "Quarantined history leaked into active history."})
        if repos.price_history.get_quarantined_history(qh_pid) is None:
            quarantine_isolation_ok = False
            missing.append({"table": "quarantine_records", "key": qh_pid, "reason": "Quarantined history missing from repo."})

    # Verify demo offers never override reference pricing in effective price resolution
    repo_eval_roundtrip_ok = True
    if "lap-air-m3-13" in expected_var_by_id:
        sample_air = repos.products.get_by_id("lap-air-m3-13")
        if sample_air is None:
            repo_eval_roundtrip_ok = False
        else:
            price_res = resolve_effective_price(sample_air, offer_repo=repos.offers)
            if price_res["price_source"] != "reference_price" or price_res["is_verified_offer"] is not False or price_res["effective_price"] != 134900.0:
                repo_eval_roundtrip_ok = False
                conflicting.append({"table": "retailer_offers", "key": "lap-air-m3-13", "reason": f"Effective price overridden unexpectedly: {price_res!r}"})

    # Verify wired headphone evaluation & sentinel removal round-trip
    if "hp-ath-m50x" in expected_var_by_id:
        sample_wired = repos.products.get_by_id("hp-ath-m50x")
        if sample_wired is None:
            repo_eval_roundtrip_ok = False
        else:
            if (
                sample_wired["evaluations"]["scores"].get("mic_score") is not None
                or sample_wired["specs"].get("battery_hours") is not None
                or sample_wired["specs"].get("mic_score") is not None
            ):
                repo_eval_roundtrip_ok = False
                conflicting.append({"table": "product_variants", "key": "hp-ath-m50x", "reason": "Sentinel leaked on read-back."})

    counts = {
        "categories": len(db_cats),
        "brands": len(db_brands),
        "retailers": len(db_retailers),
        "product_families": int(session.execute(select(func.count(ProductFamily.id))).scalar_one() or 0),
        "product_variants": len(demo_variants),
        "product_evaluations": len(db_evals),
        "product_evaluations_present": sum(1 for e in db_evals if e.metric_status == "present"),
        "product_evaluations_not_applicable": sum(1 for e in db_evals if e.metric_status == "not_applicable"),
        "retailer_offers_active": sum(1 for o in db_offers if not o.is_quarantined),
        "retailer_offers_quarantined": sum(1 for o in db_offers if o.is_quarantined),
        "price_observations_active": sum(1 for o in db_obs if not o.is_quarantined),
        "price_observations_quarantined": sum(1 for o in db_obs if o.is_quarantined),
        "quarantine_records": len(db_quars),
        "field_provenance": len(db_prov),
    }

    ok = (
        not missing
        and not extra
        and not changed
        and not conflicting
        and pid_sha_ok
        and quarantine_isolation_ok
        and repo_eval_roundtrip_ok
    )
    return {
        "ok": ok,
        "counts": counts,
        "product_ids_sha256": actual_pid_sha,
        "product_ids_sha256_ok": pid_sha_ok,
        "quarantine_isolation_ok": quarantine_isolation_ok,
        "repo_eval_roundtrip_ok": repo_eval_roundtrip_ok,
        "missing": missing,
        "extra": extra,
        "changed": changed,
        "conflicting": conflicting,
    }


def dry_run_demo_migration(
    *,
    target_db: Optional[str] = None,
    database_url: Optional[str | URL] = None,
    database_url_env: Optional[str] = None,
    manifest: Optional[DemoSourceManifest] = None,
    require_canonical_pid_checksum: bool = True,
) -> Dict[str, Any]:
    """Validate source manifest and inspect target database in a READ ONLY transaction (0 writes)."""
    mf = manifest or build_demo_source_manifest()
    mapped = map_and_validate_manifest(
        mf, require_canonical_pid_checksum=require_canonical_pid_checksum
    )
    url = resolve_migration_target_url(
        role_mode="read",
        database_url=database_url,
        database_url_env=database_url_env,
    )
    with _managed_engine(url, readonly=True) as engine, Session(engine) as session:
        target_info = _validate_target_and_schema(
            session, expected_target_db=target_db, require_target_db=False
        )
        plan = _analyze_seed_state(session, mf, mapped)

    return {
        "command": "dry-run",
        "readonly": True,
        "target": target_info,
        "manifest": mf.to_summary_dict(),
        **plan,
    }


def _record_failed_audit_run(
    url: URL,
    manifest: DemoSourceManifest,
    error_message: str,
) -> Optional[str]:
    """
    Isolated secondary audit transaction (`T2`) invoked ONLY after the primary domain
    transaction (`T1`) has rolled back completely. Never writes to domain tables.
    """
    failed_key = f"demo-seed:{manifest.seed_version}:failed:{uuid.uuid4().hex[:10]}"
    try:
        with _managed_engine(url, readonly=False) as audit_engine:
            with Session(audit_engine, future=True) as audit_session:
                with audit_session.begin():
                    source = _find_demo_source(audit_session, manifest.source_key)
                    if source is None:
                        source = DataSource(
                            source_key=manifest.source_key,
                            display_name=manifest.source_display_name,
                            source_kind="demo_seed",
                            default_data_origin="demo",
                            trust_tier="unverified",
                            base_url=None,
                            license_notes="Auto-created during failed demo seed audit logging.",
                            is_active=True,
                        )
                        audit_session.add(source)
                        audit_session.flush()
                    audit_session.add(
                        IngestionRun(
                            source_id=source.id,
                            run_key=failed_key,
                            run_type="demo_seed",
                            status="failed",
                            strict_mode=True,
                            schema_version=manifest.schema_version,
                            source_filename="backend/data/catalog.py",
                            source_checksum_sha256=manifest.manifest_checksum_sha256,
                            summary_json={
                                "seed_version": manifest.seed_version,
                                "product_ids_sha256": manifest.product_ids_sha256,
                                "transaction_boundary": "isolated_failure_audit",
                            },
                            error_message=error_message[:1000],
                            finished_at=datetime.now(timezone.utc),
                        )
                    )
        return failed_key
    except Exception:
        return None


def apply_demo_migration(
    *,
    target_db: str,
    confirm_apply: bool = False,
    database_url: Optional[str | URL] = None,
    database_url_env: Optional[str] = None,
    manifest: Optional[DemoSourceManifest] = None,
    require_canonical_pid_checksum: bool = True,
    wait_for_lock: bool = True,
    _on_stage: Optional[Callable[[str, Session], None]] = None,
) -> Dict[str, Any]:
    """
    Execute idempotent, transactional demo migration inside one locked PostgreSQL transaction.
    Requires explicit `target_db` and `confirm_apply=True`.
    """
    if not confirm_apply:
        raise DemoMigrationSafetyError(
            "Refusing to mutate database without explicit confirmation (confirm_apply=True / --confirm-apply)."
        )

    mf = manifest or build_demo_source_manifest()
    mapped = map_and_validate_manifest(
        mf, require_canonical_pid_checksum=require_canonical_pid_checksum
    )
    url = resolve_migration_target_url(
        role_mode="ingest",
        database_url=database_url,
        database_url_env=database_url_env,
    )

    entered_domain_tx = False
    try:
        with _managed_engine(url, readonly=False) as engine:
            with Session(engine, future=True) as session:
                with session.begin():
                    target_info = _validate_target_and_schema(
                        session, expected_target_db=target_db, require_target_db=True
                    )
                    if wait_for_lock:
                        session.execute(
                            text("SELECT pg_advisory_xact_lock(:k)"),
                            {"k": _DEMO_SEED_ADVISORY_LOCK_ID},
                        )
                    else:
                        acquired = bool(
                            session.execute(
                                text("SELECT pg_try_advisory_xact_lock(:k)"),
                                {"k": _DEMO_SEED_ADVISORY_LOCK_ID},
                            ).scalar_one()
                        )
                        if not acquired:
                            raise ConcurrentSeedLockError(
                                "Another demo seed transaction currently holds the advisory lock."
                            )

                    plan = _analyze_seed_state(session, mf, mapped)
                    _raise_for_conflicts(plan["conflicts"])

                    if plan["status"] == "already_seeded":
                        return {
                            "command": "apply",
                            "status": "already_seeded",
                            "target": target_info,
                            "run_id": plan["existing_matching_run_id"],
                            "run_key": plan["existing_matching_run_key"],
                            "manifest": mf.to_summary_dict(),
                            "records_inserted": 0,
                            "already_seeded_counts": plan["existing_seed_owned"],
                        }

                    entered_domain_tx = True

                    source = _find_demo_source(session, mf.source_key)
                    if source is None:
                        source = DataSource(**mapped.source_spec)
                        session.add(source)
                        session.flush()

                    run_key = _next_run_key(session, mf.seed_version, mf.manifest_checksum_sha256)
                    run = IngestionRun(
                        source_id=source.id,
                        run_key=run_key,
                        run_type="demo_seed",
                        status="running",
                        strict_mode=True,
                        schema_version=mf.schema_version,
                        source_filename="backend/data/catalog.py",
                        source_checksum_sha256=mf.manifest_checksum_sha256,
                        summary_json={
                            "seed_version": mf.seed_version,
                            "product_ids_sha256": mf.product_ids_sha256,
                        },
                    )
                    session.add(run)
                    session.flush()

                    created_refs: Dict[str, List[Any]] = {
                        "categories": [],
                        "brands": [],
                        "retailers": [],
                        "product_families": [],
                    }

                    # 1. Categories
                    existing_cats = {c.id: c for c in session.execute(select(Category)).scalars().all()}
                    for c_spec in mapped.categories:
                        if c_spec["id"] not in existing_cats:
                            cat_row = Category(**c_spec)
                            session.add(cat_row)
                            created_refs["categories"].append(c_spec["id"])
                    session.flush()

                    # 2. Brands
                    existing_brands = {
                        b.canonical_name.strip().lower(): b
                        for b in session.execute(select(Brand)).scalars().all()
                    }
                    brand_id_by_name: Dict[str, int] = {}
                    for b_spec in mapped.brands:
                        norm = b_spec["canonical_name"].strip().lower()
                        b_row = existing_brands.get(norm)
                        if b_row is None:
                            b_row = Brand(**b_spec)
                            session.add(b_row)
                            session.flush()
                            created_refs["brands"].append(b_row.id)
                        brand_id_by_name[b_spec["canonical_name"]] = b_row.id

                    # 3. Retailers
                    existing_rets = {
                        r.display_name: r
                        for r in session.execute(select(Retailer)).scalars().all()
                    }
                    retailer_id_by_name: Dict[str, int] = {}
                    for r_spec in mapped.retailers:
                        r_row = existing_rets.get(r_spec["display_name"])
                        if r_row is None:
                            r_row = Retailer(**r_spec)
                            session.add(r_row)
                            session.flush()
                            created_refs["retailers"].append(r_row.id)
                        retailer_id_by_name[r_spec["display_name"]] = r_row.id

                    # 4. Product families
                    existing_fams = {
                        f.id: f
                        for f in session.execute(select(ProductFamily)).scalars().all()
                    }
                    for f_spec in mapped.product_families:
                        if f_spec["id"] not in existing_fams:
                            fam_row = ProductFamily(
                                id=f_spec["id"],
                                category_id=f_spec["category_id"],
                                brand_id=brand_id_by_name[f_spec["brand_name"]],
                                family_name=f_spec["family_name"],
                                normalized_name=f_spec["normalized_name"],
                                series_code=f_spec["series_code"],
                            )
                            session.add(fam_row)
                            created_refs["product_families"].append(f_spec["id"])
                    session.flush()

                    # 5. Product variants
                    for v_spec in mapped.product_variants:
                        v_kwargs = {k: v for k, v in v_spec.items() if k != "brand_name"}
                        v_kwargs["brand_id"] = brand_id_by_name[v_spec["brand_name"]]
                        v_kwargs["primary_source_id"] = source.id
                        v_kwargs["created_by_run_id"] = run.id
                        v_kwargs["last_ingestion_run_id"] = run.id
                        session.add(ProductVariant(**v_kwargs))
                    session.flush()

                    if _on_stage is not None:
                        _on_stage("after_variants", session)

                    # 6. Product evaluations
                    for e_spec in mapped.product_evaluations:
                        session.add(
                            ProductEvaluation(
                                **e_spec,
                                source_id=source.id,
                                created_by_run_id=run.id,
                                ingestion_run_id=run.id,
                            )
                        )
                    session.flush()

                    if _on_stage is not None:
                        _on_stage("after_evaluations", session)

                    # 7. Quarantine records
                    quarantine_id_by_dedup: Dict[str, int] = {}
                    for q_spec in mapped.quarantine_records:
                        q_kwargs = {
                            k: v
                            for k, v in q_spec.items()
                            if k not in ("brand_name", "retailer_name")
                        }
                        q_kwargs["brand_id"] = (
                            brand_id_by_name[q_spec["brand_name"]]
                            if q_spec.get("brand_name")
                            else None
                        )
                        q_kwargs["retailer_id"] = (
                            retailer_id_by_name[q_spec["retailer_name"]]
                            if q_spec.get("retailer_name")
                            else None
                        )
                        q_kwargs["source_id"] = source.id
                        q_kwargs["created_by_run_id"] = run.id
                        q_kwargs["ingestion_run_id"] = run.id
                        q_row = QuarantineRecord(**q_kwargs)
                        session.add(q_row)
                        session.flush()
                        quarantine_id_by_dedup[q_spec["conflict_dedup_key"]] = q_row.id

                    # 8. Retailer offers
                    for o_spec in mapped.retailer_offers:
                        o_kwargs = {
                            k: v
                            for k, v in o_spec.items()
                            if k not in ("retailer_name", "quarantine_dedup_key")
                        }
                        o_kwargs["retailer_id"] = retailer_id_by_name[o_spec["retailer_name"]]
                        o_kwargs["source_id"] = source.id
                        o_kwargs["created_by_run_id"] = run.id
                        o_kwargs["ingestion_run_id"] = run.id
                        q_key = o_spec.get("quarantine_dedup_key")
                        o_kwargs["quarantine_record_id"] = (
                            quarantine_id_by_dedup[q_key] if q_key else None
                        )
                        session.add(RetailerOffer(**o_kwargs))
                    session.flush()

                    # 9. Historical price observations
                    for h_spec in mapped.price_observations:
                        h_kwargs = {k: v for k, v in h_spec.items() if k != "quarantine_dedup_key"}
                        h_kwargs["source_id"] = source.id
                        h_kwargs["created_by_run_id"] = run.id
                        h_kwargs["ingestion_run_id"] = run.id
                        q_key = h_spec.get("quarantine_dedup_key")
                        h_kwargs["quarantine_record_id"] = (
                            quarantine_id_by_dedup[q_key] if q_key else None
                        )
                        session.add(PriceObservation(**h_kwargs))
                    session.flush()

                    # 10. Field provenance
                    for fp_spec in mapped.field_provenance:
                        session.add(
                            FieldProvenance(
                                **fp_spec,
                                source_id=source.id,
                                created_by_run_id=run.id,
                                ingestion_run_id=run.id,
                            )
                        )
                    session.flush()

                    # 11. In-transaction post-insertion integrity verification BEFORE commit
                    verify_res = _compare_migrated_state(
                        session, mf, mapped, expected_run_id=run.id
                    )
                    if not verify_res["ok"]:
                        raise IntegrityVerificationError(
                            f"Post-insertion integrity verification failed before commit: "
                            f"missing={len(verify_res['missing'])}, extra={len(verify_res['extra'])}, "
                            f"changed={len(verify_res['changed'])}, conflicting={len(verify_res['conflicting'])}"
                        )

                    inserted_domain = (
                        len(mapped.product_variants)
                        + len(mapped.product_evaluations)
                        + len(mapped.quarantine_records)
                        + len(mapped.retailer_offers)
                        + len(mapped.price_observations)
                        + len(mapped.field_provenance)
                    )
                    run.status = "completed"
                    run.records_processed = inserted_domain
                    run.records_inserted = inserted_domain
                    run.records_updated = 0
                    run.records_quarantined = len(mapped.quarantine_records)
                    run.records_rejected = 0
                    run.finished_at = datetime.now(timezone.utc)
                    run.summary_json = {
                        "seed_version": mf.seed_version,
                        "product_ids_sha256": mf.product_ids_sha256,
                        "manifest_checksum_sha256": mf.manifest_checksum_sha256,
                        "created_reference_records": created_refs,
                        "counts": verify_res["counts"],
                    }

                    return {
                        "command": "apply",
                        "status": "seeded",
                        "target": target_info,
                        "run_id": run.id,
                        "run_key": run.run_key,
                        "manifest": mf.to_summary_dict(),
                        "records_inserted": inserted_domain,
                        "created_reference_counts": {k: len(v) for k, v in created_refs.items()},
                        "verification": verify_res,
                    }
    except DemoMigrationError:
        raise
    except Exception as exc:
        failed_key = (
            _record_failed_audit_run(url, mf, f"Demo migration failed ({type(exc).__name__}).")
            if entered_domain_tx
            else None
        )
        raise DemoMigrationError(
            f"Transactional demo migration failed ({type(exc).__name__})."
            + (f" [failure audit run_key={failed_key}]" if failed_key else "")
        ) from exc


def verify_demo_migration(
    *,
    target_db: Optional[str] = None,
    database_url: Optional[str | URL] = None,
    database_url_env: Optional[str] = None,
    manifest: Optional[DemoSourceManifest] = None,
    require_canonical_pid_checksum: bool = True,
) -> Dict[str, Any]:
    """Compare source manifest and live PostgreSQL state inside a READ ONLY transaction."""
    mf = manifest or build_demo_source_manifest()
    mapped = map_and_validate_manifest(
        mf, require_canonical_pid_checksum=require_canonical_pid_checksum
    )
    url = resolve_migration_target_url(
        role_mode="read",
        database_url=database_url,
        database_url_env=database_url_env,
    )
    with _managed_engine(url, readonly=True) as engine, Session(engine) as session:
        target_info = _validate_target_and_schema(
            session, expected_target_db=target_db, require_target_db=False
        )
        report = _compare_migrated_state(session, mf, mapped)

    return {
        "command": "verify",
        "readonly": True,
        "target": target_info,
        "manifest": mf.to_summary_dict(),
        **report,
    }


def _resolve_target_seed_run(
    session: Session,
    *,
    seed_version: Optional[str],
    run_key: Optional[str],
) -> IngestionRun:
    if not seed_version and not run_key:
        raise RollbackRefusedError(
            "Explicit seed identity (--seed-version or --run-key) is required for rollback."
        )
    stmt = select(IngestionRun).join(DataSource).where(
        IngestionRun.run_type == "demo_seed",
        IngestionRun.status.in_(("completed", "completed_with_warnings")),
        DataSource.source_kind == "demo_seed",
        DataSource.default_data_origin == "demo",
    )
    if run_key:
        stmt = stmt.where(IngestionRun.run_key == run_key)
    else:
        stmt = stmt.where(IngestionRun.summary_json["seed_version"].astext == seed_version)
    runs = list(session.execute(stmt.order_by(IngestionRun.id.asc())).scalars().all())
    if not runs:
        raise RollbackRefusedError(
            f"No matching completed demo seed run found for seed_version={seed_version!r}, run_key={run_key!r}."
        )
    if len(runs) > 1:
        raise RollbackRefusedError(
            f"Ambiguous multiple runs match seed_version={seed_version!r}; specify --run-key explicitly."
        )
    return runs[0]


def _analyze_rollback_plan(
    session: Session, run: IngestionRun, *, lock_rows: bool = False
) -> Dict[str, Any]:
    """
    Inspect seed ownership, subsequent modifications, external dependencies, and shared
    reference rows for `run`. Read-only; shared by `preview_rollback` and `rollback_demo_migration`.
    """
    blockers: List[Dict[str, Any]] = []

    variant_stmt = select(ProductVariant).where(ProductVariant.created_by_run_id == run.id)
    # Block new variant FK references before checking for external dependents.
    # In particular, deleting a variant can cascade to its provenance rows.
    if lock_rows:
        variant_stmt = variant_stmt.order_by(ProductVariant.id).with_for_update()
    owned_vars = session.execute(variant_stmt).scalars().all()
    owned_evals = session.execute(
        select(ProductEvaluation).where(ProductEvaluation.created_by_run_id == run.id)
    ).scalars().all()
    owned_quars = session.execute(
        select(QuarantineRecord).where(QuarantineRecord.created_by_run_id == run.id)
    ).scalars().all()
    owned_offers = session.execute(
        select(RetailerOffer).where(RetailerOffer.created_by_run_id == run.id)
    ).scalars().all()
    owned_obs = session.execute(
        select(PriceObservation).where(PriceObservation.created_by_run_id == run.id)
    ).scalars().all()
    provenance_stmt = select(FieldProvenance).where(FieldProvenance.created_by_run_id == run.id)
    # FOR UPDATE also conflicts with the key-share lock used by new FK references.
    if lock_rows:
        provenance_stmt = provenance_stmt.order_by(FieldProvenance.id).with_for_update()
    owned_prov = session.execute(provenance_stmt).scalars().all()

    owned_var_ids = [v.id for v in owned_vars]
    owned_quar_ids = [q.id for q in owned_quars]
    owned_offer_ids = [o.id for o in owned_offers]
    owned_prov_ids = [fp.id for fp in owned_prov]

    # 1. Verify demo origin and absence of subsequent modifications on owned rows
    for v in owned_vars:
        if not v.is_demo or v.data_origin != "demo" or v.spec_verification == "verified":
            blockers.append({"table": "product_variants", "id": v.id, "reason": "Variant no longer purely unverified demo."})
        elif v.last_ingestion_run_id != run.id:
            blockers.append({"table": "product_variants", "id": v.id, "reason": f"Modified by subsequent run {v.last_ingestion_run_id}."})

    for e in owned_evals:
        if e.evaluation_origin != "demo_editorial" or e.verification_status == "verified" or e.ingestion_run_id != run.id:
            blockers.append({"table": "product_evaluations", "id": e.id, "reason": "Evaluation modified or non-demo."})

    for q in owned_quars:
        if q.data_origin != "demo" or q.ingestion_run_id != run.id:
            blockers.append({"table": "quarantine_records", "id": q.id, "reason": "Quarantine record modified or non-demo."})

    for o in owned_offers:
        if not o.is_demo or o.data_origin != "demo" or o.offer_verification == "verified" or o.ingestion_run_id != run.id:
            blockers.append({"table": "retailer_offers", "id": o.id, "reason": "Offer modified or non-demo."})

    for obs in owned_obs:
        if not obs.is_demo or obs.data_origin != "demo" or obs.verification_status == "verified" or obs.ingestion_run_id != run.id:
            blockers.append({"table": "price_observations", "id": obs.id, "reason": "Observation modified or non-demo."})

    for fp in owned_prov:
        # The FK links distinct rows for the same field. uq_fp_run_dedup prevents
        # both rows from retaining this seed's ingestion_run_id.
        if fp.superseded_by_id is not None:
            blockers.append({
                "table": "field_provenance", "id": fp.id,
                "reason": "Seed provenance has a supersession dependency on another ingestion lineage.",
            })
        if (
            fp.data_origin != "demo" or fp.verification_status == "verified"
            or fp.source_id != run.source_id or fp.ingestion_run_id != run.id
        ):
            blockers.append({"table": "field_provenance", "id": fp.id, "reason": "Provenance modified or non-demo."})

    # 2. Detect external or other-run dependent records referencing owned rows
    if owned_var_ids:
        for tbl_name, model_cls in (
            ("product_evaluations", ProductEvaluation),
            ("retailer_offers", RetailerOffer),
            ("price_observations", PriceObservation),
            ("quarantine_records", QuarantineRecord),
            ("field_provenance", FieldProvenance),
        ):
            ext_count = int(
                session.execute(
                    select(func.count(model_cls.id)).where(
                        model_cls.variant_id.in_(owned_var_ids),
                        (model_cls.created_by_run_id.is_(None)) | (model_cls.created_by_run_id != run.id),
                    )
                ).scalar_one() or 0
            )
            if ext_count > 0:
                blockers.append(
                    {
                        "table": tbl_name,
                        "reason": f"{ext_count} external/other-run dependent row(s) reference owned demo product_variants.",
                    }
                )

    if owned_offer_ids:
        ext_obs_offer = int(
            session.execute(
                select(func.count(PriceObservation.id)).where(
                    PriceObservation.retailer_offer_id.in_(owned_offer_ids),
                    (PriceObservation.created_by_run_id.is_(None)) | (PriceObservation.created_by_run_id != run.id),
                )
            ).scalar_one() or 0
        )
        if ext_obs_offer > 0:
            blockers.append({"table": "price_observations", "reason": f"{ext_obs_offer} external observation(s) reference owned demo offers."})

    if owned_quar_ids:
        for tbl_name, model_cls in (("retailer_offers", RetailerOffer), ("price_observations", PriceObservation)):
            ext_q = int(
                session.execute(
                    select(func.count(model_cls.id)).where(
                        model_cls.quarantine_record_id.in_(owned_quar_ids),
                        (model_cls.created_by_run_id.is_(None)) | (model_cls.created_by_run_id != run.id),
                    )
                ).scalar_one() or 0
            )
            if ext_q > 0:
                blockers.append({"table": tbl_name, "reason": f"{ext_q} external row(s) reference owned quarantine_records."})

    if owned_prov_ids:
        ext_sup = int(
            session.execute(
                select(func.count(FieldProvenance.id)).where(
                    FieldProvenance.superseded_by_id.in_(owned_prov_ids),
                    (FieldProvenance.created_by_run_id.is_(None)) | (FieldProvenance.created_by_run_id != run.id),
                )
            ).scalar_one() or 0
        )
        if ext_sup > 0:
            blockers.append({"table": "field_provenance", "reason": f"{ext_sup} external provenance row(s) reference owned provenance."})

    # 3. Shared reference rows: only eligible for deletion if zero non-owned rows use them
    created_refs = (run.summary_json or {}).get("created_reference_records") or {}
    eligible_refs: Dict[str, List[Any]] = {
        "product_families": [],
        "brands": [],
        "retailers": [],
        "categories": [],
    }
    preserved_refs: Dict[str, List[Any]] = {
        "product_families": [],
        "brands": [],
        "retailers": [],
        "categories": [],
    }

    def _count_non_owned(col, target_col, target_val, excluded_ids: Sequence[Any]) -> int:
        stmt = select(func.count(col)).where(target_col == target_val)
        if excluded_ids:
            stmt = stmt.where(col.notin_(excluded_ids))
        return int(session.execute(stmt).scalar_one() or 0)

    owned_var_set = list(owned_var_ids)
    owned_eval_ids = [e.id for e in owned_evals]
    owned_obs_ids = [o.id for o in owned_obs]

    for fid in created_refs.get("product_families", []):
        in_use = _count_non_owned(ProductVariant.id, ProductVariant.family_id, fid, owned_var_set)
        (preserved_refs if in_use else eligible_refs)["product_families"].append(fid)

    eligible_fam_list = list(eligible_refs["product_families"])
    for bid in created_refs.get("brands", []):
        in_use = (
            _count_non_owned(ProductVariant.id, ProductVariant.brand_id, bid, owned_var_set)
            + _count_non_owned(ProductFamily.id, ProductFamily.brand_id, bid, eligible_fam_list)
            + _count_non_owned(QuarantineRecord.id, QuarantineRecord.brand_id, bid, owned_quar_ids)
        )
        (preserved_refs if in_use else eligible_refs)["brands"].append(bid)

    for rid in created_refs.get("retailers", []):
        in_use = (
            _count_non_owned(RetailerOffer.id, RetailerOffer.retailer_id, rid, owned_offer_ids)
            + _count_non_owned(PriceObservation.id, PriceObservation.retailer_id, rid, owned_obs_ids)
            + _count_non_owned(QuarantineRecord.id, QuarantineRecord.retailer_id, rid, owned_quar_ids)
        )
        (preserved_refs if in_use else eligible_refs)["retailers"].append(rid)

    for cid in created_refs.get("categories", []):
        in_use = (
            _count_non_owned(ProductVariant.id, ProductVariant.category_id, cid, owned_var_set)
            + _count_non_owned(ProductFamily.id, ProductFamily.category_id, cid, eligible_fam_list)
            + _count_non_owned(ProductEvaluation.id, ProductEvaluation.category_id, cid, owned_eval_ids)
            + _count_non_owned(QuarantineRecord.id, QuarantineRecord.category_id, cid, owned_quar_ids)
        )
        (preserved_refs if in_use else eligible_refs)["categories"].append(cid)

    plan = {
        "run_id": run.id,
        "run_key": run.run_key,
        "seed_version": (run.summary_json or {}).get("seed_version"),
        "can_rollback": len(blockers) == 0,
        "blockers": blockers,
        "eligible_deletions": {
            "field_provenance": len(owned_prov),
            "price_observations": len(owned_obs),
            "retailer_offers": len(owned_offers),
            "product_evaluations": len(owned_evals),
            "quarantine_records": len(owned_quars),
            "product_variants": len(owned_vars),
            "product_families": len(eligible_refs["product_families"]),
            "brands": len(eligible_refs["brands"]),
            "retailers": len(eligible_refs["retailers"]),
            "categories": len(eligible_refs["categories"]),
        },
        "eligible_reference_ids": eligible_refs,
        "preserved_shared_reference_ids": preserved_refs,
    }
    if lock_rows:
        plan["_locked_variant_ids"] = owned_var_ids
        plan["_locked_provenance_ids"] = owned_prov_ids
    return plan


def preview_demo_rollback(
    *,
    seed_version: Optional[str] = None,
    run_key: Optional[str] = None,
    target_db: Optional[str] = None,
    database_url: Optional[str | URL] = None,
    database_url_env: Optional[str] = None,
) -> Dict[str, Any]:
    """Read-only preview of seed-specific rollback eligibility and blockers (0 writes)."""
    url = resolve_migration_target_url(
        role_mode="read",
        database_url=database_url,
        database_url_env=database_url_env,
    )
    with _managed_engine(url, readonly=True) as engine, Session(engine) as session:
        target_info = _validate_target_and_schema(
            session, expected_target_db=target_db, require_target_db=False
        )
        run = _resolve_target_seed_run(session, seed_version=seed_version, run_key=run_key)
        plan = _analyze_rollback_plan(session, run)

    return {
        "command": "rollback-preview",
        "readonly": True,
        "target": target_info,
        **plan,
    }


def rollback_demo_migration(
    *,
    target_db: str,
    seed_version: Optional[str] = None,
    run_key: Optional[str] = None,
    confirm_rollback: bool = False,
    database_url: Optional[str | URL] = None,
    database_url_env: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Controlled transactional rollback of a specific demo seed run using an authorized
    administrative/migrator connection. Never uses Alembic downgrade or blind CASCADE.
    """
    if not confirm_rollback:
        raise DemoMigrationSafetyError(
            "Refusing destructive rollback without explicit confirmation (confirm_rollback=True / --confirm-rollback)."
        )
    if not seed_version and not run_key:
        raise RollbackRefusedError(
            "Explicit seed identity (--seed-version or --run-key) is required for rollback."
        )

    url = resolve_migration_target_url(
        role_mode="admin",
        database_url=database_url,
        database_url_env=database_url_env,
    )
    with _managed_engine(url, readonly=False) as engine:
        with Session(engine, future=True) as session:
            with session.begin():
                # Dependency checks must see rows committed while waiting for FK locks.
                session.connection(execution_options={"isolation_level": "READ COMMITTED"})
                target_info = _validate_target_and_schema(
                    session, expected_target_db=target_db, require_target_db=True
                )
                session.execute(
                    text("SELECT pg_advisory_xact_lock(:k)"),
                    {"k": _DEMO_SEED_ADVISORY_LOCK_ID},
                )
                run = _resolve_target_seed_run(
                    session, seed_version=seed_version, run_key=run_key
                )
                plan = _analyze_rollback_plan(session, run, lock_rows=True)
                if not plan["can_rollback"]:
                    reasons = "; ".join(
                        f"{b['table']}: {b['reason']}" for b in plan["blockers"][:5]
                    )
                    raise RollbackRefusedError(
                        f"Rollback refused due to safety/dependency blocker(s): {reasons}"
                    )

                # Dependency-safe explicit deletions (never relying on cascading drops)
                provenance_count = plan["eligible_deletions"]["field_provenance"]
                if provenance_count:
                    deleted = session.execute(delete(FieldProvenance).where(
                        FieldProvenance.id.in_(plan["_locked_provenance_ids"]),
                        FieldProvenance.created_by_run_id == run.id,
                        FieldProvenance.ingestion_run_id == run.id,
                        FieldProvenance.source_id == run.source_id,
                        FieldProvenance.data_origin == "demo",
                        FieldProvenance.verification_status != "verified",
                        FieldProvenance.superseded_by_id.is_(None),
                    ))
                    if deleted.rowcount != provenance_count:
                        raise RollbackRefusedError("Provenance ownership changed during rollback.")
                session.execute(
                    delete(PriceObservation).where(PriceObservation.created_by_run_id == run.id)
                )
                session.execute(
                    delete(RetailerOffer).where(RetailerOffer.created_by_run_id == run.id)
                )
                session.execute(
                    delete(ProductEvaluation).where(ProductEvaluation.created_by_run_id == run.id)
                )
                session.execute(
                    delete(QuarantineRecord).where(QuarantineRecord.created_by_run_id == run.id)
                )
                session.execute(
                    delete(ProductVariant).where(
                        ProductVariant.id.in_(plan["_locked_variant_ids"]),
                        ProductVariant.created_by_run_id == run.id,
                    )
                )

                refs = plan["eligible_reference_ids"]
                if refs["product_families"]:
                    session.execute(
                        delete(ProductFamily).where(ProductFamily.id.in_(refs["product_families"]))
                    )
                if refs["brands"]:
                    session.execute(delete(Brand).where(Brand.id.in_(refs["brands"])))
                if refs["retailers"]:
                    session.execute(delete(Retailer).where(Retailer.id.in_(refs["retailers"])))
                if refs["categories"]:
                    session.execute(delete(Category).where(Category.id.in_(refs["categories"])))

                # Preserve audit records (`data_sources` + `ingestion_runs`)
                updated_summary = copy.deepcopy(run.summary_json or {})
                updated_summary["rollback"] = {
                    "rolled_back_at": datetime.now(timezone.utc).isoformat(),
                    "deleted_counts": plan["eligible_deletions"],
                    "preserved_shared_reference_ids": plan["preserved_shared_reference_ids"],
                }
                run.status = "rolled_back"
                run.finished_at = datetime.now(timezone.utc)
                run.summary_json = updated_summary

                return {
                    "command": "rollback",
                    "status": "rolled_back",
                    "target": target_info,
                    "run_id": run.id,
                    "run_key": run.run_key,
                    "seed_version": plan["seed_version"],
                    "deleted_counts": plan["eligible_deletions"],
                    "preserved_shared_reference_ids": plan["preserved_shared_reference_ids"],
                }
