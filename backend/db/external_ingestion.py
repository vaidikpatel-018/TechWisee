"""Transactional persistence for the controlled external catalogue writer."""

from datetime import datetime, timezone
import json

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from backend.categories.registry import CATEGORIES
from backend.categories.spec_schemas import get_category_schema
from backend.data.compat import EXTERNAL_CATALOGUE_METADATA, EXTERNAL_CATALOGUE_VERSION, SCHEMA_VERSION_STEP2B
from backend.db.config import load_ingestion_database_url
from backend.db.models import Brand, Category, DataSource, FieldProvenance, IngestionRun, ProductFamily, ProductVariant, QuarantineRecord
from backend.demo_migration.pipeline import _DEMO_SEED_ADVISORY_LOCK_ID, _managed_engine, _validate_target_and_schema
from backend.normalization.ingestion import CONFIGURATION_LABELS, IDENTITY, _digest


OPEN_QUARANTINE = ("quarantined", "pending_review")
INGESTION_ROLE = "techwisee_ingest"


class ExternalIngestionError(RuntimeError):
    """An approved operation cannot be applied safely to the selected catalogue."""


def _norm(value):
    return " ".join((value or "").casefold().split())


def _add(session, row):
    session.add(row)
    session.flush()
    return row


def _source(session, source_id, policy):
    key = _source_key(source_id)
    row = session.scalar(select(DataSource).where(DataSource.source_key == key))
    if row is None:
        return _add(session, DataSource(source_key=key, display_name=source_id[:160], source_kind="manual_curation",
                                        default_data_origin="external", trust_tier="provisional", is_active=True,
                                        base_url=policy["policy_reference"],
                                        license_notes="Versioned source-use decisions in the ingestion run."))
    if (row.default_data_origin != "external" or row.source_kind != "manual_curation"
            or row.display_name != source_id[:160] or not row.is_active):
        raise ExternalIngestionError("External data source identity is reserved or disabled.")
    return row


def _source_key(source_id):
    return f"external-source:{_digest(source_id)}"


def _taxonomy(session, candidate):
    category, brand_name = (candidate.identity[key] for key in ("category", "brand"))
    if session.get(Category, category) is None:
        _add(session, Category(id=category, name=CATEGORIES[category]["name"], slug=category,
                               display_order=list(CATEGORIES).index(category) + 1,
                               active_schema_version=SCHEMA_VERSION_STEP2B, detailed_normalization=True))
    normalized = _norm(brand_name)
    brands = session.scalars(select(Brand).where(or_(Brand.normalized_name == normalized,
                                                    Brand.canonical_name == brand_name))).all()
    if len(brands) > 1:
        raise ExternalIngestionError("Brand identity is ambiguous in the existing catalogue.")
    brand = brands[0] if brands else _add(session, Brand(
        slug=f"external-{_digest(normalized)[:40]}", canonical_name=brand_name, aliases=[],
    ))
    family_name = _norm(candidate.family_name)
    families = session.scalars(select(ProductFamily).where(ProductFamily.category_id == category,
                                                           ProductFamily.brand_id == brand.id,
                                                           ProductFamily.normalized_name == family_name)).all()
    if len(families) > 1:
        raise ExternalIngestionError("Product family identity is ambiguous in the existing catalogue.")
    family = families[0] if families else _add(session, ProductFamily(
        id=f"external-family-{_digest([category, normalized, family_name])[:48]}", category_id=category,
        brand_id=brand.id, family_name=candidate.family_name, normalized_name=family_name,
    ))
    return category, brand, family


