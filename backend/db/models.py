"""
SQLAlchemy 2.x PostgreSQL Schema Models for TechWisee (Phase 2.2 Step 4B).

Implements the 12 approved relational + JSONB tables with:
- Canonical GS1 GTIN-14 validation (`public.fn_is_valid_gs1_gtin14`), separating
  internal deduplication signatures from externally verified variant identity.
- Composite foreign keys preserving relational consistency across families/variants,
  variants/evaluations, offers/price observations, field provenance supersession,
  and quarantine links.
- Verification evidence & timestamp ordering safeguards, marketplace seller identity,
  product condition, granularity-scoped historical deduplication, INR enforcement,
  and honest nullable/unknown defaults.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    Boolean,
    CHAR,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    BigInteger,
    MetaData,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "chk_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

GTIN_CHECK_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION public.fn_is_valid_gs1_gtin14(val CHAR(14))
RETURNS BOOLEAN
LANGUAGE plpgsql
IMMUTABLE
STRICT
AS $$
DECLARE
    total INTEGER := 0;
    pos INTEGER;
    digit_val INTEGER;
    expected_check INTEGER;
BEGIN
    IF val !~ '^[0-9]{14}$' THEN
        RETURN FALSE;
    END IF;
    FOR pos IN 1..13 LOOP
        digit_val := CAST(substr(val, pos, 1) AS INTEGER);
        IF (pos % 2) = 1 THEN
            total := total + (digit_val * 3);
        ELSE
            total := total + digit_val;
        END IF;
    END LOOP;
    expected_check := (10 - (total % 10)) % 10;
    RETURN expected_check = CAST(substr(val, 14, 1) AS INTEGER);
END;
$$
"""

DROP_GTIN_CHECK_FUNCTION_SQL = "DROP FUNCTION IF EXISTS public.fn_is_valid_gs1_gtin14(CHAR(14))"


