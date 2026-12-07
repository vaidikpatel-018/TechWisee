"""
PostgreSQL Implementations of TechWisee Repository Contracts (Phase 2.2 Step 4B).

Satisfies `ProductRepository`, `OfferRepository`, and `PriceHistoryRepository`
via SQLAlchemy 2.x parameterized Core/ORM queries bound to `ReadOnlySessionManager`:
- Uses `REPEATABLE READ` + `READ ONLY` request/call transactions.
- Prevents N+1 loops using single-statement `IN (...)` batch queries.
- Preserves canonical product shapes, legacy `specs` compatibility views,
  non-fabricated null timestamps, honest currency (`INR`), exact identity matching
  gates, and multi-conflict quarantine isolation.
"""

import copy
from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from sqlalchemy import and_, case, distinct, func, or_, select
from sqlalchemy.orm import Session

from backend.data.compat import (
    EXTERNAL_CATALOGUE_METADATA, EXTERNAL_CATALOGUE_PREFIX, EXTERNAL_CATALOGUE_VERSION, SCHEMA_VERSION_STEP2B,
    build_legacy_specs_view,
)
from backend.data.price_radar import RADAR_DISCLOSURE
from backend.db.eval_policy import assemble_variant_evaluation_payload
from backend.db.models import (
    Brand,
    DataSource,
    PriceObservation,
    ProductEvaluation,
    ProductVariant,
    QuarantineRecord,
    Retailer,
    RetailerOffer,
)
from backend.db.session import ReadOnlySessionManager
from backend.repositories._validation import (
    parse_date_arg,
    validate_id_sequence,
    validate_max_price,
    validate_non_empty_id,
    validate_optional_string_filter,
    validate_pagination,
)
from backend.repositories.exceptions import InvalidRepositoryQueryError

_UNSPECIFIED = object()
_ACTIVE_MATCH_CONFIDENCES = ("spec_matched", "exact_verified")
_OPEN_QUARANTINE_STATUSES = ("quarantined", "pending_review")
_OFFER_QUARANTINE_SCOPES = ("offer", "offer_bundle")
_HISTORY_QUARANTINE_SCOPE = "price_history_series"


def _managed_catalogue_visibility():
    """The controlled writer needs both the existing active flag and recorded approval."""
    metadata = ProductVariant.migration_meta[EXTERNAL_CATALOGUE_METADATA]
    source_enabled = select(DataSource.id).where(
        DataSource.id == ProductVariant.primary_source_id, DataSource.is_active.is_(True),
    ).correlate(ProductVariant).exists()
    open_conflict = select(QuarantineRecord.id).where(
        QuarantineRecord.variant_id == ProductVariant.id,
        QuarantineRecord.entity_scope.in_(("product_variant", "spec_conflict", "ingestion_row")),
        QuarantineRecord.status.in_(_OPEN_QUARANTINE_STATUSES),
    ).correlate(ProductVariant).exists()
    return or_(~ProductVariant.id.startswith(EXTERNAL_CATALOGUE_PREFIX), and_(
        ProductVariant.is_active_in_catalog.is_(True), ProductVariant.data_origin == "external",
        ProductVariant.spec_verification == "verified", metadata["visibility"].as_string() == "approved",
        metadata["version"].as_string() == EXTERNAL_CATALOGUE_VERSION, source_enabled, ~open_conflict,
    ))


def _public_catalogue_variant():
    return and_(ProductVariant.is_active_in_catalog.is_(True), _managed_catalogue_visibility())


def _decimal_to_number(value: Optional[Decimal]) -> Optional[Union[int, float]]:
    if value is None:
        return None
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def _fetch_evaluations_by_variants(
    session: Session,
    variant_ids: Sequence[str],
) -> Dict[str, List[Dict[str, Any]]]:
    if not variant_ids:
        return {}
    stmt = (
        select(
            ProductEvaluation.id,
            ProductEvaluation.variant_id,
            ProductEvaluation.metric_key,
            ProductEvaluation.metric_value,
            ProductEvaluation.scale_label,
            ProductEvaluation.scale_min,
            ProductEvaluation.scale_max,
            ProductEvaluation.scale_note,
            ProductEvaluation.metric_status,
            ProductEvaluation.scoring_version,
            ProductEvaluation.evaluation_origin,
            ProductEvaluation.verification_status,
            ProductEvaluation.is_independent_benchmark,
            ProductEvaluation.source_note,
            ProductEvaluation.evidence_url,
            ProductEvaluation.evaluated_at,
            DataSource.display_name.label("source_display_name"),
            DataSource.trust_tier.label("source_trust_tier"),
        )
        .join(DataSource, ProductEvaluation.source_id == DataSource.id)
        .where(
            ProductEvaluation.variant_id.in_(variant_ids),
            ProductEvaluation.is_active.is_(True),
        )
        .order_by(ProductEvaluation.variant_id.asc(), ProductEvaluation.id.asc())
    )
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for row in session.execute(stmt).mappings():
        grouped.setdefault(row["variant_id"], []).append(dict(row))
    return grouped