def _check_collisions(session, candidate, brand):
    identity = candidate.identity
    terms = [ProductVariant.brand_id == brand.id]
    if identity.get("gtin"):
        claimed_gtin = ProductVariant.migration_meta[EXTERNAL_CATALOGUE_METADATA]["verified_gtin"].as_string()
        terms.extend((ProductVariant.gtin_14 == identity["gtin"], claimed_gtin == identity["gtin"]))
    rows = session.scalars(select(ProductVariant).where(ProductVariant.id != candidate.variant_id, or_(*terms)))
    configured = candidate.snapshot["configuration"]["key"]
    for row in rows:
        managed = row.migration_meta.get(EXTERNAL_CATALOGUE_METADATA, {})
        same_gtin = identity.get("gtin") and identity["gtin"] in (row.gtin_14, managed.get("verified_gtin"))
        if same_gtin or (configured and managed.get("configuration_key") == configured):
            raise ExternalIngestionError("Existing product collision on GTIN or configuration identity.")
        if row.brand_id != brand.id:
            continue
        market = identity.get("region_code")
        same_market = not market or not row.region_code or _norm(row.region_code) == _norm(market)
        if not same_market:
            continue
        same_mpn = identity.get("mpn") and _norm(row.mpn or managed.get("verified_mpn")) == _norm(identity["mpn"])
        model_number = candidate.values["manufacturer_model_number"]
        same_model = row.category_id == identity["category"] and (
            _norm(row.model) == _norm(identity["model"]) or
            (model_number and _norm(row.manufacturer_model_number) == _norm(model_number))
        )
        observed = candidate.snapshot["objective_specs"]
        different_capacity = any(observed.get(field) is not None and row.objective_specs.get(field) is not None
                                 and observed[field] != row.objective_specs[field] for field in ("ram_gb", "storage_gb"))
        if same_mpn or (same_model and not different_capacity):
            raise ExternalIngestionError("Existing product collision on model, market or retail identifier.")


def _owned_variant(session, candidate):
    variant = session.get(ProductVariant, candidate.variant_id)
    if variant is None:
        return None, {}
    metadata = variant.migration_meta.get(EXTERNAL_CATALOGUE_METADATA, {})
    if (variant.is_demo or variant.data_origin != "external" or metadata.get("version") != EXTERNAL_CATALOGUE_VERSION
            or metadata.get("anchor") != candidate.anchor):
        raise ExternalIngestionError("Existing product ID is outside the external writer's ownership.")
    return variant, metadata


def _run(session, candidate, source, *, mode, now, inserted=0, updated=0):
    conflicts = candidate.snapshot["quarantine"] if mode == "stage" else []
    body = candidate.snapshot if mode == "stage" else {"stage_key": candidate.stage_key, "variant_id": candidate.variant_id}
    run_key = candidate.stage_key if mode == "stage" else f"{EXTERNAL_CATALOGUE_VERSION}:activate:{candidate.digest}"
    return _add(session, IngestionRun(
        source_id=source.id, run_key=run_key, run_type="catalog_sync", strict_mode=True,
        schema_version=SCHEMA_VERSION_STEP2B, status="completed_with_warnings" if conflicts else "completed",
        source_checksum_sha256=candidate.digest, records_processed=1, records_inserted=inserted,
        records_updated=updated, records_quarantined=int(bool(conflicts)), records_rejected=0,
        started_at=now, finished_at=now, summary_json=body,
    ))


def _replace_current_evidence(session, variant, candidate, sources, run, now):
    older = {row.field_key: row for row in session.scalars(select(FieldProvenance).where(
        FieldProvenance.variant_id == variant.id, FieldProvenance.is_current.is_(True),
    ))}
    fields = get_category_schema(variant.category_id, external=True).field_map()
    superseded = {key: row for key, row in older.items() if key not in candidate.current_evidence
                  or row.evidence_hash != _observation_hash(key, candidate.current_evidence[key])}
    for row in superseded.values():
        row.is_current, row.superseded_at = False, now
    session.flush()
    for key, item in sorted(candidate.current_evidence.items()):
        if key in older and key not in superseded:
            continue
        raw = item["raw_value"]
        definition = fields.get(key)
        group = "identity" if key in (*IDENTITY, *CONFIGURATION_LABELS) else (
            "capability" if definition and definition.data_type == "bool" else "objective_spec"
        )
        row = _add(session, FieldProvenance(
            variant_id=variant.id, source_id=sources[item["source_id"]].id, created_by_run_id=run.id,
            ingestion_run_id=run.id, field_group=group, field_key=key, field_state="present",
            raw_value_text=raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False),
            unit_basis=definition.unit if definition else None, data_origin="external", verification_status="verified",
            source_url=item["source_url"], source_locator=item["source_locator"] if len(item["source_locator"]) <= 160 else None,
            observed_at=datetime.fromisoformat(item["retrieved_at"]).date(),
            verified_at=datetime.fromisoformat(item["verified_at"]), is_current=True,
            evidence_hash=_observation_hash(key, item),
        ))
        if key in superseded:
            superseded[key].superseded_by_id = row.id