class Base(DeclarativeBase):
    """Shared declarative base carrying deterministic PostgreSQL constraint naming."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class Category(Base):
    __tablename__ = "categories"
    __table_args__ = (
        CheckConstraint("length(btrim(id)) > 0", name="id_nonempty"),
        CheckConstraint("display_order > 0", name="order_positive"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    slug: Mapped[str] = mapped_column(String(48), nullable=False, unique=True)
    display_order: Mapped[int] = mapped_column(SmallInteger, nullable=False, unique=True)
    active_schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    detailed_normalization: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Brand(Base):
    __tablename__ = "brands"
    __table_args__ = (
        CheckConstraint("length(btrim(canonical_name)) > 0", name="name_nonempty"),
        CheckConstraint("jsonb_typeof(aliases) = 'array'", name="aliases_array"),
        Index("ix_brands_aliases_gin", "aliases", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(Integer, Identity(always=True), primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    canonical_name: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    normalized_name: Mapped[str] = mapped_column(
        String(80),
        Computed("lower(btrim(canonical_name))", persisted=True),
        nullable=False,
        unique=True,
    )
    aliases: Mapped[List[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ProductFamily(Base):
    __tablename__ = "product_families"
    __table_args__ = (
        UniqueConstraint("id", "category_id", "brand_id", name="uq_pf_id_cat_brand"),
        UniqueConstraint("category_id", "brand_id", "normalized_name", name="uq_pf_cat_brand_norm"),
        CheckConstraint("length(btrim(family_name)) > 0", name="family_name_nonempty"),
        Index("ix_pf_brand_category", "brand_id", "category_id"),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    category_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("categories.id", ondelete="RESTRICT"), nullable=False
    )
    brand_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("brands.id", ondelete="RESTRICT"), nullable=False
    )
    family_name: Mapped[str] = mapped_column(String(160), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(160), nullable=False)
    series_code: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    category: Mapped[Category] = relationship()
    brand: Mapped[Brand] = relationship()


class DataSource(Base):
    __tablename__ = "data_sources"
    __table_args__ = (
        CheckConstraint(
            "source_kind IN ('demo_seed', 'workbook_import', 'manufacturer_feed', "
            "'retailer_api', 'licensed_dataset', 'manual_curation')",
            name="source_kind",
        ),
        CheckConstraint(
            "default_data_origin IN ('demo', 'external', 'editorial')",
            name="default_data_origin",
        ),
        CheckConstraint(
            "trust_tier IN ('unverified', 'provisional', 'verified_feed', 'official_oem')",
            name="trust_tier",
        ),
        Index("ix_ds_kind_active", "source_kind", "is_active"),
    )

    id: Mapped[int] = mapped_column(Integer, Identity(always=True), primary_key=True)
    source_key: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    source_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    default_data_origin: Mapped[str] = mapped_column(String(16), nullable=False)
    trust_tier: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'unverified'")
    )
    base_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    license_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"
    __table_args__ = (
        CheckConstraint(
            "run_type IN ('demo_seed', 'workbook_normalization', 'catalog_sync', "
            "'offer_refresh', 'history_backfill', 'manual_patch')",
            name="run_type",
        ),
        CheckConstraint(
            "status IN ('running', 'completed', 'completed_with_warnings', 'failed', 'rolled_back')",
            name="status",
        ),
        CheckConstraint(
            "records_processed >= 0 AND records_inserted >= 0 AND records_updated >= 0 "
            "AND records_quarantined >= 0 AND records_rejected >= 0",
            name="counts_non_negative",
        ),
        CheckConstraint("jsonb_typeof(summary_json) = 'object'", name="summary_object"),
        CheckConstraint("finished_at IS NULL OR finished_at >= started_at", name="time_order"),
        Index("ix_ir_source_started", "source_id", text("started_at DESC")),
        Index(
            "ix_ir_checksum",
            "source_checksum_sha256",
            postgresql_where=text("source_checksum_sha256 IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    source_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("data_sources.id", ondelete="RESTRICT"), nullable=False
    )
    run_key: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    run_type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(28), nullable=False)
    strict_mode: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    source_filename: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    source_sheet: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    source_checksum_sha256: Mapped[Optional[str]] = mapped_column(CHAR(64), nullable=True)
    records_processed: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    records_inserted: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    records_updated: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    records_quarantined: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    records_rejected: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    summary_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    source: Mapped[DataSource] = relationship()


class ProductVariant(Base):
    __tablename__ = "product_variants"
    __table_args__ = (
        UniqueConstraint("id", "category_id", name="uq_pv_id_cat"),
        ForeignKeyConstraint(
            ["family_id", "category_id", "brand_id"],
            ["product_families.id", "product_families.category_id", "product_families.brand_id"],
            ondelete="RESTRICT",
            name="fk_pv_family_cat_brand",
        ),
        CheckConstraint("length(btrim(id)) > 0", name="id_nonempty"),
        CheckConstraint(
            "gtin_14 IS NULL OR public.fn_is_valid_gs1_gtin14(gtin_14)",
            name="gtin14_checksum",
        ),
        CheckConstraint(
            "(gtin_14 IS NULL AND gtin_format IS NULL AND gtin_raw IS NULL) "
            "OR (gtin_14 IS NOT NULL AND gtin_format IN ('GTIN-8', 'UPC-12', 'EAN-13', 'GTIN-14'))",
            name="gtin_format_consistency",
        ),
        CheckConstraint(
            "signature_completeness IN ('complete', 'partial_missing_specs', 'ambiguous')",
            name="signature_completeness",
        ),
        CheckConstraint(
            "variant_identity_status IN ('unverified', 'unverified_demo', "
            "'provisional_spec_match', 'verified_exact_variant', 'ambiguous')",
            name="variant_identity_status",
        ),
        CheckConstraint(
            "reference_price_amount IS NULL OR reference_price_amount > 0",
            name="reference_price_positive",
        ),
        CheckConstraint(
            "(reference_price_amount IS NULL AND reference_price_currency IS NULL) "
            "OR (reference_price_amount IS NOT NULL AND reference_price_currency = 'INR')",
            name="reference_price_inr_only",
        ),
        CheckConstraint(
            "reference_price_type IS NULL OR reference_price_type IN "
            "('demo_reference', 'importer_estimate', 'official_mrp', 'unverified_list')",
            name="reference_price_type",
        ),
        CheckConstraint(
            "reference_price_origin IS NULL OR reference_price_origin IN ('demo', 'external', 'editorial')",
            name="reference_price_origin",
        ),
        CheckConstraint(
            "reference_price_verification IN ('unverified', 'verified', 'stale')",
            name="reference_price_verification",
        ),
        CheckConstraint(
            "rating IS NULL OR (rating >= 0 AND rating <= 5)",
            name="rating_range",
        ),
        CheckConstraint(
            "review_count IS NULL OR review_count >= 0",
            name="review_count_non_negative",
        ),
        CheckConstraint(
            "(rating IS NULL AND rating_origin IS NULL) OR "
            "(rating IS NOT NULL AND rating_origin IN ('demo', 'external', 'editorial'))",
            name="rating_origin_consistency",
        ),
        CheckConstraint(
            "rating_verification IN ('unverified', 'verified', 'stale')",
            name="rating_verification",
        ),
        CheckConstraint("data_origin IN ('demo', 'external', 'editorial')", name="data_origin"),
        CheckConstraint(
            "lifecycle_status IN ('unknown', 'announced', 'active', 'discontinued', 'regional_import')",
            name="lifecycle_status",
        ),
        CheckConstraint(
            "spec_verification IN ('unverified', 'verified', 'stale')",
            name="spec_verification",
        ),
        CheckConstraint("jsonb_typeof(highlights) = 'array'", name="highlights_array"),
        CheckConstraint("jsonb_typeof(caveats) = 'array'", name="caveats_array"),
        CheckConstraint("jsonb_typeof(capabilities) = 'object'", name="capabilities_object"),
        CheckConstraint("jsonb_typeof(objective_specs) = 'object'", name="objective_specs_object"),
        CheckConstraint("jsonb_typeof(spec_field_states) = 'object'", name="spec_field_states_object"),
        CheckConstraint("jsonb_typeof(migration_meta) = 'object'", name="migration_meta_object"),
        CheckConstraint(
            "NOT is_demo OR (data_origin = 'demo' AND spec_verification = 'unverified' "
            "AND variant_identity_status IN ('unverified_demo', 'ambiguous') "
            "AND reference_price_verification = 'unverified' AND rating_verification = 'unverified')",
            name="demo_honesty_guard",
        ),
        CheckConstraint(
            "NOT ((capabilities->>'is_battery_powered') = 'false' "
            "AND (objective_specs->>'battery_hours') IS NOT NULL)",
            name="no_battery_sentinel",
        ),
        Index(
            "ix_pv_active_cat_order",
            "is_active_in_catalog",
            "category_id",
            "catalog_position",
            "id",
        ),
        Index(
            "ix_pv_category_brand_active",
            "category_id",
            "brand_id",
            postgresql_where=text("is_active_in_catalog"),
        ),
        Index(
            "uq_pv_gtin14",
            "gtin_14",
            unique=True,
            postgresql_where=text("gtin_14 IS NOT NULL"),
        ),
        Index(
            "uq_pv_complete_dedup",
            "category_id",
            "family_id",
            "internal_dedup_key",
            unique=True,
            postgresql_where=text("signature_completeness = 'complete'"),
        ),
        Index(
            "uq_pv_catalog_position",
            "catalog_position",
            unique=True,
            postgresql_where=text("catalog_position IS NOT NULL"),
        ),
        Index(
            "ix_pv_brand_model_num",
            "brand_id",
            "manufacturer_model_number",
            postgresql_where=text("manufacturer_model_number IS NOT NULL"),
        ),
        Index(
            "ix_pv_brand_mpn",
            "brand_id",
            "mpn",
            postgresql_where=text("mpn IS NOT NULL"),
        ),
        Index(
            "ix_pv_objective_specs_gin",
            "objective_specs",
            postgresql_using="gin",
            postgresql_ops={"objective_specs": "jsonb_path_ops"},
        ),
        Index(
            "ix_pv_capabilities_gin",
            "capabilities",
            postgresql_using="gin",
            postgresql_ops={"capabilities": "jsonb_path_ops"},
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    family_id: Mapped[str] = mapped_column(String(80), nullable=False)
    category_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("categories.id", ondelete="RESTRICT"), nullable=False
    )
    brand_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("brands.id", ondelete="RESTRICT"), nullable=False
    )
    primary_source_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("data_sources.id", ondelete="RESTRICT"), nullable=False
    )
    created_by_run_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("ingestion_runs.id", ondelete="RESTRICT"), nullable=True
    )
    last_ingestion_run_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("ingestion_runs.id", ondelete="RESTRICT"), nullable=True
    )

    model: Mapped[str] = mapped_column(String(180), nullable=False)
    full_name: Mapped[str] = mapped_column(String(240), nullable=False)
    manufacturer_model_number: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    mpn: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    gtin_14: Mapped[Optional[str]] = mapped_column(CHAR(14), nullable=True)
    gtin_raw: Mapped[Optional[str]] = mapped_column(String(14), nullable=True)
    gtin_format: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    region_code: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    variant_label: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    internal_dedup_key: Mapped[str] = mapped_column(String(255), nullable=False)
    signature_completeness: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'ambiguous'")
    )
    variant_identity_status: Mapped[str] = mapped_column(
        String(28), nullable=False, server_default=text("'unverified'")
    )

    description: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    image_path: Mapped[str] = mapped_column(String(255), nullable=False)
    purchase_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    highlights: Mapped[List[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    caveats: Mapped[List[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )

    reference_price_amount: Mapped[Optional[Decimal]] = mapped_column(
        Numeric(12, 2), nullable=True
    )
    reference_price_currency: Mapped[Optional[str]] = mapped_column(CHAR(3), nullable=True)
    reference_price_type: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    reference_price_origin: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    reference_price_verification: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'unverified'")
    )

    rating: Mapped[Optional[Decimal]] = mapped_column(Numeric(3, 2), nullable=True)
    review_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    rating_origin: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    rating_verification: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'unverified'")
    )

    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False)
    data_origin: Mapped[str] = mapped_column(String(16), nullable=False)
    lifecycle_status: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'unknown'")
    )
    spec_verification: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'unverified'")
    )
    schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    schema_normalization_level: Mapped[str] = mapped_column(String(32), nullable=False)

    capabilities: Mapped[Dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    objective_specs: Mapped[Dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    spec_field_states: Mapped[Dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    migration_meta: Mapped[Dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )

    catalog_position: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    is_active_in_catalog: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    last_updated: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    family: Mapped[ProductFamily] = relationship(viewonly=True)
    category: Mapped[Category] = relationship(viewonly=True)
    brand: Mapped[Brand] = relationship(viewonly=True)
    primary_source: Mapped[DataSource] = relationship()
    evaluations: Mapped[List["ProductEvaluation"]] = relationship(
        back_populates="variant",
        viewonly=True,
    )


class ProductEvaluation(Base):
    __tablename__ = "product_evaluations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["variant_id", "category_id"],
            ["product_variants.id", "product_variants.category_id"],
            ondelete="CASCADE",
            name="fk_pe_variant_cat",
        ),
        CheckConstraint(
            "metric_status IN ('present', 'missing', 'not_applicable')",
            name="metric_status",
        ),
        CheckConstraint(
            "(metric_status = 'present' AND metric_value IS NOT NULL) "
            "OR (metric_status <> 'present' AND metric_value IS NULL)",
            name="metric_value_matches_status",
        ),
        CheckConstraint(
            "evaluation_origin IN ('demo_editorial', 'editorial_review', "
            "'lab_benchmark', 'derived_heuristic')",
            name="evaluation_origin",
        ),
        CheckConstraint(
            "verification_status IN ('unverified', 'verified', 'stale')",
            name="verification_status",
        ),
        CheckConstraint(
            "scale_min IS NULL OR scale_max IS NULL OR scale_min < scale_max",
            name="scale_range_order",
        ),
        CheckConstraint(
            "metric_value IS NULL OR scale_min IS NULL OR metric_value >= scale_min",
            name="metric_value_above_min",
        ),
        CheckConstraint(
            "metric_value IS NULL OR scale_max IS NULL OR metric_value <= scale_max",
            name="metric_value_below_max",
        ),
        CheckConstraint(
            "evaluation_origin <> 'demo_editorial' "
            "OR (NOT is_independent_benchmark AND verification_status = 'unverified')",
            name="demo_editorial_guard",
        ),
        CheckConstraint(
            "verification_status <> 'verified' OR evaluated_at IS NOT NULL",
            name="verified_requires_evaluated_at",
        ),
        Index(
            "uq_pe_active_metric_source",
            "variant_id",
            "metric_key",
            "scoring_version",
            "evaluation_origin",
            "source_id",
            unique=True,
            postgresql_where=text("is_active"),
        ),
        Index(
            "ix_pe_variant_active_version",
            "variant_id",
            "scoring_version",
            postgresql_where=text("is_active"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    variant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    category_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("categories.id", ondelete="RESTRICT"), nullable=False
    )
    source_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("data_sources.id", ondelete="RESTRICT"), nullable=False
    )
    created_by_run_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("ingestion_runs.id", ondelete="RESTRICT"), nullable=True
    )
    ingestion_run_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("ingestion_runs.id", ondelete="RESTRICT"), nullable=True
    )

    metric_key: Mapped[str] = mapped_column(String(48), nullable=False)
    metric_value: Mapped[Optional[Decimal]] = mapped_column(Numeric(6, 2), nullable=True)
    scale_label: Mapped[Optional[str]] = mapped_column(String(24), nullable=True)
    scale_min: Mapped[Optional[Decimal]] = mapped_column(Numeric(6, 2), nullable=True)
    scale_max: Mapped[Optional[Decimal]] = mapped_column(Numeric(6, 2), nullable=True)
    scale_note: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    metric_status: Mapped[str] = mapped_column(String(20), nullable=False)

    scoring_version: Mapped[str] = mapped_column(String(32), nullable=False)
    evaluation_origin: Mapped[str] = mapped_column(String(32), nullable=False)
    verification_status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'unverified'")
    )
    is_independent_benchmark: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    source_note: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    evidence_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    evaluated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    variant: Mapped[ProductVariant] = relationship(
        back_populates="evaluations",
        viewonly=True,
    )
    source: Mapped[DataSource] = relationship()


class Retailer(Base):
    __tablename__ = "retailers"
    __table_args__ = (
        CheckConstraint("default_currency = 'INR'", name="inr_only"),
        CheckConstraint(
            "integration_mode IN ('demo', 'authorized_api', 'affiliate_feed', 'manual_verified')",
            name="integration_mode",
        ),
        CheckConstraint("country_code ~ '^[A-Z]{2}$'", name="country_iso2"),
    )

    id: Mapped[int] = mapped_column(Integer, Identity(always=True), primary_key=True)
    slug: Mapped[str] = mapped_column(String(48), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    country_code: Mapped[str] = mapped_column(
        CHAR(2), nullable=False, server_default=text("'IN'")
    )
    default_currency: Mapped[str] = mapped_column(
        CHAR(3), nullable=False, server_default=text("'INR'")
    )
    domain: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    integration_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class QuarantineRecord(Base):
    __tablename__ = "quarantine_records"
    __table_args__ = (
        UniqueConstraint("id", "variant_id", "entity_scope", name="uq_qr_id_var_scope"),
        CheckConstraint(
            "entity_scope IN ('product_variant', 'offer_bundle', 'offer', "
            "'price_history_series', 'spec_conflict', 'ingestion_row')",
            name="entity_scope",
        ),
        CheckConstraint(
            "status IN ('quarantined', 'pending_review', 'resolved_linked', "
            "'resolved_new_variant', 'dismissed', 'superseded')",
            name="status",
        ),
        CheckConstraint(
            "confidence_score IS NULL OR (confidence_score >= 0 AND confidence_score <= 1)",
            name="confidence_range",
        ),
        CheckConstraint(
            "data_origin IN ('demo', 'external', 'editorial')",
            name="data_origin",
        ),
        CheckConstraint(
            "length(btrim(conflict_dedup_key)) > 0",
            name="dedup_key_nonempty",
        ),
        Index(
            "uq_qr_open_dedup",
            "conflict_dedup_key",
            unique=True,
            postgresql_where=text("status IN ('quarantined', 'pending_review')"),
        ),
        Index(
            "ix_qr_variant_open",
            "variant_id",
            "entity_scope",
            "quarantined_at",
            "id",
            postgresql_where=text("status IN ('quarantined', 'pending_review')"),
        ),
        Index(
            "ix_qr_status_scope_time",
            "status",
            "entity_scope",
            text("quarantined_at DESC"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entity_scope: Mapped[str] = mapped_column(String(32), nullable=False)
    variant_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("product_variants.id", ondelete="SET NULL"), nullable=True
    )
    category_id: Mapped[Optional[str]] = mapped_column(
        String(32), ForeignKey("categories.id", ondelete="RESTRICT"), nullable=True
    )
    brand_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("brands.id", ondelete="RESTRICT"), nullable=True
    )
    retailer_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("retailers.id", ondelete="RESTRICT"), nullable=True
    )
    source_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("data_sources.id", ondelete="RESTRICT"), nullable=False
    )
    created_by_run_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("ingestion_runs.id", ondelete="RESTRICT"), nullable=True
    )
    ingestion_run_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("ingestion_runs.id", ondelete="RESTRICT"), nullable=True
    )

    conflict_dedup_key: Mapped[str] = mapped_column(String(220), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'quarantined'")
    )
    conflict_type: Mapped[str] = mapped_column(String(48), nullable=False)
    conflicting_fields: Mapped[List[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    conflict_reason: Mapped[str] = mapped_column(Text, nullable=False)
    confidence_score: Mapped[Optional[Decimal]] = mapped_column(Numeric(4, 3), nullable=True)

    catalog_configuration: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True)
    incoming_configuration: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True)
    original_payload: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False)

    data_origin: Mapped[str] = mapped_column(String(16), nullable=False)
    quarantined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    resolution_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class RetailerOffer(Base):
    __tablename__ = "retailer_offers"
    __table_args__ = (
        UniqueConstraint("id", "variant_id", "retailer_id", name="uq_ro_id_var_ret"),
        ForeignKeyConstraint(
            ["quarantine_record_id", "variant_id", "quarantine_entity_scope"],
            ["quarantine_records.id", "quarantine_records.variant_id", "quarantine_records.entity_scope"],
            ondelete="RESTRICT",
            name="fk_ro_quarantine_scope",
        ),
        CheckConstraint("currency = 'INR'", name="inr_only"),
        CheckConstraint(
            "price_amount > 0 AND (original_price_amount IS NULL OR original_price_amount > 0)",
            name="price_positive",
        ),
        CheckConstraint(
            "offer_scope IN ('platform_selected', 'marketplace_seller')",
            name="offer_scope",
        ),
        CheckConstraint(
            "(offer_scope = 'platform_selected' AND seller_id_external IS NULL AND seller_name IS NULL) "
            "OR (offer_scope = 'marketplace_seller' AND ("
            "(seller_id_external IS NOT NULL AND length(btrim(seller_id_external)) > 0) "
            "OR (seller_name IS NOT NULL AND length(btrim(seller_name)) > 0)))",
            name="seller_identity_consistency",
        ),
        CheckConstraint(
            "item_condition IN ('new', 'refurbished', 'open_box', 'used', 'unknown')",
            name="item_condition",
        ),
        CheckConstraint(
            "availability_status IN ('in_stock', 'limited_stock', 'out_of_stock', 'unavailable', 'unknown')",
            name="availability_status",
        ),
        CheckConstraint(
            "data_origin IN ('demo', 'external', 'editorial')",
            name="data_origin",
        ),
        CheckConstraint(
            "offer_verification IN ('verified', 'unverified', 'stale', 'unavailable')",
            name="offer_verification",
        ),
        CheckConstraint(
            "variant_match_confidence IN ("
            "'unconfirmed', 'weak_match', 'spec_matched', 'exact_verified', 'conflicting', 'demo_illustrative'"
            ")",
            name="variant_match_confidence",
        ),
        CheckConstraint(
            "check_status IS NULL OR check_status IN ("
            "'ok', 'unchanged', 'fetch_failed', 'timeout', 'unavailable', 'mismatch'"
            ")",
            name="check_status",
        ),
        CheckConstraint("consecutive_failures >= 0", name="failures_non_negative"),
        CheckConstraint(
            "last_verified_at IS NULL OR NOT is_demo",
            name="verified_ts_not_demo",
        ),
        CheckConstraint(
            "last_verified_at IS NULL OR (last_checked_at IS NOT NULL AND last_checked_at >= last_verified_at)",
            name="timestamp_ordering",
        ),
        CheckConstraint(
            "(NOT is_archived AND archived_at IS NULL) OR (is_archived AND archived_at IS NOT NULL)",
            name="archived_timestamp_consistency",
        ),
        CheckConstraint(
            "NOT is_demo OR ("
            "data_origin = 'demo' AND offer_verification = 'unverified' "
            "AND variant_match_confidence = 'demo_illustrative' "
            "AND discount_verified = false AND last_checked_at IS NULL AND last_verified_at IS NULL"
            ")",
            name="demo_honesty_guard",
        ),
        CheckConstraint(
            "variant_match_confidence <> 'demo_illustrative' OR is_demo",
            name="demo_match_confidence_only_demo",
        ),
        CheckConstraint(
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
        CheckConstraint(
            "NOT (offer_verification = 'verified' AND variant_match_confidence = 'spec_matched') OR ("
            "variant_config_fingerprint IS NOT NULL AND length(btrim(variant_config_fingerprint)) > 0 "
            "AND (match_evidence->>'spec_completeness') = 'complete' "
            "AND (match_evidence->>'is_exact_config_verified') = 'true' "
            "AND jsonb_typeof(match_evidence->'matched_specs') = 'object' "
            "AND (match_evidence->'matched_specs') <> '{}'::jsonb"
            ")",
            name="spec_matched_verified_config_guard",
        ),
        CheckConstraint(
            "NOT (offer_verification = 'verified' AND variant_match_confidence = 'exact_verified') OR ("
            "(match_evidence ? 'matched_identifier') AND length(btrim(match_evidence->>'matched_identifier')) > 0"
            ")",
            name="exact_verified_identifier_guard",
        ),
        CheckConstraint(
            "NOT discount_verified OR ("
            "NOT is_demo AND offer_verification = 'verified' "
            "AND original_price_amount IS NOT NULL AND original_price_amount > price_amount"
            ")",
            name="discount_verified_guard",
        ),
        CheckConstraint(
            "(NOT is_quarantined AND quarantine_record_id IS NULL AND quarantine_entity_scope IS NULL) "
            "OR (is_quarantined AND quarantine_record_id IS NOT NULL "
            "AND quarantine_entity_scope IN ('offer', 'offer_bundle'))",
            name="quarantine_scope_consistency",
        ),
        Index(
            "uq_ro_listing_seller_cond_cfg",
            "retailer_id",
            "retailer_listing_id",
            "seller_dedup_key",
            "item_condition",
            text("COALESCE(variant_config_fingerprint, '')"),
            "is_quarantined",
            unique=True,
            postgresql_where=text("NOT is_archived"),
        ),
        Index(
            "ix_ro_variant_active_price",
            "variant_id",
            "price_amount",
            postgresql_where=text("NOT is_quarantined AND NOT is_archived"),
        ),
        Index(
            "ix_ro_verified_staleness",
            "last_verified_at",
            postgresql_where=text("offer_verification = 'verified' AND NOT is_quarantined AND NOT is_archived"),
        ),
        Index(
            "ix_ro_variant_quarantined",
            "variant_id",
            postgresql_where=text("is_quarantined"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    variant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("product_variants.id", ondelete="RESTRICT"), nullable=False
    )
    retailer_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("retailers.id", ondelete="RESTRICT"), nullable=False
    )
    source_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("data_sources.id", ondelete="RESTRICT"), nullable=False
    )
    created_by_run_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("ingestion_runs.id", ondelete="RESTRICT"), nullable=True
    )
    ingestion_run_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("ingestion_runs.id", ondelete="RESTRICT"), nullable=True
    )
    quarantine_record_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    quarantine_entity_scope: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)

    retailer_listing_id: Mapped[str] = mapped_column(String(128), nullable=False)
    retailer_sku: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    listing_url: Mapped[str] = mapped_column(Text, nullable=False)

    offer_scope: Mapped[str] = mapped_column(String(24), nullable=False)
    seller_id_external: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    seller_name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    seller_dedup_key: Mapped[str] = mapped_column(
        String(130),
        Computed(
            "CASE WHEN offer_scope = 'platform_selected' THEN '__platform__' "
            "WHEN seller_id_external IS NOT NULL AND btrim(seller_id_external) <> '' "
            "THEN 'id:' || lower(btrim(seller_id_external)) "
            "WHEN seller_name IS NOT NULL AND btrim(seller_name) <> '' "
            "THEN 'name:' || lower(btrim(seller_name)) "
            "ELSE '__invalid_seller__' END",
            persisted=True,
        ),
        nullable=False,
    )
    item_condition: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'unknown'")
    )
    variant_config_fingerprint: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)

    price_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    original_price_amount: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 2), nullable=True)
    currency: Mapped[str] = mapped_column(CHAR(3), nullable=False, server_default=text("'INR'"))
    discount_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )

    availability_status: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'unknown'")
    )
    availability_label: Mapped[str] = mapped_column(
        String(64), nullable=False, server_default=text("'Unknown'")
    )
    is_available: Mapped[bool] = mapped_column(
        Boolean,
        Computed("availability_status IN ('in_stock', 'limited_stock')", persisted=True),
        nullable=False,
    )

    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False)
    data_origin: Mapped[str] = mapped_column(String(16), nullable=False)
    offer_verification: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'unverified'")
    )
    variant_match_confidence: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'unconfirmed'")
    )
    match_evidence: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True)
    is_quarantined: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )

    check_status: Mapped[Optional[str]] = mapped_column(String(24), nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    last_error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    last_error_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    source_payload_hash: Mapped[Optional[str]] = mapped_column(CHAR(64), nullable=True)

    source_reported_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_checked_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_verified_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    is_archived: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    archived_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    retailer: Mapped[Retailer] = relationship()
    variant: Mapped[ProductVariant] = relationship()


class PriceObservation(Base):
    __tablename__ = "price_observations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["retailer_offer_id", "variant_id", "retailer_id"],
            ["retailer_offers.id", "retailer_offers.variant_id", "retailer_offers.retailer_id"],
            ondelete="RESTRICT",
            name="fk_po_offer_var_ret",
        ),
        ForeignKeyConstraint(
            ["quarantine_record_id", "variant_id", "quarantine_entity_scope"],
            ["quarantine_records.id", "quarantine_records.variant_id", "quarantine_records.entity_scope"],
            ondelete="RESTRICT",
            name="fk_po_quarantine_scope",
        ),
        CheckConstraint("currency = 'INR'", name="inr_only"),
        CheckConstraint(
            "observed_price_amount > 0 "
            "AND (original_price_amount IS NULL OR original_price_amount > 0)",
            name="price_positive",
        ),
        CheckConstraint(
            "retailer_offer_id IS NULL OR retailer_id IS NOT NULL",
            name="offer_requires_retailer",
        ),
        CheckConstraint(
            "item_condition IN ('new', 'refurbished', 'open_box', 'used', 'unknown')",
            name="item_condition",
        ),
        CheckConstraint(
            "price_type IN ('listing', 'deal_promo', 'mrp', 'demo_reference', 'importer_estimate')",
            name="price_type",
        ),
        CheckConstraint(
            "observation_granularity IN ('month', 'date', 'timestamp')",
            name="observation_granularity",
        ),
        CheckConstraint(
            "observation_granularity <> 'month' OR EXTRACT(DAY FROM observed_date) = 1",
            name="month_granularity_first_day",
        ),
        CheckConstraint(
            "(observation_granularity IN ('month', 'date') AND observed_at IS NULL) "
            "OR (observation_granularity = 'timestamp' AND observed_at IS NOT NULL)",
            name="timestamp_honesty",
        ),
        CheckConstraint("data_origin IN ('demo', 'external', 'editorial')", name="data_origin"),
        CheckConstraint(
            "verification_status IN ('verified', 'unverified', 'stale')",
            name="verification_status",
        ),
        CheckConstraint(
            "NOT is_demo OR (data_origin = 'demo' AND verification_status = 'unverified')",
            name="demo_unverified_guard",
        ),
        CheckConstraint(
            "(NOT is_quarantined AND quarantine_record_id IS NULL AND quarantine_entity_scope IS NULL) "
            "OR (is_quarantined AND quarantine_record_id IS NOT NULL "
            "AND quarantine_entity_scope = 'price_history_series')",
            name="quarantine_scope_consistency",
        ),
        Index(
            "uq_po_month",
            "variant_id",
            "source_id",
            "observed_date",
            text("COALESCE(retailer_id, -1)"),
            "seller_dedup_key",
            text("COALESCE(retailer_listing_id_snapshot, '')"),
            text("COALESCE(variant_config_fingerprint_snapshot, '')"),
            "price_type",
            "item_condition",
            "currency",
            "is_quarantined",
            unique=True,
            postgresql_where=text("observation_granularity = 'month'"),
        ),
        Index(
            "uq_po_date",
            "variant_id",
            text("COALESCE(retailer_id, -1)"),
            "seller_dedup_key",
            text("COALESCE(retailer_listing_id_snapshot, '')"),
            text("COALESCE(variant_config_fingerprint_snapshot, '')"),
            "item_condition",
            "price_type",
            "currency",
            "source_id",
            "observed_date",
            "is_quarantined",
            unique=True,
            postgresql_where=text("observation_granularity = 'date'"),
        ),
        Index(
            "uq_po_timestamp",
            "variant_id",
            text("COALESCE(retailer_id, -1)"),
            "seller_dedup_key",
            text("COALESCE(retailer_listing_id_snapshot, '')"),
            text("COALESCE(variant_config_fingerprint_snapshot, '')"),
            "item_condition",
            "price_type",
            "currency",
            "source_id",
            "observed_at",
            "observed_price_amount",
            "is_quarantined",
            unique=True,
            postgresql_where=text("observation_granularity = 'timestamp'"),
        ),
        Index(
            "ix_po_variant_date_active",
            "variant_id",
            "observed_date",
            postgresql_include=[
                "observed_price_amount",
                "retailer_id",
                "data_origin",
                "verification_status",
            ],
            postgresql_where=text("NOT is_quarantined"),
        ),
        Index(
            "ix_po_variant_quar_date",
            "variant_id",
            "is_quarantined",
            "observed_date",
        ),
        Index("ix_po_ingested_brin", "ingested_at", postgresql_using="brin"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    variant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("product_variants.id", ondelete="RESTRICT"), nullable=False
    )
    retailer_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("retailers.id", ondelete="RESTRICT"), nullable=True
    )
    retailer_offer_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    source_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("data_sources.id", ondelete="RESTRICT"), nullable=False
    )
    created_by_run_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("ingestion_runs.id", ondelete="RESTRICT"), nullable=True
    )
    ingestion_run_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("ingestion_runs.id", ondelete="RESTRICT"), nullable=True
    )
    quarantine_record_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    quarantine_entity_scope: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)

    retailer_listing_id_snapshot: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    seller_id_external_snapshot: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    seller_name_snapshot: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    seller_dedup_key: Mapped[str] = mapped_column(
        String(130),
        Computed(
            "CASE WHEN seller_id_external_snapshot IS NOT NULL "
            "AND btrim(seller_id_external_snapshot) <> '' "
            "THEN 'id:' || lower(btrim(seller_id_external_snapshot)) "
            "WHEN seller_name_snapshot IS NOT NULL AND btrim(seller_name_snapshot) <> '' "
            "THEN 'name:' || lower(btrim(seller_name_snapshot)) "
            "ELSE '__platform__' END",
            persisted=True,
        ),
        nullable=False,
    )
    variant_config_fingerprint_snapshot: Mapped[Optional[str]] = mapped_column(
        String(160), nullable=True
    )
    item_condition: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'unknown'")
    )
    price_type: Mapped[str] = mapped_column(String(24), nullable=False)

    observed_price_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    original_price_amount: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 2), nullable=True)
    currency: Mapped[str] = mapped_column(CHAR(3), nullable=False, server_default=text("'INR'"))
    observation_granularity: Mapped[str] = mapped_column(String(16), nullable=False)
    observed_date: Mapped[date] = mapped_column(Date, nullable=False)
    observed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False)
    data_origin: Mapped[str] = mapped_column(String(16), nullable=False)
    verification_status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'unverified'")
    )
    is_quarantined: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )

    retailer: Mapped[Optional[Retailer]] = relationship()


class FieldProvenance(Base):
    __tablename__ = "field_provenance"
    __table_args__ = (
        UniqueConstraint(
            "id", "variant_id", "field_group", "field_key", name="uq_fp_id_var_grp_key"
        ),
        ForeignKeyConstraint(
            ["superseded_by_id", "variant_id", "field_group", "field_key"],
            [
                "field_provenance.id",
                "field_provenance.variant_id",
                "field_provenance.field_group",
                "field_provenance.field_key",
            ],
            ondelete="RESTRICT",
            name="fk_fp_superseded_same_field",
        ),
        CheckConstraint(
            "field_group IN ('identity', 'objective_spec', 'capability', "
            "'reference_price', 'migration_note')",
            name="field_group",
        ),
        CheckConstraint(
            "field_state IN ('present', 'missing', 'not_applicable', 'invalid')",
            name="field_state",
        ),
        CheckConstraint("data_origin IN ('demo', 'external', 'editorial')", name="data_origin"),
        CheckConstraint(
            "verification_status IN ('unverified', 'verified', 'stale')",
            name="verification_status",
        ),
        CheckConstraint(
            "superseded_by_id IS NULL OR superseded_by_id <> id",
            name="no_self_supersession",
        ),
        CheckConstraint(
            "(is_current AND superseded_at IS NULL AND superseded_by_id IS NULL) "
            "OR (NOT is_current AND superseded_at IS NOT NULL)",
            name="current_superseded_consistency",
        ),
        CheckConstraint(
            "verification_status <> 'verified' OR verified_at IS NOT NULL",
            name="verified_requires_ts",
        ),
        Index(
            "uq_fp_current_winner",
            "variant_id",
            "field_group",
            "field_key",
            unique=True,
            postgresql_where=text("is_current"),
        ),
        Index(
            "uq_fp_idempotent_current",
            "variant_id",
            "field_group",
            "field_key",
            "source_id",
            "evidence_hash",
            unique=True,
            postgresql_where=text("is_current"),
        ),
        Index(
            "uq_fp_run_dedup",
            "ingestion_run_id",
            "variant_id",
            "field_group",
            "field_key",
            unique=True,
            postgresql_where=text("ingestion_run_id IS NOT NULL"),
        ),
        Index(
            "ix_fp_variant_history",
            "variant_id",
            "field_group",
            "field_key",
            text("created_at DESC"),
        ),
        Index(
            "ix_fp_assumptions_current",
            "verification_status",
            "field_group",
            postgresql_where=text("is_current AND assumption_or_ambiguity IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    variant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("product_variants.id", ondelete="CASCADE"), nullable=False
    )
    source_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("data_sources.id", ondelete="RESTRICT"), nullable=False
    )
    created_by_run_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("ingestion_runs.id", ondelete="RESTRICT"), nullable=True
    )
    ingestion_run_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("ingestion_runs.id", ondelete="RESTRICT"), nullable=True
    )

    field_group: Mapped[str] = mapped_column(String(24), nullable=False)
    field_key: Mapped[str] = mapped_column(String(64), nullable=False)
    field_state: Mapped[str] = mapped_column(String(20), nullable=False)
    raw_value_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    unit_basis: Mapped[Optional[str]] = mapped_column(String(48), nullable=True)
    data_origin: Mapped[str] = mapped_column(String(16), nullable=False)
    verification_status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'unverified'")
    )
    source_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    source_locator: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    assumption_or_ambiguity: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    observed_at: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_by: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)

    is_current: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    superseded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    superseded_by_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    evidence_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