def _serialize_variant_row(
    variant: ProductVariant,
    brand_name: str,
    source_name: str,
    eval_rows: Sequence[Dict[str, Any]],
    *,
    include_legacy_specs: bool,
) -> Dict[str, Any]:
    ref_price = _decimal_to_number(variant.reference_price_amount)
    rating_val = float(variant.rating) if variant.rating is not None else None
    eval_payload = assemble_variant_evaluation_payload(variant.category_id, eval_rows)

    record: Dict[str, Any] = {
        "id": variant.id,
        "family_id": variant.family_id,
        "category": variant.category_id,
        "brand": brand_name,
        "model": variant.model,
        "full_name": variant.full_name,
        "manufacturer_model_number": variant.manufacturer_model_number,
        "mpn": variant.mpn,
        "gtin_14": variant.gtin_14,
        "region_code": variant.region_code,
        "variant_label": variant.variant_label,
        "price": ref_price,
        "image": variant.image_path,
        "description": variant.description,
        "rating": rating_val,
        "review_count": variant.review_count,
        "purchase_url": variant.purchase_url,
        "data_source": source_name,
        "is_demo": bool(variant.is_demo),
        "data_origin": variant.data_origin,
        "lifecycle_status": variant.lifecycle_status,
        "spec_verification": variant.spec_verification,
        "variant_identity_status": variant.variant_identity_status,
        "signature_completeness": variant.signature_completeness,
        "reference_price_inr": ref_price,
        "reference_price_currency": variant.reference_price_currency,
        "reference_price_type": variant.reference_price_type,
        "reference_price_origin": variant.reference_price_origin,
        "reference_price_verification": variant.reference_price_verification,
        "trust": {
            "data_origin": variant.data_origin,
            "lifecycle_status": variant.lifecycle_status,
            "spec_verification": variant.spec_verification,
            "variant_identity_status": variant.variant_identity_status,
            "reference_price_type": variant.reference_price_type,
            "reference_price_origin": variant.reference_price_origin,
            "reference_price_verification": variant.reference_price_verification,
            "rating_origin": variant.rating_origin,
            "rating_verification": variant.rating_verification,
        },
        "last_updated": variant.last_updated.isoformat() if variant.last_updated is not None else None,
        "highlights": copy.deepcopy(variant.highlights),
        "caveats": copy.deepcopy(variant.caveats),
        "schema_version": variant.schema_version,
        "schema_normalization_level": variant.schema_normalization_level,
        "capabilities": copy.deepcopy(variant.capabilities),
        "objective_specs": copy.deepcopy(variant.objective_specs),
        "spec_field_states": copy.deepcopy(variant.spec_field_states),
        "evaluations": eval_payload,
        "migration_meta": copy.deepcopy(variant.migration_meta),
    }
    managed = record["migration_meta"].pop(EXTERNAL_CATALOGUE_METADATA, None)
    if managed is not None and variant.id.startswith(EXTERNAL_CATALOGUE_PREFIX):
        record["specification_attribution"] = copy.deepcopy(managed["public_attribution"])
        record["publication"] = {"eligible": True, "output_licence": managed["output_licence"]}
    if include_legacy_specs:
        record["specs"] = build_legacy_specs_view(record)
    return record