def _observation_hash(key, item):
    return _digest([key, {name: value for name, value in item.items() if name != "retrieved_at"}])


def _record_quarantine(session, candidate, variant, source, run):
    for conflict in candidate.snapshot["quarantine"]:
        key = f"external-conflict:{_digest([variant.id, conflict])}"
        existing = session.scalar(select(QuarantineRecord.id).where(
            QuarantineRecord.conflict_dedup_key == key, QuarantineRecord.status.in_(OPEN_QUARANTINE),
        ))
        if existing is not None:
            continue
        fields = conflict.get("fields") or ([conflict["field"]] if "field" in conflict else [])
        session.add(QuarantineRecord(
            variant_id=variant.id, category_id=variant.category_id, brand_id=variant.brand_id, source_id=source.id,
            created_by_run_id=run.id, ingestion_run_id=run.id, entity_scope="spec_conflict", data_origin="external",
            conflict_dedup_key=key, status="quarantined", conflict_type="external_evidence_conflict",
            conflicting_fields=list(fields), conflict_reason="Reviewed observations require reconciliation.",
            original_payload=conflict,
        ))


def _stage(session, candidate, now):
    if candidate.snapshot.get("projection_checksums", {}).get("staged") != _digest(candidate.values):
        raise ExternalIngestionError("The staging projection differs from the reviewed snapshot.")
    variant, metadata = _owned_variant(session, candidate)
    previous = session.scalar(select(IngestionRun).where(IngestionRun.run_key == candidate.stage_key))
    if previous is not None:
        if (variant is None or previous.run_type != "catalog_sync" or previous.source_checksum_sha256 != candidate.digest
                or previous.status not in ("completed", "completed_with_warnings")
                or previous.summary_json.get("anchor") != candidate.anchor):
            raise ExternalIngestionError("Existing ingestion key does not identify a completed staging revision.")
        return "unchanged"

    category, brand, family = _taxonomy(session, candidate)
    configuration_key = candidate.snapshot["configuration"]["key"]
    model = candidate.identity["model"]
    if variant is not None and (variant.category_id != category or variant.brand_id != brand.id
                                or _norm(variant.model) != _norm(model)
                                or (metadata.get("owned_configuration_key") and configuration_key
                                    and metadata["owned_configuration_key"] != configuration_key)):
        raise ExternalIngestionError("Reviewed revision changes an existing identity and needs a separate identity review.")
    _check_collisions(session, candidate, brand)
    sources = {key: _source(session, key, policy) for key, policy in candidate.snapshot["source_permissions"].items()}
    source = sources[candidate.source_id]
    creating = variant is None
    run = _run(session, candidate, source, mode="stage", now=now, inserted=int(creating), updated=int(not creating))
    if creating:
        variant = ProductVariant(
            id=candidate.variant_id, category_id=category, brand_id=brand.id, family_id=family.id,
            primary_source_id=source.id, created_by_run_id=run.id, model=model, full_name=f"{brand.canonical_name} {model}",
            image_path="/static/images/placeholder-product.svg", internal_dedup_key=candidate.variant_id,
            is_demo=False, data_origin="external", schema_version=SCHEMA_VERSION_STEP2B,
            schema_normalization_level="detailed_schema_mapped", highlights=[], caveats=[],
        )
        session.add(variant)
    variant.last_ingestion_run_id = run.id
    variant.is_active_in_catalog = False
    variant.lifecycle_status = "unknown"
    variant.spec_verification = "verified" if configuration_key else "unverified"
    variant.signature_completeness = "partial_missing_specs" if configuration_key else "ambiguous"
    variant.migration_meta = {EXTERNAL_CATALOGUE_METADATA: {
        "version": EXTERNAL_CATALOGUE_VERSION, "anchor": candidate.anchor, "configuration_key": configuration_key,
        "owned_configuration_key": metadata.get("owned_configuration_key") or configuration_key,
        "verified_gtin": candidate.values["gtin_14"], "verified_mpn": candidate.values["mpn"],
        "stage_key": candidate.stage_key, "visibility": "staged",
    }}
    for field, value in candidate.values.items():
        setattr(variant, field, value)
    session.flush()
    _replace_current_evidence(session, variant, candidate, sources, run, now)
    _record_quarantine(session, candidate, variant, source, run)
    return "inserted" if creating else "updated"


