"""Initial PostgreSQL schema for TechWisee (Phase 2.2 Step 4B).

Revision ID: 0001_initial_postgresql_schema
Revises: None
Create Date: 2026-12-04

Creates:
- Schema-qualified `public.fn_is_valid_gs1_gtin14(CHAR(14))` check-digit function.
- All 12 approved relational + JSONB tables with composite foreign keys, partial
  unique indexes, verification evidence gates, granularity-scoped historical
  deduplication, and honest nullable defaults.

Note: Never use Alembic `downgrade` as a routine demo-data rollback mechanism.
DDL downgrades apply strictly to disposable development/test databases.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from backend.db.models import DROP_GTIN_CHECK_FUNCTION_SQL, GTIN_CHECK_FUNCTION_SQL

revision: str = "0001_initial_postgresql_schema"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Install schema-qualified GS1 GTIN-14 check-digit validation helper
    op.execute(GTIN_CHECK_FUNCTION_SQL)

    # 2. Core reference & taxonomy tables
    op.create_table(
        "categories",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("slug", sa.String(length=48), nullable=False),
        sa.Column("display_order", sa.SmallInteger(), nullable=False),
        sa.Column("active_schema_version", sa.String(length=32), nullable=False),
        sa.Column("detailed_normalization", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("length(btrim(id)) > 0", name="id_nonempty"),
        sa.CheckConstraint("display_order > 0", name="order_positive"),
        sa.PrimaryKeyConstraint("id", name="pk_categories"),
        sa.UniqueConstraint("display_order", name="uq_categories_display_order"),
        sa.UniqueConstraint("slug", name="uq_categories_slug"),
    )

    op.create_table(
        "brands",
        sa.Column("id", sa.Integer(), sa.Identity(always=True), nullable=False),
        sa.Column("slug", sa.String(length=64), nullable=False),
        sa.Column("canonical_name", sa.String(length=80), nullable=False),
        sa.Column(
            "normalized_name",
            sa.String(length=80),
            sa.Computed("lower(btrim(canonical_name))", persisted=True),
            nullable=False,
        ),
        sa.Column("aliases", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("length(btrim(canonical_name)) > 0", name="name_nonempty"),
        sa.CheckConstraint("jsonb_typeof(aliases) = 'array'", name="aliases_array"),
        sa.PrimaryKeyConstraint("id", name="pk_brands"),
        sa.UniqueConstraint("canonical_name", name="uq_brands_canonical_name"),
        sa.UniqueConstraint("normalized_name", name="uq_brands_normalized_name"),
        sa.UniqueConstraint("slug", name="uq_brands_slug"),
    )
    op.create_index("ix_brands_aliases_gin", "brands", ["aliases"], unique=False, postgresql_using="gin")

    op.create_table(
        "data_sources",
        sa.Column("id", sa.Integer(), sa.Identity(always=True), nullable=False),
        sa.Column("source_key", sa.String(length=80), nullable=False),
        sa.Column("display_name", sa.String(length=160), nullable=False),
        sa.Column("source_kind", sa.String(length=32), nullable=False),
        sa.Column("default_data_origin", sa.String(length=16), nullable=False),
        sa.Column("trust_tier", sa.String(length=24), server_default=sa.text("'unverified'"), nullable=False),
        sa.Column("base_url", sa.Text(), nullable=True),
        sa.Column("license_notes", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "source_kind IN ('demo_seed', 'workbook_import', 'manufacturer_feed', 'retailer_api', 'licensed_dataset', 'manual_curation')",
            name="source_kind",
        ),
        sa.CheckConstraint("default_data_origin IN ('demo', 'external', 'editorial')", name="default_data_origin"),
        sa.CheckConstraint("trust_tier IN ('unverified', 'provisional', 'verified_feed', 'official_oem')", name="trust_tier"),
        sa.PrimaryKeyConstraint("id", name="pk_data_sources"),
        sa.UniqueConstraint("source_key", name="uq_data_sources_source_key"),
    )
    op.create_index("ix_ds_kind_active", "data_sources", ["source_kind", "is_active"], unique=False)

    op.create_table(
        "retailers",
        sa.Column("id", sa.Integer(), sa.Identity(always=True), nullable=False),
        sa.Column("slug", sa.String(length=48), nullable=False),
        sa.Column("display_name", sa.String(length=80), nullable=False),
        sa.Column("country_code", sa.CHAR(length=2), server_default=sa.text("'IN'"), nullable=False),
        sa.Column("default_currency", sa.CHAR(length=3), server_default=sa.text("'INR'"), nullable=False),
        sa.Column("domain", sa.String(length=120), nullable=True),
        sa.Column("integration_mode", sa.String(length=32), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("default_currency = 'INR'", name="inr_only"),
        sa.CheckConstraint(
            "integration_mode IN ('demo', 'authorized_api', 'affiliate_feed', 'manual_verified')",
            name="integration_mode",
        ),
        sa.CheckConstraint("country_code ~ '^[A-Z]{2}$'", name="country_iso2"),
        sa.PrimaryKeyConstraint("id", name="pk_retailers"),
        sa.UniqueConstraint("display_name", name="uq_retailers_display_name"),
        sa.UniqueConstraint("slug", name="uq_retailers_slug"),
    )

    op.create_table(
        "product_families",
        sa.Column("id", sa.String(length=80), nullable=False),
        sa.Column("category_id", sa.String(length=32), nullable=False),
        sa.Column("brand_id", sa.Integer(), nullable=False),
        sa.Column("family_name", sa.String(length=160), nullable=False),
        sa.Column("normalized_name", sa.String(length=160), nullable=False),
        sa.Column("series_code", sa.String(length=80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("length(btrim(family_name)) > 0", name="family_name_nonempty"),
        sa.ForeignKeyConstraint(["brand_id"], ["brands.id"], name="fk_product_families_brand_id_brands", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["category_id"], ["categories.id"], name="fk_product_families_category_id_categories", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_product_families"),
        sa.UniqueConstraint("category_id", "brand_id", "normalized_name", name="uq_pf_cat_brand_norm"),
        sa.UniqueConstraint("id", "category_id", "brand_id", name="uq_pf_id_cat_brand"),
    )
    op.create_index("ix_pf_brand_category", "product_families", ["brand_id", "category_id"], unique=False)

    op.create_table(
        "ingestion_runs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("run_key", sa.String(length=160), nullable=False),
        sa.Column("run_type", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=28), nullable=False),
        sa.Column("strict_mode", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("schema_version", sa.String(length=32), nullable=False),
        sa.Column("source_filename", sa.String(length=255), nullable=True),
        sa.Column("source_sheet", sa.String(length=128), nullable=True),
        sa.Column("source_checksum_sha256", sa.CHAR(length=64), nullable=True),
        sa.Column("records_processed", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("records_inserted", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("records_updated", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("records_quarantined", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("records_rejected", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("summary_json", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "run_type IN ('demo_seed', 'workbook_normalization', 'catalog_sync', 'offer_refresh', 'history_backfill', 'manual_patch')",
            name="run_type",
        ),
        sa.CheckConstraint(
            "status IN ('running', 'completed', 'completed_with_warnings', 'failed', 'rolled_back')",
            name="status",
        ),
        sa.CheckConstraint(
            "records_processed >= 0 AND records_inserted >= 0 AND records_updated >= 0 AND records_quarantined >= 0 AND records_rejected >= 0",
            name="counts_non_negative",
        ),
        sa.CheckConstraint("jsonb_typeof(summary_json) = 'object'", name="summary_object"),
        sa.CheckConstraint("finished_at IS NULL OR finished_at >= started_at", name="time_order"),
        sa.ForeignKeyConstraint(["source_id"], ["data_sources.id"], name="fk_ingestion_runs_source_id_data_sources", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_ingestion_runs"),
        sa.UniqueConstraint("run_key", name="uq_ingestion_runs_run_key"),
    )
    op.create_index("ix_ir_source_started", "ingestion_runs", ["source_id", sa.text("started_at DESC")], unique=False)
    op.create_index(
        "ix_ir_checksum",
        "ingestion_runs",
        ["source_checksum_sha256"],
        unique=False,
        postgresql_where=sa.text("source_checksum_sha256 IS NOT NULL"),
    )

    # 3. Authoritative variants
    op.create_table(
        "product_variants",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("family_id", sa.String(length=80), nullable=False),
        sa.Column("category_id", sa.String(length=32), nullable=False),
        sa.Column("brand_id", sa.Integer(), nullable=False),
        sa.Column("primary_source_id", sa.Integer(), nullable=False),
        sa.Column("created_by_run_id", sa.BigInteger(), nullable=True),
        sa.Column("last_ingestion_run_id", sa.BigInteger(), nullable=True),
        sa.Column("model", sa.String(length=180), nullable=False),
        sa.Column("full_name", sa.String(length=240), nullable=False),
        sa.Column("manufacturer_model_number", sa.String(length=80), nullable=True),
        sa.Column("mpn", sa.String(length=80), nullable=True),
        sa.Column("gtin_14", sa.CHAR(length=14), nullable=True),
        sa.Column("gtin_raw", sa.String(length=14), nullable=True),
        sa.Column("gtin_format", sa.String(length=8), nullable=True),
        sa.Column("region_code", sa.String(length=16), nullable=True),
        sa.Column("variant_label", sa.String(length=200), nullable=True),
        sa.Column("internal_dedup_key", sa.String(length=255), nullable=False),
        sa.Column("signature_completeness", sa.String(length=24), server_default=sa.text("'ambiguous'"), nullable=False),
        sa.Column("variant_identity_status", sa.String(length=28), server_default=sa.text("'unverified'"), nullable=False),
        sa.Column("description", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("image_path", sa.String(length=255), nullable=False),
        sa.Column("purchase_url", sa.Text(), nullable=True),
        sa.Column("highlights", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("caveats", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("reference_price_amount", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("reference_price_currency", sa.CHAR(length=3), nullable=True),
        sa.Column("reference_price_type", sa.String(length=32), nullable=True),
        sa.Column("reference_price_origin", sa.String(length=16), nullable=True),
        sa.Column("reference_price_verification", sa.String(length=16), server_default=sa.text("'unverified'"), nullable=False),
        sa.Column("rating", sa.Numeric(precision=3, scale=2), nullable=True),
        sa.Column("review_count", sa.Integer(), nullable=True),
        sa.Column("rating_origin", sa.String(length=16), nullable=True),
        sa.Column("rating_verification", sa.String(length=16), server_default=sa.text("'unverified'"), nullable=False),
        sa.Column("is_demo", sa.Boolean(), nullable=False),
        sa.Column("data_origin", sa.String(length=16), nullable=False),
        sa.Column("lifecycle_status", sa.String(length=24), server_default=sa.text("'unknown'"), nullable=False),
        sa.Column("spec_verification", sa.String(length=16), server_default=sa.text("'unverified'"), nullable=False),
        sa.Column("schema_version", sa.String(length=32), nullable=False),
        sa.Column("schema_normalization_level", sa.String(length=32), nullable=False),
        sa.Column("capabilities", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("objective_specs", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("spec_field_states", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("migration_meta", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("catalog_position", sa.Integer(), nullable=True),
        sa.Column("is_active_in_catalog", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("last_updated", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("length(btrim(id)) > 0", name="id_nonempty"),
        sa.CheckConstraint("gtin_14 IS NULL OR public.fn_is_valid_gs1_gtin14(gtin_14)", name="gtin14_checksum"),
        sa.CheckConstraint(
            "(gtin_14 IS NULL AND gtin_format IS NULL AND gtin_raw IS NULL) OR (gtin_14 IS NOT NULL AND gtin_format IN ('GTIN-8', 'UPC-12', 'EAN-13', 'GTIN-14'))",
            name="gtin_format_consistency",
        ),
        sa.CheckConstraint("signature_completeness IN ('complete', 'partial_missing_specs', 'ambiguous')", name="signature_completeness"),
        sa.CheckConstraint(
            "variant_identity_status IN ('unverified', 'unverified_demo', 'provisional_spec_match', 'verified_exact_variant', 'ambiguous')",
            name="variant_identity_status",
        ),
        sa.CheckConstraint("reference_price_amount IS NULL OR reference_price_amount > 0", name="reference_price_positive"),
        sa.CheckConstraint(
            "(reference_price_amount IS NULL AND reference_price_currency IS NULL) OR (reference_price_amount IS NOT NULL AND reference_price_currency = 'INR')",
            name="reference_price_inr_only",
        ),
        sa.CheckConstraint(
            "reference_price_type IS NULL OR reference_price_type IN ('demo_reference', 'importer_estimate', 'official_mrp', 'unverified_list')",
            name="reference_price_type",
        ),
        sa.CheckConstraint(
            "reference_price_origin IS NULL OR reference_price_origin IN ('demo', 'external', 'editorial')",
            name="reference_price_origin",
        ),
        sa.CheckConstraint("reference_price_verification IN ('unverified', 'verified', 'stale')", name="reference_price_verification"),
        sa.CheckConstraint("rating IS NULL OR (rating >= 0 AND rating <= 5)", name="rating_range"),
        sa.CheckConstraint("review_count IS NULL OR review_count >= 0", name="review_count_non_negative"),
        sa.CheckConstraint(
            "(rating IS NULL AND rating_origin IS NULL) OR (rating IS NOT NULL AND rating_origin IN ('demo', 'external', 'editorial'))",
            name="rating_origin_consistency",
        ),
        sa.CheckConstraint("rating_verification IN ('unverified', 'verified', 'stale')", name="rating_verification"),
        sa.CheckConstraint("data_origin IN ('demo', 'external', 'editorial')", name="data_origin"),
        sa.CheckConstraint("lifecycle_status IN ('unknown', 'announced', 'active', 'discontinued', 'regional_import')", name="lifecycle_status"),
        sa.CheckConstraint("spec_verification IN ('unverified', 'verified', 'stale')", name="spec_verification"),
        sa.CheckConstraint("jsonb_typeof(highlights) = 'array'", name="highlights_array"),
        sa.CheckConstraint("jsonb_typeof(caveats) = 'array'", name="caveats_array"),
        sa.CheckConstraint("jsonb_typeof(capabilities) = 'object'", name="capabilities_object"),
        sa.CheckConstraint("jsonb_typeof(objective_specs) = 'object'", name="objective_specs_object"),
        sa.CheckConstraint("jsonb_typeof(spec_field_states) = 'object'", name="spec_field_states_object"),
        sa.CheckConstraint("jsonb_typeof(migration_meta) = 'object'", name="migration_meta_object"),
        sa.CheckConstraint(
            "NOT is_demo OR (data_origin = 'demo' AND spec_verification = 'unverified' AND variant_identity_status IN ('unverified_demo', 'ambiguous') AND reference_price_verification = 'unverified' AND rating_verification = 'unverified')",
            name="demo_honesty_guard",
        ),
        sa.CheckConstraint(
            "NOT ((capabilities->>'is_battery_powered') = 'false' AND (objective_specs->>'battery_hours') IS NOT NULL)",
            name="no_battery_sentinel",
        ),
        sa.ForeignKeyConstraint(["brand_id"], ["brands.id"], name="fk_product_variants_brand_id_brands", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["category_id"], ["categories.id"], name="fk_product_variants_category_id_categories", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_run_id"], ["ingestion_runs.id"], name="fk_product_variants_created_by_run_id_ingestion_runs", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["family_id", "category_id", "brand_id"], ["product_families.id", "product_families.category_id", "product_families.brand_id"], name="fk_pv_family_cat_brand", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["last_ingestion_run_id"], ["ingestion_runs.id"], name="fk_product_variants_last_ingestion_run_id_ingestion_runs", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["primary_source_id"], ["data_sources.id"], name="fk_product_variants_primary_source_id_data_sources", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_product_variants"),
        sa.UniqueConstraint("id", "category_id", name="uq_pv_id_cat"),
    )
    op.create_index("ix_pv_active_cat_order", "product_variants", ["is_active_in_catalog", "category_id", "catalog_position", "id"], unique=False)
    op.create_index("ix_pv_category_brand_active", "product_variants", ["category_id", "brand_id"], unique=False, postgresql_where=sa.text("is_active_in_catalog"))
    op.create_index("uq_pv_gtin14", "product_variants", ["gtin_14"], unique=True, postgresql_where=sa.text("gtin_14 IS NOT NULL"))
    op.create_index("uq_pv_complete_dedup", "product_variants", ["category_id", "family_id", "internal_dedup_key"], unique=True, postgresql_where=sa.text("signature_completeness = 'complete'"))
    op.create_index("uq_pv_catalog_position", "product_variants", ["catalog_position"], unique=True, postgresql_where=sa.text("catalog_position IS NOT NULL"))
    op.create_index("ix_pv_brand_model_num", "product_variants", ["brand_id", "manufacturer_model_number"], unique=False, postgresql_where=sa.text("manufacturer_model_number IS NOT NULL"))
    op.create_index("ix_pv_brand_mpn", "product_variants", ["brand_id", "mpn"], unique=False, postgresql_where=sa.text("mpn IS NOT NULL"))
    op.create_index("ix_pv_objective_specs_gin", "product_variants", ["objective_specs"], unique=False, postgresql_using="gin", postgresql_ops={"objective_specs": "jsonb_path_ops"})
    op.create_index("ix_pv_capabilities_gin", "product_variants", ["capabilities"], unique=False, postgresql_using="gin", postgresql_ops={"capabilities": "jsonb_path_ops"})

    # 4. Quarantine audit & conflict queue
    op.create_table(
        "quarantine_records",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("entity_scope", sa.String(length=32), nullable=False),
        sa.Column("variant_id", sa.String(length=64), nullable=True),
        sa.Column("category_id", sa.String(length=32), nullable=True),
        sa.Column("brand_id", sa.Integer(), nullable=True),
        sa.Column("retailer_id", sa.Integer(), nullable=True),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("created_by_run_id", sa.BigInteger(), nullable=True),
        sa.Column("ingestion_run_id", sa.BigInteger(), nullable=True),
        sa.Column("conflict_dedup_key", sa.String(length=220), nullable=False),
        sa.Column("status", sa.String(length=24), server_default=sa.text("'quarantined'"), nullable=False),
        sa.Column("conflict_type", sa.String(length=48), nullable=False),
        sa.Column("conflicting_fields", postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'::text[]"), nullable=False),
        sa.Column("conflict_reason", sa.Text(), nullable=False),
        sa.Column("confidence_score", sa.Numeric(precision=4, scale=3), nullable=True),
        sa.Column("catalog_configuration", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("incoming_configuration", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("original_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("data_origin", sa.String(length=16), nullable=False),
        sa.Column("quarantined_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by", sa.String(length=100), nullable=True),
        sa.Column("resolution_notes", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "entity_scope IN ('product_variant', 'offer_bundle', 'offer', 'price_history_series', 'spec_conflict', 'ingestion_row')",
            name="entity_scope",
        ),
        sa.CheckConstraint(
            "status IN ('quarantined', 'pending_review', 'resolved_linked', 'resolved_new_variant', 'dismissed', 'superseded')",
            name="status",
        ),
        sa.CheckConstraint("confidence_score IS NULL OR (confidence_score >= 0 AND confidence_score <= 1)", name="confidence_range"),
        sa.CheckConstraint("data_origin IN ('demo', 'external', 'editorial')", name="data_origin"),
        sa.CheckConstraint("length(btrim(conflict_dedup_key)) > 0", name="dedup_key_nonempty"),
        sa.ForeignKeyConstraint(["brand_id"], ["brands.id"], name="fk_quarantine_records_brand_id_brands", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["category_id"], ["categories.id"], name="fk_quarantine_records_category_id_categories", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_run_id"], ["ingestion_runs.id"], name="fk_quarantine_records_created_by_run_id_ingestion_runs", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["ingestion_run_id"], ["ingestion_runs.id"], name="fk_quarantine_records_ingestion_run_id_ingestion_runs", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["retailer_id"], ["retailers.id"], name="fk_quarantine_records_retailer_id_retailers", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_id"], ["data_sources.id"], name="fk_quarantine_records_source_id_data_sources", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["variant_id"], ["product_variants.id"], name="fk_quarantine_records_variant_id_product_variants", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name="pk_quarantine_records"),
        sa.UniqueConstraint("id", "variant_id", "entity_scope", name="uq_qr_id_var_scope"),
    )
    op.create_index(
        "uq_qr_open_dedup",
        "quarantine_records",
        ["conflict_dedup_key"],
        unique=True,
        postgresql_where=sa.text("status IN ('quarantined', 'pending_review')"),
    )
    op.create_index(
        "ix_qr_variant_open",
        "quarantine_records",
        ["variant_id", "entity_scope", "quarantined_at", "id"],
        unique=False,
        postgresql_where=sa.text("status IN ('quarantined', 'pending_review')"),
    )
    op.create_index(
        "ix_qr_status_scope_time",
        "quarantine_records",
        ["status", "entity_scope", sa.text("quarantined_at DESC")],
        unique=False,
    )

    # 5. Structured product evaluations (non-personalized)
    op.create_table(
        "product_evaluations",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("variant_id", sa.String(length=64), nullable=False),
        sa.Column("category_id", sa.String(length=32), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("created_by_run_id", sa.BigInteger(), nullable=True),
        sa.Column("ingestion_run_id", sa.BigInteger(), nullable=True),
        sa.Column("metric_key", sa.String(length=48), nullable=False),
        sa.Column("metric_value", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("scale_label", sa.String(length=24), nullable=True),
        sa.Column("scale_min", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("scale_max", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("scale_note", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("metric_status", sa.String(length=20), nullable=False),
        sa.Column("scoring_version", sa.String(length=32), nullable=False),
        sa.Column("evaluation_origin", sa.String(length=32), nullable=False),
        sa.Column("verification_status", sa.String(length=16), server_default=sa.text("'unverified'"), nullable=False),
        sa.Column("is_independent_benchmark", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("source_note", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("evidence_url", sa.Text(), nullable=True),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("metric_status IN ('present', 'missing', 'not_applicable')", name="metric_status"),
        sa.CheckConstraint(
            "(metric_status = 'present' AND metric_value IS NOT NULL) OR (metric_status <> 'present' AND metric_value IS NULL)",
            name="metric_value_matches_status",
        ),
        sa.CheckConstraint(
            "evaluation_origin IN ('demo_editorial', 'editorial_review', 'lab_benchmark', 'derived_heuristic')",
            name="evaluation_origin",
        ),
        sa.CheckConstraint("verification_status IN ('unverified', 'verified', 'stale')", name="verification_status"),
        sa.CheckConstraint("scale_min IS NULL OR scale_max IS NULL OR scale_min < scale_max", name="scale_range_order"),
        sa.CheckConstraint("metric_value IS NULL OR scale_min IS NULL OR metric_value >= scale_min", name="metric_value_above_min"),
        sa.CheckConstraint("metric_value IS NULL OR scale_max IS NULL OR metric_value <= scale_max", name="metric_value_below_max"),
        sa.CheckConstraint(
            "evaluation_origin <> 'demo_editorial' OR (NOT is_independent_benchmark AND verification_status = 'unverified')",
            name="demo_editorial_guard",
        ),
        sa.CheckConstraint("verification_status <> 'verified' OR evaluated_at IS NOT NULL", name="verified_requires_evaluated_at"),
        sa.ForeignKeyConstraint(["category_id"], ["categories.id"], name="fk_product_evaluations_category_id_categories", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_run_id"], ["ingestion_runs.id"], name="fk_product_evaluations_created_by_run_id_ingestion_runs", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["ingestion_run_id"], ["ingestion_runs.id"], name="fk_product_evaluations_ingestion_run_id_ingestion_runs", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_id"], ["data_sources.id"], name="fk_product_evaluations_source_id_data_sources", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["variant_id", "category_id"], ["product_variants.id", "product_variants.category_id"], name="fk_pe_variant_cat", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_product_evaluations"),
    )
    op.create_index(
        "uq_pe_active_metric_source",
        "product_evaluations",
        ["variant_id", "metric_key", "scoring_version", "evaluation_origin", "source_id"],
        unique=True,
        postgresql_where=sa.text("is_active"),
    )
    op.create_index(
        "ix_pe_variant_active_version",
        "product_evaluations",
        ["variant_id", "scoring_version"],
        unique=False,
        postgresql_where=sa.text("is_active"),
    )

    # 6. Retailer offers & immutable historical price observations
    op.create_table(
        "retailer_offers",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("variant_id", sa.String(length=64), nullable=False),
        sa.Column("retailer_id", sa.Integer(), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("created_by_run_id", sa.BigInteger(), nullable=True),
        sa.Column("ingestion_run_id", sa.BigInteger(), nullable=True),
        sa.Column("quarantine_record_id", sa.BigInteger(), nullable=True),
        sa.Column("quarantine_entity_scope", sa.String(length=32), nullable=True),
        sa.Column("retailer_listing_id", sa.String(length=128), nullable=False),
        sa.Column("retailer_sku", sa.String(length=80), nullable=True),
        sa.Column("listing_url", sa.Text(), nullable=False),
        sa.Column("offer_scope", sa.String(length=24), nullable=False),
        sa.Column("seller_id_external", sa.String(length=80), nullable=True),
        sa.Column("seller_name", sa.String(length=120), nullable=True),
        sa.Column(
            "seller_dedup_key",
            sa.String(length=130),
            sa.Computed(
                "CASE WHEN offer_scope = 'platform_selected' THEN '__platform__' "
                "WHEN seller_id_external IS NOT NULL AND btrim(seller_id_external) <> '' "
                "THEN 'id:' || lower(btrim(seller_id_external)) "
                "WHEN seller_name IS NOT NULL AND btrim(seller_name) <> '' "
                "THEN 'name:' || lower(btrim(seller_name)) "
                "ELSE '__invalid_seller__' END",
                persisted=True,
            ),
            nullable=False,
        ),
        sa.Column("item_condition", sa.String(length=24), server_default=sa.text("'unknown'"), nullable=False),
        sa.Column("variant_config_fingerprint", sa.String(length=160), nullable=True),
        sa.Column("price_amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("original_price_amount", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("currency", sa.CHAR(length=3), server_default=sa.text("'INR'"), nullable=False),
        sa.Column("discount_verified", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("availability_status", sa.String(length=24), server_default=sa.text("'unknown'"), nullable=False),
        sa.Column("availability_label", sa.String(length=64), server_default=sa.text("'Unknown'"), nullable=False),
        sa.Column(
            "is_available",
            sa.Boolean(),
            sa.Computed("availability_status IN ('in_stock', 'limited_stock')", persisted=True),
            nullable=False,
        ),
        sa.Column("is_demo", sa.Boolean(), nullable=False),
        sa.Column("data_origin", sa.String(length=16), nullable=False),
        sa.Column("offer_verification", sa.String(length=16), server_default=sa.text("'unverified'"), nullable=False),
        sa.Column("variant_match_confidence", sa.String(length=24), server_default=sa.text("'unconfirmed'"), nullable=False),
        sa.Column("match_evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("is_quarantined", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("check_status", sa.String(length=24), nullable=True),
        sa.Column("consecutive_failures", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("last_error_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_payload_hash", sa.CHAR(length=64), nullable=True),
        sa.Column("source_reported_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ingested_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("is_archived", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("currency = 'INR'", name="inr_only"),
        sa.CheckConstraint("price_amount > 0 AND (original_price_amount IS NULL OR original_price_amount > 0)", name="price_positive"),
        sa.CheckConstraint("offer_scope IN ('platform_selected', 'marketplace_seller')", name="offer_scope"),
        sa.CheckConstraint(
            "(offer_scope = 'platform_selected' AND seller_id_external IS NULL AND seller_name IS NULL) OR "
            "(offer_scope = 'marketplace_seller' AND ((seller_id_external IS NOT NULL AND length(btrim(seller_id_external)) > 0) OR (seller_name IS NOT NULL AND length(btrim(seller_name)) > 0)))",
            name="seller_identity_consistency",
        ),
        sa.CheckConstraint("item_condition IN ('new', 'refurbished', 'open_box', 'used', 'unknown')", name="item_condition"),
        sa.CheckConstraint("availability_status IN ('in_stock', 'limited_stock', 'out_of_stock', 'unavailable', 'unknown')", name="availability_status"),
        sa.CheckConstraint("data_origin IN ('demo', 'external', 'editorial')", name="data_origin"),
        sa.CheckConstraint("offer_verification IN ('verified', 'unverified', 'stale', 'unavailable')", name="offer_verification"),
        sa.CheckConstraint("variant_match_confidence IN ('unconfirmed', 'weak_match', 'spec_matched', 'exact_verified', 'conflicting', 'demo_illustrative')", name="variant_match_confidence"),
        sa.CheckConstraint("check_status IS NULL OR check_status IN ('ok', 'unchanged', 'fetch_failed', 'timeout', 'unavailable', 'mismatch')", name="check_status"),
        sa.CheckConstraint("consecutive_failures >= 0", name="failures_non_negative"),
        sa.CheckConstraint("last_verified_at IS NULL OR NOT is_demo", name="verified_ts_not_demo"),
        sa.CheckConstraint("last_verified_at IS NULL OR (last_checked_at IS NOT NULL AND last_checked_at >= last_verified_at)", name="timestamp_ordering"),
        sa.CheckConstraint("(NOT is_archived AND archived_at IS NULL) OR (is_archived AND archived_at IS NOT NULL)", name="archived_timestamp_consistency"),
        sa.CheckConstraint(
            "NOT is_demo OR (data_origin = 'demo' AND offer_verification = 'unverified' AND variant_match_confidence = 'demo_illustrative' AND discount_verified = false AND last_checked_at IS NULL AND last_verified_at IS NULL)",
            name="demo_honesty_guard",
        ),
        sa.CheckConstraint("variant_match_confidence <> 'demo_illustrative' OR is_demo", name="demo_match_confidence_only_demo"),
        sa.CheckConstraint(
            "offer_verification <> 'verified' OR ("
            "NOT is_demo AND NOT is_quarantined AND NOT is_archived "
            "AND variant_match_confidence IN ('spec_matched', 'exact_verified') "
            "AND last_checked_at IS NOT NULL AND last_verified_at IS NOT NULL "
            "AND last_checked_at >= last_verified_at "
            "AND match_evidence IS NOT NULL AND jsonb_typeof(match_evidence) = 'object' "
            "AND match_evidence ? 'match_method' AND length(btrim(match_evidence->>'match_method')) > 0 "
            "AND match_evidence ? 'evidence_source' AND length(btrim(match_evidence->>'evidence_source')) > 0"
            ")",
            name="verified_offer_evidence_gate",
        ),
        sa.CheckConstraint(
            "NOT (offer_verification = 'verified' AND variant_match_confidence = 'spec_matched') OR ("
            "variant_config_fingerprint IS NOT NULL AND length(btrim(variant_config_fingerprint)) > 0 "
            "AND (match_evidence->>'spec_completeness') = 'complete' "
            "AND (match_evidence->>'is_exact_config_verified') = 'true' "
            "AND jsonb_typeof(match_evidence->'matched_specs') = 'object' "
            "AND (match_evidence->'matched_specs') <> '{}'::jsonb"
            ")",
            name="spec_matched_verified_config_guard",
        ),
        sa.CheckConstraint(
            "NOT (offer_verification = 'verified' AND variant_match_confidence = 'exact_verified') OR ("
            "(match_evidence ? 'matched_identifier') AND length(btrim(match_evidence->>'matched_identifier')) > 0"
            ")",
            name="exact_verified_identifier_guard",
        ),
        sa.CheckConstraint(
            "NOT discount_verified OR (NOT is_demo AND offer_verification = 'verified' AND original_price_amount IS NOT NULL AND original_price_amount > price_amount)",
            name="discount_verified_guard",
        ),
        sa.CheckConstraint(
            "(NOT is_quarantined AND quarantine_record_id IS NULL AND quarantine_entity_scope IS NULL) OR "
            "(is_quarantined AND quarantine_record_id IS NOT NULL AND quarantine_entity_scope IN ('offer', 'offer_bundle'))",
            name="quarantine_scope_consistency",
        ),
        sa.ForeignKeyConstraint(["created_by_run_id"], ["ingestion_runs.id"], name="fk_retailer_offers_created_by_run_id_ingestion_runs", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["ingestion_run_id"], ["ingestion_runs.id"], name="fk_retailer_offers_ingestion_run_id_ingestion_runs", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["quarantine_record_id", "variant_id", "quarantine_entity_scope"], ["quarantine_records.id", "quarantine_records.variant_id", "quarantine_records.entity_scope"], name="fk_ro_quarantine_scope", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["retailer_id"], ["retailers.id"], name="fk_retailer_offers_retailer_id_retailers", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_id"], ["data_sources.id"], name="fk_retailer_offers_source_id_data_sources", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["variant_id"], ["product_variants.id"], name="fk_retailer_offers_variant_id_product_variants", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_retailer_offers"),
        sa.UniqueConstraint("id", "variant_id", "retailer_id", name="uq_ro_id_var_ret"),
    )
    op.create_index(
        "uq_ro_listing_seller_cond_cfg",
        "retailer_offers",
        ["retailer_id", "retailer_listing_id", "seller_dedup_key", "item_condition", sa.text("COALESCE(variant_config_fingerprint, '')"), "is_quarantined"],
        unique=True,
        postgresql_where=sa.text("NOT is_archived"),
    )
    op.create_index("ix_ro_variant_active_price", "retailer_offers", ["variant_id", "price_amount"], unique=False, postgresql_where=sa.text("NOT is_quarantined AND NOT is_archived"))
    op.create_index("ix_ro_verified_staleness", "retailer_offers", ["last_verified_at"], unique=False, postgresql_where=sa.text("offer_verification = 'verified' AND NOT is_quarantined AND NOT is_archived"))
    op.create_index("ix_ro_variant_quarantined", "retailer_offers", ["variant_id"], unique=False, postgresql_where=sa.text("is_quarantined"))

    op.create_table(
        "price_observations",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("variant_id", sa.String(length=64), nullable=False),
        sa.Column("retailer_id", sa.Integer(), nullable=True),
        sa.Column("retailer_offer_id", sa.BigInteger(), nullable=True),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("created_by_run_id", sa.BigInteger(), nullable=True),
        sa.Column("ingestion_run_id", sa.BigInteger(), nullable=True),
        sa.Column("quarantine_record_id", sa.BigInteger(), nullable=True),
        sa.Column("quarantine_entity_scope", sa.String(length=32), nullable=True),
        sa.Column("retailer_listing_id_snapshot", sa.String(length=128), nullable=True),
        sa.Column("seller_id_external_snapshot", sa.String(length=80), nullable=True),
        sa.Column("seller_name_snapshot", sa.String(length=120), nullable=True),
        sa.Column(
            "seller_dedup_key",
            sa.String(length=130),
            sa.Computed(
                "CASE WHEN seller_id_external_snapshot IS NOT NULL AND btrim(seller_id_external_snapshot) <> '' "
                "THEN 'id:' || lower(btrim(seller_id_external_snapshot)) "
                "WHEN seller_name_snapshot IS NOT NULL AND btrim(seller_name_snapshot) <> '' "
                "THEN 'name:' || lower(btrim(seller_name_snapshot)) "
                "ELSE '__platform__' END",
                persisted=True,
            ),
            nullable=False,
        ),
        sa.Column("variant_config_fingerprint_snapshot", sa.String(length=160), nullable=True),
        sa.Column("item_condition", sa.String(length=24), server_default=sa.text("'unknown'"), nullable=False),
        sa.Column("price_type", sa.String(length=24), nullable=False),
        sa.Column("observed_price_amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("original_price_amount", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("currency", sa.CHAR(length=3), server_default=sa.text("'INR'"), nullable=False),
        sa.Column("observation_granularity", sa.String(length=16), nullable=False),
        sa.Column("observed_date", sa.Date(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ingested_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("is_demo", sa.Boolean(), nullable=False),
        sa.Column("data_origin", sa.String(length=16), nullable=False),
        sa.Column("verification_status", sa.String(length=16), server_default=sa.text("'unverified'"), nullable=False),
        sa.Column("is_quarantined", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.CheckConstraint("currency = 'INR'", name="inr_only"),
        sa.CheckConstraint("observed_price_amount > 0 AND (original_price_amount IS NULL OR original_price_amount > 0)", name="price_positive"),
        sa.CheckConstraint("retailer_offer_id IS NULL OR retailer_id IS NOT NULL", name="offer_requires_retailer"),
        sa.CheckConstraint("item_condition IN ('new', 'refurbished', 'open_box', 'used', 'unknown')", name="item_condition"),
        sa.CheckConstraint("price_type IN ('listing', 'deal_promo', 'mrp', 'demo_reference', 'importer_estimate')", name="price_type"),
        sa.CheckConstraint("observation_granularity IN ('month', 'date', 'timestamp')", name="observation_granularity"),
        sa.CheckConstraint("observation_granularity <> 'month' OR EXTRACT(DAY FROM observed_date) = 1", name="month_granularity_first_day"),
        sa.CheckConstraint(
            "(observation_granularity IN ('month', 'date') AND observed_at IS NULL) OR (observation_granularity = 'timestamp' AND observed_at IS NOT NULL)",
            name="timestamp_honesty",
        ),
        sa.CheckConstraint("data_origin IN ('demo', 'external', 'editorial')", name="data_origin"),
        sa.CheckConstraint("verification_status IN ('verified', 'unverified', 'stale')", name="verification_status"),
        sa.CheckConstraint("NOT is_demo OR (data_origin = 'demo' AND verification_status = 'unverified')", name="demo_unverified_guard"),
        sa.CheckConstraint(
            "(NOT is_quarantined AND quarantine_record_id IS NULL AND quarantine_entity_scope IS NULL) OR "
            "(is_quarantined AND quarantine_record_id IS NOT NULL AND quarantine_entity_scope = 'price_history_series')",
            name="quarantine_scope_consistency",
        ),
        sa.ForeignKeyConstraint(["created_by_run_id"], ["ingestion_runs.id"], name="fk_price_observations_created_by_run_id_ingestion_runs", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["ingestion_run_id"], ["ingestion_runs.id"], name="fk_price_observations_ingestion_run_id_ingestion_runs", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["quarantine_record_id", "variant_id", "quarantine_entity_scope"], ["quarantine_records.id", "quarantine_records.variant_id", "quarantine_records.entity_scope"], name="fk_po_quarantine_scope", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["retailer_id"], ["retailers.id"], name="fk_price_observations_retailer_id_retailers", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["retailer_offer_id", "variant_id", "retailer_id"], ["retailer_offers.id", "retailer_offers.variant_id", "retailer_offers.retailer_id"], name="fk_po_offer_var_ret", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_id"], ["data_sources.id"], name="fk_price_observations_source_id_data_sources", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["variant_id"], ["product_variants.id"], name="fk_price_observations_variant_id_product_variants", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_price_observations"),
    )
    op.create_index(
        "uq_po_month",
        "price_observations",
        ["variant_id", "source_id", "observed_date", sa.text("COALESCE(retailer_id, -1)"), "seller_dedup_key", sa.text("COALESCE(retailer_listing_id_snapshot, '')"), sa.text("COALESCE(variant_config_fingerprint_snapshot, '')"), "price_type", "item_condition", "currency", "is_quarantined"],
        unique=True,
        postgresql_where=sa.text("observation_granularity = 'month'"),
    )
    op.create_index(
        "uq_po_date",
        "price_observations",
        ["variant_id", sa.text("COALESCE(retailer_id, -1)"), "seller_dedup_key", sa.text("COALESCE(retailer_listing_id_snapshot, '')"), sa.text("COALESCE(variant_config_fingerprint_snapshot, '')"), "item_condition", "price_type", "currency", "source_id", "observed_date", "is_quarantined"],
        unique=True,
        postgresql_where=sa.text("observation_granularity = 'date'"),
    )
    op.create_index(
        "uq_po_timestamp",
        "price_observations",
        ["variant_id", sa.text("COALESCE(retailer_id, -1)"), "seller_dedup_key", sa.text("COALESCE(retailer_listing_id_snapshot, '')"), sa.text("COALESCE(variant_config_fingerprint_snapshot, '')"), "item_condition", "price_type", "currency", "source_id", "observed_at", "observed_price_amount", "is_quarantined"],
        unique=True,
        postgresql_where=sa.text("observation_granularity = 'timestamp'"),
    )
    op.create_index(
        "ix_po_variant_date_active",
        "price_observations",
        ["variant_id", "observed_date"],
        unique=False,
        postgresql_include=["observed_price_amount", "retailer_id", "data_origin", "verification_status"],
        postgresql_where=sa.text("NOT is_quarantined"),
    )
    op.create_index("ix_po_variant_quar_date", "price_observations", ["variant_id", "is_quarantined", "observed_date"], unique=False)
    op.create_index("ix_po_ingested_brin", "price_observations", ["ingested_at"], unique=False, postgresql_using="brin")

    # 7. Versioned field provenance
    op.create_table(
        "field_provenance",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("variant_id", sa.String(length=64), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("created_by_run_id", sa.BigInteger(), nullable=True),
        sa.Column("ingestion_run_id", sa.BigInteger(), nullable=True),
        sa.Column("field_group", sa.String(length=24), nullable=False),
        sa.Column("field_key", sa.String(length=64), nullable=False),
        sa.Column("field_state", sa.String(length=20), nullable=False),
        sa.Column("raw_value_text", sa.Text(), nullable=True),
        sa.Column("unit_basis", sa.String(length=48), nullable=True),
        sa.Column("data_origin", sa.String(length=16), nullable=False),
        sa.Column("verification_status", sa.String(length=16), server_default=sa.text("'unverified'"), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("source_locator", sa.String(length=160), nullable=True),
        sa.Column("assumption_or_ambiguity", sa.Text(), nullable=True),
        sa.Column("observed_at", sa.Date(), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verified_by", sa.String(length=100), nullable=True),
        sa.Column("is_current", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("superseded_by_id", sa.BigInteger(), nullable=True),
        sa.Column("evidence_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("field_group IN ('identity', 'objective_spec', 'capability', 'reference_price', 'migration_note')", name="field_group"),
        sa.CheckConstraint("field_state IN ('present', 'missing', 'not_applicable', 'invalid')", name="field_state"),
        sa.CheckConstraint("data_origin IN ('demo', 'external', 'editorial')", name="data_origin"),
        sa.CheckConstraint("verification_status IN ('unverified', 'verified', 'stale')", name="verification_status"),
        sa.CheckConstraint("superseded_by_id IS NULL OR superseded_by_id <> id", name="no_self_supersession"),
        sa.CheckConstraint("(is_current AND superseded_at IS NULL AND superseded_by_id IS NULL) OR (NOT is_current AND superseded_at IS NOT NULL)", name="current_superseded_consistency"),
        sa.CheckConstraint("verification_status <> 'verified' OR verified_at IS NOT NULL", name="verified_requires_ts"),
        sa.ForeignKeyConstraint(["created_by_run_id"], ["ingestion_runs.id"], name="fk_field_provenance_created_by_run_id_ingestion_runs", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["ingestion_run_id"], ["ingestion_runs.id"], name="fk_field_provenance_ingestion_run_id_ingestion_runs", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_id"], ["data_sources.id"], name="fk_field_provenance_source_id_data_sources", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["superseded_by_id", "variant_id", "field_group", "field_key"], ["field_provenance.id", "field_provenance.variant_id", "field_provenance.field_group", "field_provenance.field_key"], name="fk_fp_superseded_same_field", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["variant_id"], ["product_variants.id"], name="fk_field_provenance_variant_id_product_variants", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_field_provenance"),
        sa.UniqueConstraint("id", "variant_id", "field_group", "field_key", name="uq_fp_id_var_grp_key"),
    )
    op.create_index("uq_fp_current_winner", "field_provenance", ["variant_id", "field_group", "field_key"], unique=True, postgresql_where=sa.text("is_current"))
    op.create_index("uq_fp_idempotent_current", "field_provenance", ["variant_id", "field_group", "field_key", "source_id", "evidence_hash"], unique=True, postgresql_where=sa.text("is_current"))
    op.create_index("uq_fp_run_dedup", "field_provenance", ["ingestion_run_id", "variant_id", "field_group", "field_key"], unique=True, postgresql_where=sa.text("ingestion_run_id IS NOT NULL"))
    op.create_index("ix_fp_variant_history", "field_provenance", ["variant_id", "field_group", "field_key", sa.text("created_at DESC")], unique=False)
    op.create_index("ix_fp_assumptions_current", "field_provenance", ["verification_status", "field_group"], unique=False, postgresql_where=sa.text("is_current AND assumption_or_ambiguity IS NOT NULL"))


def downgrade() -> None:
    op.drop_index("ix_fp_assumptions_current", table_name="field_provenance")
    op.drop_index("ix_fp_variant_history", table_name="field_provenance")
    op.drop_index("uq_fp_run_dedup", table_name="field_provenance")
    op.drop_index("uq_fp_idempotent_current", table_name="field_provenance")
    op.drop_index("uq_fp_current_winner", table_name="field_provenance")
    op.drop_table("field_provenance")

    op.drop_index("ix_po_ingested_brin", table_name="price_observations")
    op.drop_index("ix_po_variant_quar_date", table_name="price_observations")
    op.drop_index("ix_po_variant_date_active", table_name="price_observations")
    op.drop_index("uq_po_timestamp", table_name="price_observations")
    op.drop_index("uq_po_date", table_name="price_observations")
    op.drop_index("uq_po_month", table_name="price_observations")
    op.drop_table("price_observations")

    op.drop_index("ix_ro_variant_quarantined", table_name="retailer_offers")
    op.drop_index("ix_ro_verified_staleness", table_name="retailer_offers")
    op.drop_index("ix_ro_variant_active_price", table_name="retailer_offers")
    op.drop_index("uq_ro_listing_seller_cond_cfg", table_name="retailer_offers")
    op.drop_table("retailer_offers")

    op.drop_index("ix_pe_variant_active_version", table_name="product_evaluations")
    op.drop_index("uq_pe_active_metric_source", table_name="product_evaluations")
    op.drop_table("product_evaluations")

    op.drop_index("ix_qr_status_scope_time", table_name="quarantine_records")
    op.drop_index("ix_qr_variant_open", table_name="quarantine_records")
    op.drop_index("uq_qr_open_dedup", table_name="quarantine_records")
    op.drop_table("quarantine_records")

    op.drop_index("ix_pv_capabilities_gin", table_name="product_variants")
    op.drop_index("ix_pv_objective_specs_gin", table_name="product_variants")
    op.drop_index("ix_pv_brand_mpn", table_name="product_variants")
    op.drop_index("ix_pv_brand_model_num", table_name="product_variants")
    op.drop_index("uq_pv_catalog_position", table_name="product_variants")
    op.drop_index("uq_pv_complete_dedup", table_name="product_variants")
    op.drop_index("uq_pv_gtin14", table_name="product_variants")
    op.drop_index("ix_pv_category_brand_active", table_name="product_variants")
    op.drop_index("ix_pv_active_cat_order", table_name="product_variants")
    op.drop_table("product_variants")

    op.drop_index("ix_ir_checksum", table_name="ingestion_runs")
    op.drop_index("ix_ir_source_started", table_name="ingestion_runs")
    op.drop_table("ingestion_runs")

    op.drop_index("ix_pf_brand_category", table_name="product_families")
    op.drop_table("product_families")

    op.drop_table("retailers")

    op.drop_index("ix_ds_kind_active", table_name="data_sources")
    op.drop_table("data_sources")

    op.drop_index("ix_brands_aliases_gin", table_name="brands")
    op.drop_table("brands")

    op.drop_table("categories")

    op.execute(DROP_GTIN_CHECK_FUNCTION_SQL)