class PostgreSQLProductRepository:
    """PostgreSQL implementation of `ProductRepository` backed by read-only snapshot sessions."""

    def __init__(self, session_manager: ReadOnlySessionManager) -> None:
        self._sessions = session_manager

    @property
    def session_manager(self) -> ReadOnlySessionManager:
        return self._sessions

    def get_metadata(self) -> Dict[str, Any]:
        with self._sessions.read_session() as session:
            agg = session.execute(
                select(
                    func.count(ProductVariant.id).label("cnt"),
                    func.max(ProductVariant.last_updated).label("max_updated"),
                    func.bool_and(ProductVariant.is_demo).label("all_demo"),
                    func.bool_or(ProductVariant.is_demo).label("any_demo"),
                    func.min(ProductVariant.schema_version).label("min_schema"),
                    func.max(ProductVariant.schema_version).label("max_schema"),
                ).where(_public_catalogue_variant())
            ).one()

            total = int(agg.cnt or 0)
            if total == 0:
                return {
                    "data_source": "PostgreSQL Product Catalog",
                    "data_origin": "external",
                    "last_updated": None,
                    "schema_version": SCHEMA_VERSION_STEP2B,
                    "is_demo_data": False,
                }

            all_demo = bool(agg.all_demo)
            any_demo = bool(agg.any_demo)
            src_row = session.execute(
                select(DataSource.display_name, func.count(ProductVariant.id).label("c"))
                .join(ProductVariant, ProductVariant.primary_source_id == DataSource.id)
                .where(_public_catalogue_variant())
                .group_by(DataSource.id, DataSource.display_name)
                .order_by(func.count(ProductVariant.id).desc(), DataSource.id.asc())
                .limit(1)
            ).first()

            data_origin = "demo" if all_demo else ("external" if not any_demo else "mixed")
            return {
                "data_source": src_row.display_name if src_row else "PostgreSQL Product Catalog",
                "data_origin": data_origin,
                "last_updated": agg.max_updated.isoformat() if agg.max_updated is not None else None,
                "schema_version": agg.max_schema or SCHEMA_VERSION_STEP2B,
                "is_demo_data": all_demo,
            }

    def _serialize_rows(
        self,
        session: Session,
        rows: Sequence[Tuple[ProductVariant, str, str]],
        *,
        include_legacy_specs: bool,
    ) -> List[Dict[str, Any]]:
        if not rows:
            return []
        pids = [v.id for v, _, _ in rows]
        eval_map = _fetch_evaluations_by_variants(session, pids)
        return [
            _serialize_variant_row(
                variant,
                brand_name,
                source_name,
                eval_map.get(variant.id, ()),
                include_legacy_specs=include_legacy_specs,
            )
            for variant, brand_name, source_name in rows
        ]

    def get_by_id(
        self,
        product_id: str,
        *,
        include_legacy_specs: bool = True,
    ) -> Optional[Dict[str, Any]]:
        pid = validate_non_empty_id(product_id, label="product_id")
        with self._sessions.read_session() as session:
            row = session.execute(
                select(ProductVariant, Brand.canonical_name, DataSource.display_name)
                .join(Brand, ProductVariant.brand_id == Brand.id)
                .join(DataSource, ProductVariant.primary_source_id == DataSource.id)
                .where(
                    ProductVariant.id == pid,
                    _public_catalogue_variant(),
                )
            ).first()
            if row is None:
                return None
            return self._serialize_rows(
                session, [(row[0], row[1], row[2])], include_legacy_specs=include_legacy_specs
            )[0]

    def get_by_ids(
        self,
        product_ids: Sequence[str],
        *,
        include_legacy_specs: bool = True,
    ) -> Dict[str, Dict[str, Any]]:
        cleaned = validate_id_sequence(product_ids)
        if not cleaned:
            return {}
        with self._sessions.read_session() as session:
            rows = session.execute(
                select(ProductVariant, Brand.canonical_name, DataSource.display_name)
                .join(Brand, ProductVariant.brand_id == Brand.id)
                .join(DataSource, ProductVariant.primary_source_id == DataSource.id)
                .where(
                    ProductVariant.id.in_(cleaned),
                    _public_catalogue_variant(),
                )
            ).all()
            by_id = {
                rec["id"]: rec
                for rec in self._serialize_rows(
                    session, rows, include_legacy_specs=include_legacy_specs
                )
            }
            return {pid: by_id[pid] for pid in cleaned if pid in by_id}

    def list_by_category(
        self,
        category_id: str,
        *,
        brand: Optional[str] = None,
        max_price: Optional[int] = None,
        offset: int = 0,
        limit: Optional[int] = None,
        include_legacy_specs: bool = True,
    ) -> List[Dict[str, Any]]:
        cat = validate_non_empty_id(category_id, label="category_id")
        off, lim = validate_pagination(offset, limit)
        clean_price = validate_max_price(max_price)
        brand_low = validate_optional_string_filter(brand, "brand")

        stmt = (
            select(ProductVariant, Brand.canonical_name, DataSource.display_name)
            .join(Brand, ProductVariant.brand_id == Brand.id)
            .join(DataSource, ProductVariant.primary_source_id == DataSource.id)
            .where(
                _public_catalogue_variant(),
                ProductVariant.category_id == cat,
            )
        )
        if brand_low is not None:
            stmt = stmt.where(Brand.normalized_name == brand_low)
        if clean_price is not None:
            stmt = stmt.where(
                ProductVariant.reference_price_amount.is_not(None),
                ProductVariant.reference_price_amount <= clean_price,
            )
        stmt = stmt.order_by(
            ProductVariant.catalog_position.asc().nullslast(),
            ProductVariant.id.collate("C").asc(),
        ).offset(off)
        if lim is not None:
            stmt = stmt.limit(lim)

        with self._sessions.read_session() as session:
            rows = session.execute(stmt).all()
            return self._serialize_rows(session, rows, include_legacy_specs=include_legacy_specs)

    def list_all(
        self,
        *,
        category_ids: Optional[Sequence[str]] = None,
        brand: Optional[str] = None,
        max_price: Optional[int] = None,
        offset: int = 0,
        limit: Optional[int] = None,
        include_legacy_specs: bool = True,
    ) -> List[Dict[str, Any]]:
        off, lim = validate_pagination(offset, limit)
        clean_price = validate_max_price(max_price)
        brand_low = validate_optional_string_filter(brand, "brand")
        cats = (
            validate_id_sequence(category_ids, label="category_ids")
            if category_ids is not None
            else None
        )
        if cats is not None and not cats:
            return []

        stmt = (
            select(ProductVariant, Brand.canonical_name, DataSource.display_name)
            .join(Brand, ProductVariant.brand_id == Brand.id)
            .join(DataSource, ProductVariant.primary_source_id == DataSource.id)
            .where(_public_catalogue_variant())
        )
        if cats is not None:
            stmt = stmt.where(ProductVariant.category_id.in_(cats))
        if brand_low is not None:
            stmt = stmt.where(Brand.normalized_name == brand_low)
        if clean_price is not None:
            stmt = stmt.where(
                ProductVariant.reference_price_amount.is_not(None),
                ProductVariant.reference_price_amount <= clean_price,
            )
        stmt = stmt.order_by(
            ProductVariant.catalog_position.asc().nullslast(),
            ProductVariant.id.collate("C").asc(),
        ).offset(off)
        if lim is not None:
            stmt = stmt.limit(lim)

        with self._sessions.read_session() as session:
            rows = session.execute(stmt).all()
            return self._serialize_rows(session, rows, include_legacy_specs=include_legacy_specs)

    def count(
        self,
        *,
        category_id: Optional[str] = None,
        brand: Optional[str] = None,
        max_price: Optional[int] = None,
    ) -> int:
        cat = (
            validate_non_empty_id(category_id, label="category_id")
            if category_id is not None
            else None
        )
        clean_price = validate_max_price(max_price)
        brand_low = validate_optional_string_filter(brand, "brand")

        stmt = select(func.count(ProductVariant.id)).where(
            _public_catalogue_variant()
        )
        if cat is not None:
            stmt = stmt.where(ProductVariant.category_id == cat)
        if brand_low is not None:
            stmt = stmt.join(Brand, ProductVariant.brand_id == Brand.id).where(
                Brand.normalized_name == brand_low
            )
        if clean_price is not None:
            stmt = stmt.where(
                ProductVariant.reference_price_amount.is_not(None),
                ProductVariant.reference_price_amount <= clean_price,
            )

        with self._sessions.read_session() as session:
            return int(session.execute(stmt).scalar_one() or 0)

    def get_category_counts(self) -> Dict[str, int]:
        stmt = (
            select(ProductVariant.category_id, func.count(ProductVariant.id))
            .where(_public_catalogue_variant())
            .group_by(ProductVariant.category_id)
            .order_by(ProductVariant.category_id.asc())
        )
        with self._sessions.read_session() as session:
            return {row[0]: int(row[1]) for row in session.execute(stmt).all()}

    def get_brands_by_category(self, category_id: str) -> List[str]:
        cat = validate_non_empty_id(category_id, label="category_id")
        name = Brand.canonical_name.collate("C")
        stmt = (
            select(distinct(name))
            .join(ProductVariant, ProductVariant.brand_id == Brand.id)
            .where(
                _public_catalogue_variant(),
                ProductVariant.category_id == cat,
            )
            .order_by(name.asc())
        )
        with self._sessions.read_session() as session:
            return [row[0] for row in session.execute(stmt).all()]