def _activate(session, candidate, now):
    variant, metadata = _owned_variant(session, candidate)
    if variant is None or metadata.get("stage_key") != candidate.stage_key:
        raise ExternalIngestionError("Activation requires the latest stored review for each candidate.")
    stage = session.scalar(select(IngestionRun).where(IngestionRun.run_key == candidate.stage_key))
    if (stage is None or stage.status != "completed" or stage.source_id != variant.primary_source_id
            or stage.summary_json.get("public_activation_blockers")
            or stage.summary_json.get("projection_checksums", {}).get("public") != _digest(candidate.public_values)):
        raise ExternalIngestionError("The candidate has no completed, eligible staging revision.")
    if session.scalar(select(QuarantineRecord.id).where(
        QuarantineRecord.variant_id == variant.id, QuarantineRecord.status.in_(OPEN_QUARANTINE),
    ).limit(1)) is not None:
        raise ExternalIngestionError("A candidate has unresolved quarantine records.")
    _check_collisions(session, candidate, session.get(Brand, variant.brand_id))
    if variant.is_active_in_catalog and metadata.get("visibility") == "approved":
        return "unchanged"
    source = session.get(DataSource, variant.primary_source_id)
    keys = {_source_key(item["source_id"]) for item in candidate.public_values["public_attribution"].values()}
    active_keys = set(session.scalars(select(DataSource.source_key).where(
        DataSource.source_key.in_(sorted(keys)), DataSource.is_active.is_(True),
    )))
    if source is None or not source.is_active or active_keys != keys:
        raise ExternalIngestionError("A public evidence source is missing or disabled.")
    run = _run(session, candidate, source, mode="activate", now=now, updated=1)
    for field, value in candidate.public_values.items():
        if field != "public_attribution":
            setattr(variant, field, value)
    variant.last_ingestion_run_id = run.id
    variant.is_active_in_catalog = True
    variant.migration_meta = {EXTERNAL_CATALOGUE_METADATA: {
        **metadata, "visibility": "approved", "public_attribution": candidate.public_values["public_attribution"],
        "output_licence": candidate.snapshot["publication"]["output_licence"],
    }}
    return "activated"


def apply_catalogue(session, candidates, *, mode):
    """Apply the whole plan inside an already-open database transaction."""
    if not session.in_transaction():
        raise ExternalIngestionError("External persistence requires an explicit transaction.")
    if mode not in ("stage", "activate") or not candidates:
        raise ExternalIngestionError("A nonempty plan and explicit write mode are required.")
    if any(item.storage_blockers or (mode == "activate" and item.activation_blockers) for item in candidates):
        raise ExternalIngestionError("The review contains blocked candidates. Inspect the dry-run reasons.")
    operation = _stage if mode == "stage" else _activate
    now = datetime.now(timezone.utc)
    stats = {"mode": mode, "inserted": 0, "updated": 0, "activated": 0, "unchanged": 0}
    for candidate in candidates:
        stats[operation(session, candidate, now)] += 1
    session.flush()
    return stats


def write_catalogue(candidates, *, target_db, mode):
    """Validate the effective write target and serialize with the existing demo seeder."""
    url = load_ingestion_database_url()
    if not target_db or url.database != target_db or url.username != INGESTION_ROLE:
        raise ExternalIngestionError("The ingestion URL must use the ingestion role and explicit target database.")
    with _managed_engine(url) as engine, Session(engine) as session, session.begin():
        target = _validate_target_and_schema(session, expected_target_db=target_db, require_target_db=True)
        login = session.execute(text("SELECT session_user")).scalar_one()
        if target["role"] != INGESTION_ROLE or login != INGESTION_ROLE:
            raise ExternalIngestionError("The effective login and role must be the ingestion role.")
        session.execute(text("SET LOCAL search_path TO public, pg_catalog"))
        session.execute(select(func.pg_advisory_xact_lock(_DEMO_SEED_ADVISORY_LOCK_ID)))
        return apply_catalogue(session, candidates, mode=mode)