def _serialize_offer_row(
    offer: RetailerOffer,
    retailer_name: str,
    variant_sig_completeness: str,
) -> Dict[str, Any]:
    effective_verif = offer.offer_verification
    # Extra defense in depth: never surface a `spec_matched` non-demo offer as verified
    # unless its canonical variant specification signature is complete.
    if (
        not offer.is_demo
        and offer.variant_match_confidence == "spec_matched"
        and variant_sig_completeness != "complete"
    ):
        effective_verif = "unverified"

    ts_for_compat = (
        offer.last_verified_at.isoformat()
        if offer.last_verified_at is not None
        else (offer.source_reported_at.isoformat() if offer.source_reported_at is not None else None)
    )
    return {
        "retailer": retailer_name,
        "price": _decimal_to_number(offer.price_amount),
        "original_price": _decimal_to_number(offer.original_price_amount),
        "currency": offer.currency,
        "discount_verified": bool(offer.discount_verified and effective_verif == "verified" and not offer.is_demo),
        "listing_url": offer.listing_url,
        "retailer_listing_id": offer.retailer_listing_id,
        "availability": offer.availability_label,
        "availability_status": offer.availability_status,
        "is_available": bool(offer.is_available),
        "last_verified": ts_for_compat,
        "last_checked_at": offer.last_checked_at.isoformat() if offer.last_checked_at else None,
        "last_verified_at": offer.last_verified_at.isoformat() if offer.last_verified_at else None,
        "source_reported_at": offer.source_reported_at.isoformat() if offer.source_reported_at else None,
        "is_demo": bool(offer.is_demo),
        "data_origin": offer.data_origin,
        "offer_verification": "unverified" if offer.is_demo else effective_verif,
        "offer_scope": offer.offer_scope,
        "seller_id_external": offer.seller_id_external,
        "seller_name": offer.seller_name,
        "item_condition": offer.item_condition,
        "variant_match_confidence": offer.variant_match_confidence,
        "variant_config_fingerprint": offer.variant_config_fingerprint,
        "match_evidence": copy.deepcopy(offer.match_evidence) if offer.match_evidence is not None else None,
    }


def _filter_serialized_offers(
    offers: List[Dict[str, Any]],
    *,
    include_unavailable: bool,
    include_stale: bool,
    include_unverified: bool,
) -> List[Dict[str, Any]]:
    filtered: List[Dict[str, Any]] = []
    for o in offers:
        verif = str(o.get("offer_verification", "unverified")).lower()
        avail = bool(o.get("is_available", True))
        if not include_unavailable and (not avail or verif == "unavailable"):
            continue
        if not include_stale and verif == "stale":
            continue
        if not include_unverified and verif == "unverified":
            continue
        filtered.append(o)
    return filtered


def _aggregate_quarantined_offer_records(
    variant_id: str,
    q_records: Sequence[QuarantineRecord],
    q_offers: Sequence[Tuple[RetailerOffer, str, str]],
) -> Optional[Dict[str, Any]]:
    if not q_records:
        return None
    primary = q_records[0]
    all_fields: List[str] = []
    seen_fields = set()
    reasons: List[str] = []
    seen_reasons = set()

    for qr in q_records:
        for fk in qr.conflicting_fields or ():
            if fk not in seen_fields:
                seen_fields.add(fk)
                all_fields.append(fk)
        if qr.conflict_reason and qr.conflict_reason not in seen_reasons:
            seen_reasons.add(qr.conflict_reason)
            reasons.append(qr.conflict_reason)

    serialized_offers = [
        _serialize_offer_row(offer, retailer_name, sig_comp)
        for offer, retailer_name, sig_comp in q_offers
    ]
    orig_payload = copy.deepcopy(primary.original_payload)
    variant_label = orig_payload.get("variant_label") or (
        (primary.incoming_configuration or {}).get("variant_label")
    )
    if not serialized_offers and isinstance(orig_payload.get("offers"), list):
        serialized_offers = copy.deepcopy(orig_payload["offers"])

    aggregated = {
        "product_id": variant_id,
        "status": primary.status,
        "conflict_type": primary.conflict_type if len(q_records) == 1 else "multiple_variant_conflicts",
        "conflicting_fields": all_fields,
        "catalog_configuration": copy.deepcopy(primary.catalog_configuration),
        "radar_configuration": copy.deepcopy(primary.incoming_configuration),
        "conflict_reason": "; ".join(reasons),
        "quarantined_at": primary.quarantined_at.isoformat() if primary.quarantined_at else None,
        "data_origin": primary.data_origin,
        "original_entry": {
            "variant_label": variant_label,
            "offers": serialized_offers,
        },
        "conflict_count": len(q_records),
        "conflicts": [
            {
                "id": qr.id,
                "conflict_dedup_key": qr.conflict_dedup_key,
                "entity_scope": qr.entity_scope,
                "conflict_type": qr.conflict_type,
                "retailer_id": qr.retailer_id,
                "source_id": qr.source_id,
                "conflicting_fields": list(qr.conflicting_fields or ()),
                "conflict_reason": qr.conflict_reason,
                "quarantined_at": qr.quarantined_at.isoformat() if qr.quarantined_at else None,
            }
            for qr in q_records
        ],
    }
    return aggregated


class PostgreSQLOfferRepository:
    """PostgreSQL implementation of `OfferRepository` preserving quarantine & verification gates."""

    def __init__(
        self,
        session_manager: ReadOnlySessionManager,
        *,
        disclosure: str = RADAR_DISCLOSURE,
    ) -> None:
        self._sessions = session_manager
        self._disclosure = disclosure

    @property
    def session_manager(self) -> ReadOnlySessionManager:
        return self._sessions

    def get_disclosure(self) -> str:
        with self._sessions.read_session():
            return self._disclosure

    @staticmethod
    def _active_offer_clause():
        return and_(
            RetailerOffer.is_archived.is_(False),
            RetailerOffer.is_quarantined.is_(False),
            _public_catalogue_variant(),
            or_(
                RetailerOffer.is_demo.is_(True),
                RetailerOffer.variant_match_confidence.in_(_ACTIVE_MATCH_CONFIDENCES),
            ),
        )

    def _fetch_active_offers_map(
        self,
        session: Session,
        product_ids: Optional[Sequence[str]] = None,
        *,
        category_ids: Optional[Sequence[str]] = None,
        offset: int = 0,
        limit: Optional[int] = None,
    ) -> Tuple[List[str], Dict[str, Dict[str, Any]]]:
        stmt = (
            select(
                RetailerOffer,
                Retailer.display_name,
                ProductVariant.variant_label,
                ProductVariant.signature_completeness,
                ProductVariant.catalog_position,
            )
            .join(Retailer, RetailerOffer.retailer_id == Retailer.id)
            .join(ProductVariant, RetailerOffer.variant_id == ProductVariant.id)
            .where(self._active_offer_clause())
        )
        filters = []
        if product_ids is not None:
            filters.append(ProductVariant.id.in_(product_ids))
        if category_ids is not None:
            filters.append(ProductVariant.category_id.in_(category_ids))
        variant_order = (ProductVariant.catalog_position.asc().nullslast(), ProductVariant.id.collate("C").asc())
        if offset or limit is not None:
            # Page variant IDs first so every row of each qualifying bundle is loaded.
            has_offer = select(1).select_from(RetailerOffer).where(
                RetailerOffer.variant_id == ProductVariant.id, self._active_offer_clause(),
            ).correlate(ProductVariant).exists()
            page = select(ProductVariant.id).where(*filters, has_offer).order_by(
                *variant_order,
            ).offset(offset).limit(limit).subquery()
            stmt = stmt.join(page, page.c.id == ProductVariant.id)
        else:
            stmt = stmt.where(*filters)

        stmt = stmt.order_by(*variant_order, RetailerOffer.id.asc())

        ordered_pids: List[str] = []
        entries: Dict[str, Dict[str, Any]] = {}
        for offer, retailer_name, var_label, sig_comp, _ in session.execute(stmt).all():
            pid = offer.variant_id
            if pid not in entries:
                ordered_pids.append(pid)
                entries[pid] = {
                    "product_id": pid,
                    "variant_label": var_label,
                    "currency": offer.currency,
                    "status": "active",
                    "is_quarantined": False,
                    "offers": [],
                }
            entries[pid]["offers"].append(_serialize_offer_row(offer, retailer_name, sig_comp))
        return ordered_pids, entries

    def _fetch_quarantined_map(
        self,
        session: Session,
        product_ids: Sequence[str],
    ) -> Dict[str, Dict[str, Any]]:
        if not product_ids:
            return {}
        q_stmt = (
            select(QuarantineRecord)
            .where(
                QuarantineRecord.variant_id.in_(product_ids),
                QuarantineRecord.entity_scope.in_(_OFFER_QUARANTINE_SCOPES),
                QuarantineRecord.status.in_(_OPEN_QUARANTINE_STATUSES),
            )
            .order_by(QuarantineRecord.quarantined_at.asc(), QuarantineRecord.id.asc())
        )
        q_by_pid: Dict[str, List[QuarantineRecord]] = {}
        for qr in session.execute(q_stmt).scalars().all():
            if qr.variant_id:
                q_by_pid.setdefault(qr.variant_id, []).append(qr)

        if not q_by_pid:
            return {}

        qo_stmt = (
            select(RetailerOffer, Retailer.display_name, ProductVariant.signature_completeness)
            .join(Retailer, RetailerOffer.retailer_id == Retailer.id)
            .join(ProductVariant, RetailerOffer.variant_id == ProductVariant.id)
            .where(
                RetailerOffer.variant_id.in_(list(q_by_pid.keys())),
                RetailerOffer.is_quarantined.is_(True),
                RetailerOffer.is_archived.is_(False),
                RetailerOffer.quarantine_entity_scope.in_(_OFFER_QUARANTINE_SCOPES),
            )
            .order_by(RetailerOffer.id.asc())
        )
        qo_by_pid: Dict[str, List[Tuple[RetailerOffer, str, str]]] = {}
        for offer, r_name, sig_comp in session.execute(qo_stmt).all():
            qo_by_pid.setdefault(offer.variant_id, []).append((offer, r_name, sig_comp))

        out: Dict[str, Dict[str, Any]] = {}
        for pid, q_list in q_by_pid.items():
            agg = _aggregate_quarantined_offer_records(pid, q_list, qo_by_pid.get(pid, ()))
            if agg is not None:
                out[pid] = agg
        return out

    def get_variant_offers(
        self,
        product_id: str,
        *,
        include_quarantined: bool = False,
        include_unavailable: bool = True,
        include_stale: bool = True,
        include_unverified: bool = True,
    ) -> Optional[Dict[str, Any]]:
        res = self.get_offers_by_product_ids(
            [product_id],
            include_quarantined=include_quarantined,
            include_unavailable=include_unavailable,
            include_stale=include_stale,
            include_unverified=include_unverified,
        )
        clean_pid = validate_non_empty_id(product_id, label="product_id")
        return res.get(clean_pid)

    def get_offers_by_product_ids(
        self,
        product_ids: Sequence[str],
        *,
        include_quarantined: bool = False,
        include_unavailable: bool = True,
        include_stale: bool = True,
        include_unverified: bool = True,
    ) -> Dict[str, Dict[str, Any]]:
        cleaned = validate_id_sequence(product_ids)
        if not cleaned:
            return {}
        with self._sessions.read_session() as session:
            _, active_map = self._fetch_active_offers_map(session, cleaned)
            out: Dict[str, Dict[str, Any]] = {}
            missing_for_quarantine: List[str] = []

            for pid in cleaned:
                active = active_map.get(pid)
                if active is not None:
                    active["offers"] = _filter_serialized_offers(
                        active["offers"],
                        include_unavailable=include_unavailable,
                        include_stale=include_stale,
                        include_unverified=include_unverified,
                    )
                    out[pid] = active
                elif include_quarantined:
                    missing_for_quarantine.append(pid)

            if include_quarantined and missing_for_quarantine:
                q_map = self._fetch_quarantined_map(session, missing_for_quarantine)
                for pid in missing_for_quarantine:
                    q = q_map.get(pid)
                    if q is None:
                        continue
                    orig = q.get("original_entry") or {}
                    filtered_q_offers = _filter_serialized_offers(
                        list(orig.get("offers") or []),
                        include_unavailable=include_unavailable,
                        include_stale=include_stale,
                        include_unverified=include_unverified,
                    )
                    out[pid] = {
                        "product_id": pid,
                        "variant_label": orig.get("variant_label"),
                        "currency": "INR",
                        "status": "quarantined",
                        "is_quarantined": True,
                        "quarantine_reason": q.get("conflict_reason"),
                        "conflicting_fields": list(q.get("conflicting_fields") or []),
                        "offers": filtered_q_offers,
                    }
            return {pid: out[pid] for pid in cleaned if pid in out}

    def list_active_variant_entries(
        self,
        *,
        category_ids: Optional[Sequence[str]] = None,
        product_ids: Optional[Sequence[str]] = None,
        offset: int = 0,
        limit: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        off, lim = validate_pagination(offset, limit)
        cats = (
            validate_id_sequence(category_ids, label="category_ids")
            if category_ids is not None
            else None
        )
        pids = (
            validate_id_sequence(product_ids, label="product_ids")
            if product_ids is not None
            else None
        )
        if (cats is not None and not cats) or (pids is not None and not pids):
            return []

        with self._sessions.read_session() as session:
            ordered_pids, entries = self._fetch_active_offers_map(
                session, pids, category_ids=cats, offset=off, limit=lim,
            )
            return [entries[pid] for pid in ordered_pids]

    def get_quarantined_entry(self, product_id: str) -> Optional[Dict[str, Any]]:
        pid = validate_non_empty_id(product_id, label="product_id")
        return self.get_quarantined_by_product_ids([pid]).get(pid)

    def get_quarantined_by_product_ids(
        self, product_ids: Sequence[str]
    ) -> Dict[str, Dict[str, Any]]:
        cleaned = validate_id_sequence(product_ids)
        if not cleaned:
            return {}
        with self._sessions.read_session() as session:
            return self._fetch_quarantined_map(session, cleaned)

    def count_active_variants(self) -> int:
        stmt = (
            select(func.count(distinct(RetailerOffer.variant_id)))
            .join(ProductVariant, RetailerOffer.variant_id == ProductVariant.id)
            .where(self._active_offer_clause())
        )
        with self._sessions.read_session() as session:
            return int(session.execute(stmt).scalar_one() or 0)

    def count_quarantined_variants(self) -> int:
        stmt = select(func.count(distinct(QuarantineRecord.variant_id))).where(
            QuarantineRecord.variant_id.is_not(None),
            QuarantineRecord.entity_scope.in_(_OFFER_QUARANTINE_SCOPES),
            QuarantineRecord.status.in_(_OPEN_QUARANTINE_STATUSES),
        )
        with self._sessions.read_session() as session:
            return int(session.execute(stmt).scalar_one() or 0)


def _serialize_observation_row(
    obs: PriceObservation,
    retailer_name: Optional[str],
) -> Dict[str, Any]:
    return {
        "year": obs.observed_date.year,
        "month": obs.observed_date.month,
        "price": _decimal_to_number(obs.observed_price_amount),
        "original_price": _decimal_to_number(obs.original_price_amount),
        "retailer": retailer_name,
        "currency": obs.currency,
        "data_origin": obs.data_origin,
        "verification_status": obs.verification_status,
        "observed_date": obs.observed_date.isoformat(),
        "observation_granularity": obs.observation_granularity,
        "observed_at": obs.observed_at.isoformat() if obs.observed_at is not None else None,
        "ingested_at": obs.ingested_at.isoformat(),
        "retailer_listing_id_snapshot": obs.retailer_listing_id_snapshot,
        "seller_id_external": obs.seller_id_external_snapshot,
        "seller_name": obs.seller_name_snapshot,
        "item_condition": obs.item_condition,
        "price_type": obs.price_type,
        "variant_config_fingerprint": obs.variant_config_fingerprint_snapshot,
    }


def _aggregate_quarantined_history_records(
    variant_id: str,
    q_records: Sequence[QuarantineRecord],
    q_points: Sequence[Tuple[PriceObservation, Optional[str]]],
) -> Optional[Dict[str, Any]]:
    if not q_records:
        return None
    primary = q_records[0]
    reasons: List[str] = []
    seen_reasons = set()
    for qr in q_records:
        if qr.conflict_reason and qr.conflict_reason not in seen_reasons:
            seen_reasons.add(qr.conflict_reason)
            reasons.append(qr.conflict_reason)

    history_pts = [_serialize_observation_row(obs, r_name) for obs, r_name in q_points]
    if not history_pts and isinstance((primary.original_payload or {}).get("history"), list):
        history_pts = copy.deepcopy(primary.original_payload["history"])

    return {
        "product_id": variant_id,
        "status": primary.status,
        "conflict_type": primary.conflict_type if len(q_records) == 1 else "multiple_history_conflicts",
        "conflict_reason": "; ".join(reasons),
        "quarantined_at": primary.quarantined_at.isoformat() if primary.quarantined_at else None,
        "data_origin": primary.data_origin,
        "history": history_pts,
        "conflict_count": len(q_records),
    }


class PostgreSQLPriceHistoryRepository:
    """PostgreSQL implementation of `PriceHistoryRepository` preserving honest gaps & ordering."""

    def __init__(self, session_manager: ReadOnlySessionManager) -> None:
        self._sessions = session_manager

    @property
    def session_manager(self) -> ReadOnlySessionManager:
        return self._sessions

    @staticmethod
    def _validate_history_filters(
        retailer: Optional[str],
        start_date: Optional[Union[date, str]],
        end_date: Optional[Union[date, str]],
    ) -> Tuple[Optional[str], Optional[date], Optional[date]]:
        start_d = parse_date_arg(start_date, "start_date")
        end_d = parse_date_arg(end_date, "end_date")
        if start_d is not None and end_d is not None and start_d > end_d:
            raise InvalidRepositoryQueryError("start_date cannot be after end_date.")
        retailer_low = validate_optional_string_filter(retailer, "retailer")
        return retailer_low, start_d, end_d

    def _query_observations(
        self,
        session: Session,
        product_ids: Sequence[str],
        *,
        retailer_low: Optional[str] = None,
        start_d: Optional[date] = None,
        end_d: Optional[date] = None,
        include_quarantined: bool = False,
    ) -> Dict[str, List[Dict[str, Any]]]:

        stmt = (
            select(PriceObservation, Retailer.display_name)
            .outerjoin(Retailer, PriceObservation.retailer_id == Retailer.id)
            .where(PriceObservation.variant_id.in_(product_ids))
        )
        if not include_quarantined:
            stmt = stmt.where(PriceObservation.is_quarantined.is_(False))
        if retailer_low is not None:
            stmt = stmt.where(
                PriceObservation.retailer_id.is_not(None),
                func.lower(func.btrim(Retailer.display_name)) == retailer_low,
            )
        if start_d is not None:
            month_floor = start_d.replace(day=1)
            stmt = stmt.where(
                or_(
                    and_(
                        PriceObservation.observation_granularity == "month",
                        PriceObservation.observed_date >= month_floor,
                    ),
                    and_(
                        PriceObservation.observation_granularity != "month",
                        PriceObservation.observed_date >= start_d,
                    ),
                )
            )
        if end_d is not None:
            stmt = stmt.where(PriceObservation.observed_date <= end_d)

        stmt = stmt.order_by(
            PriceObservation.variant_id.asc(),
            PriceObservation.observed_date.asc(),
            PriceObservation.observed_at.asc().nullsfirst(),
            PriceObservation.id.asc(),
        )

        grouped: Dict[str, List[Dict[str, Any]]] = {}
        for obs, r_name in session.execute(stmt).all():
            grouped.setdefault(obs.variant_id, []).append(
                _serialize_observation_row(obs, r_name)
            )
        return grouped

    def get_history(
        self,
        product_id: str,
        *,
        retailer: Optional[str] = None,
        start_date: Optional[Union[date, str]] = None,
        end_date: Optional[Union[date, str]] = None,
        include_quarantined: bool = False,
    ) -> List[Dict[str, Any]]:
        pid = validate_non_empty_id(product_id, label="product_id")
        retailer_low, start_d, end_d = self._validate_history_filters(retailer, start_date, end_date)
        with self._sessions.read_session() as session:
            active_map = self._query_observations(
                session,
                [pid],
                retailer_low=retailer_low,
                start_d=start_d,
                end_d=end_d,
                include_quarantined=False,
            )
            pts = active_map.get(pid)
            if pts is not None or not include_quarantined:
                return pts or []
            has_any_active = session.execute(
                select(PriceObservation.id)
                .where(
                    PriceObservation.variant_id == pid,
                    PriceObservation.is_quarantined.is_(False),
                )
                .limit(1)
            ).first()
            if has_any_active is not None:
                return []
            q_map = self._query_observations(
                session,
                [pid],
                retailer_low=retailer_low,
                start_d=start_d,
                end_d=end_d,
                include_quarantined=True,
            )
            return q_map.get(pid, [])

    def get_histories_by_product_ids(
        self,
        product_ids: Sequence[str],
        *,
        retailer: Optional[str] = None,
        start_date: Optional[Union[date, str]] = None,
        end_date: Optional[Union[date, str]] = None,
    ) -> Dict[str, List[Dict[str, Any]]]:
        cleaned = validate_id_sequence(product_ids)
        retailer_low, start_d, end_d = self._validate_history_filters(retailer, start_date, end_date)
        if not cleaned:
            return {}
        with self._sessions.read_session() as session:
            grouped = self._query_observations(
                session,
                cleaned,
                retailer_low=retailer_low,
                start_d=start_d,
                end_d=end_d,
                include_quarantined=False,
            )
            return {pid: grouped[pid] for pid in cleaned if pid in grouped}

    def get_quarantined_history(self, product_id: str) -> Optional[Dict[str, Any]]:
        pid = validate_non_empty_id(product_id, label="product_id")
        return self.get_quarantined_by_product_ids([pid]).get(pid)

    def count_history_points_by_product_ids(self, product_ids: Sequence[str]) -> Dict[str, int]:
        """Summarize active observations with one grouped query."""
        cleaned = validate_id_sequence(product_ids)
        if not cleaned:
            return {}
        stmt = select(PriceObservation.variant_id, func.count()).where(
            PriceObservation.variant_id.in_(cleaned), PriceObservation.is_quarantined.is_(False),
        ).group_by(PriceObservation.variant_id)
        with self._sessions.read_session() as session:
            counts = dict(session.execute(stmt).all())
        return {pid: counts[pid] for pid in cleaned if pid in counts}

    def get_quarantined_by_product_ids(
        self, product_ids: Sequence[str]
    ) -> Dict[str, Dict[str, Any]]:
        cleaned = validate_id_sequence(product_ids)
        if not cleaned:
            return {}
        with self._sessions.read_session() as session:
            q_stmt = (
                select(QuarantineRecord)
                .where(
                    QuarantineRecord.variant_id.in_(cleaned),
                    QuarantineRecord.entity_scope == _HISTORY_QUARANTINE_SCOPE,
                    QuarantineRecord.status.in_(_OPEN_QUARANTINE_STATUSES),
                )
                .order_by(QuarantineRecord.quarantined_at.asc(), QuarantineRecord.id.asc())
            )
            q_by_pid: Dict[str, List[QuarantineRecord]] = {}
            for qr in session.execute(q_stmt).scalars().all():
                if qr.variant_id:
                    q_by_pid.setdefault(qr.variant_id, []).append(qr)
            if not q_by_pid:
                return {}

            qo_stmt = (
                select(PriceObservation, Retailer.display_name)
                .outerjoin(Retailer, PriceObservation.retailer_id == Retailer.id)
                .where(
                    PriceObservation.variant_id.in_(list(q_by_pid.keys())),
                    PriceObservation.is_quarantined.is_(True),
                    PriceObservation.quarantine_entity_scope == _HISTORY_QUARANTINE_SCOPE,
                )
                .order_by(
                    PriceObservation.observed_date.asc(),
                    PriceObservation.observed_at.asc().nullsfirst(),
                    PriceObservation.id.asc(),
                )
            )
            pts_by_pid: Dict[str, List[Tuple[PriceObservation, Optional[str]]]] = {}
            for obs, r_name in session.execute(qo_stmt).all():
                pts_by_pid.setdefault(obs.variant_id, []).append((obs, r_name))

            out: Dict[str, Dict[str, Any]] = {}
            for pid, q_list in q_by_pid.items():
                agg = _aggregate_quarantined_history_records(pid, q_list, pts_by_pid.get(pid, ()))
                if agg is not None:
                    out[pid] = agg
            return out

    def count_active_series(self) -> int:
        stmt = select(func.count(distinct(PriceObservation.variant_id))).where(
            PriceObservation.is_quarantined.is_(False)
        )
        with self._sessions.read_session() as session:
            return int(session.execute(stmt).scalar_one() or 0)

    def count_quarantined_series(self) -> int:
        stmt = select(func.count(distinct(QuarantineRecord.variant_id))).where(
            QuarantineRecord.variant_id.is_not(None),
            QuarantineRecord.entity_scope == _HISTORY_QUARANTINE_SCOPE,
            QuarantineRecord.status.in_(_OPEN_QUARANTINE_STATUSES),
        )
        with self._sessions.read_session() as session:
            return int(session.execute(stmt).scalar_one() or 0)
