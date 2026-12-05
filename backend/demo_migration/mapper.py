"""
Relational Mapping & Pre-Flight Data Validation for Demo Data Migration (Step 4C).

Translates `DemoSourceManifest` into validated relational structures matching the
12-table PostgreSQL schema while enforcing zero-fabrication demo honesty guarantees:
- Never invents GTINs, MPNs, manufacturer model numbers, seller IDs, or external URLs.
- Keeps `last_checked_at`, `last_verified_at`, evaluation `scale_min`, `evaluated_at`,
  and monthly `observed_at` / historical `retailer_id` NULL when genuinely unavailable.
- Preserves all removed sentinels, binary-1024 storage ambiguities, and missing battery_wh.
- Generates explicitly prefixed `demo-internal:*` listing IDs where external IDs do not exist.
"""

import copy
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import hashlib
import json
import re
from typing import Any, Dict, List, Optional, Tuple

from backend.demo_migration.manifest import (
    DEMO_SOURCE_KEY,
    EXPECTED_CATALOG_PRODUCT_IDS_SHA256,
    DemoSourceManifest,
)

_AVAILABILITY_STATUS_MAP: Dict[str, str] = {
    "in stock (demo)": "in_stock",
    "limited stock (demo)": "limited_stock",
    "out of stock (demo)": "out_of_stock",
    "unknown": "unknown",
}

_BINARY_1024_AMBIGUITY_TOKEN = "storage_gb=1024_legacy_binary_convention_vs_step2a_decimal_1000gb"


class DemoMigrationValidationError(ValueError):
    """Raised when source demo data fails pre-flight integrity or honesty checks."""


def slugify_identifier(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(text).strip().lower()).strip("-")
    if not slug:
        raise DemoMigrationValidationError(f"Cannot build non-empty slug from {text!r}.")
    return slug


def map_availability_status(label: str) -> str:
    norm = str(label or "").strip().lower()
    mapped = _AVAILABILITY_STATUS_MAP.get(norm)
    if mapped is None:
        raise DemoMigrationValidationError(f"Unmapped demo availability label: {label!r}.")
    return mapped


def build_demo_listing_id(
    *,
    scope: str,
    product_id: str,
    retailer_slug: str,
    index: int,
) -> str:
    """
    Generate a deterministic internal demo-only listing identifier.
    Prefixed with `demo-internal:` to stay strictly distinct from real retailer IDs.
    """
    return f"demo-internal:{scope}:{product_id}:{retailer_slug}:{index}"


def _provenance_hash(payload: Dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _parse_iso_datetime(raw: str, *, label: str) -> datetime:
    try:
        dt = datetime.fromisoformat(str(raw).strip())
    except ValueError as exc:
        raise DemoMigrationValidationError(f"Invalid ISO datetime for {label}: {raw!r}.") from exc
    if dt.tzinfo is None:
        raise DemoMigrationValidationError(f"Timezone-aware timestamp required for {label}: {raw!r}.")
    return dt


def _parse_iso_date(raw: str, *, label: str) -> date:
    try:
        return date.fromisoformat(str(raw).strip())
    except ValueError as exc:
        raise DemoMigrationValidationError(f"Invalid ISO date for {label}: {raw!r}.") from exc


@dataclass(frozen=True)
class MappedDemoDataset:
    """Validated, deterministically ordered relational payloads ready for transactional load."""

    source_spec: Dict[str, Any]
    categories: Tuple[Dict[str, Any], ...]
    brands: Tuple[Dict[str, Any], ...]
    retailers: Tuple[Dict[str, Any], ...]
    product_families: Tuple[Dict[str, Any], ...]
    product_variants: Tuple[Dict[str, Any], ...]
    product_evaluations: Tuple[Dict[str, Any], ...]
    quarantine_records: Tuple[Dict[str, Any], ...]
    retailer_offers: Tuple[Dict[str, Any], ...]
    price_observations: Tuple[Dict[str, Any], ...]
    field_provenance: Tuple[Dict[str, Any], ...]


def _classify_variant_signature(product: Dict[str, Any]) -> Tuple[str, str]:
    ambiguities = (product.get("migration_meta") or {}).get("ambiguities") or []
    states = product.get("spec_field_states") or {}
    if _BINARY_1024_AMBIGUITY_TOKEN in ambiguities:
        return "ambiguous", "ambiguous"
    if any(state == "missing" for state in states.values()):
        return "partial_missing_specs", "unverified_demo"
    return "complete", "unverified_demo"


def _validate_sentinel_cleanliness(product: Dict[str, Any]) -> None:
    pid = product["id"]
    cat = product["category"]
    caps = product.get("capabilities") or {}
    obj = product.get("objective_specs") or {}
    eval_scores = (product.get("evaluations") or {}).get("scores") or {}

    if cat == "headphones" and caps.get("is_battery_powered") is False:
        if obj.get("battery_hours") is not None:
            raise DemoMigrationValidationError(
                f"Sentinel leak: wired headphone {pid} carries non-null battery_hours={obj.get('battery_hours')!r}."
            )
        if eval_scores.get("mic_score") is not None:
            raise DemoMigrationValidationError(
                f"Sentinel leak: wired headphone {pid} carries non-null mic_score={eval_scores.get('mic_score')!r}."
            )
    if cat == "speakers" and caps.get("is_battery_powered") is False:
        if obj.get("battery_hours") is not None:
            raise DemoMigrationValidationError(
                f"Sentinel leak: AC speaker {pid} carries non-null battery_hours={obj.get('battery_hours')!r}."
            )


def map_and_validate_manifest(
    manifest: DemoSourceManifest,
    *,
    require_canonical_pid_checksum: bool = True,
) -> MappedDemoDataset:
    """
    Map `DemoSourceManifest` to 12-table payloads and enforce strict pre-flight invariants.
    """
    if (
        require_canonical_pid_checksum
        and manifest.product_ids_sha256 != EXPECTED_CATALOG_PRODUCT_IDS_SHA256
    ):
        raise DemoMigrationValidationError(
            f"Canonical catalogue product ID checksum mismatch: expected "
            f"{EXPECTED_CATALOG_PRODUCT_IDS_SHA256}, got {manifest.product_ids_sha256}."
        )

    source_spec = {
        "source_key": manifest.source_key,
        "display_name": manifest.source_display_name,
        "source_kind": "demo_seed",
        "default_data_origin": "demo",
        "trust_tier": "unverified",
        "base_url": None,
        "license_notes": (
            "Illustrative unverified TechWisee demonstration catalogue, evaluations, "
            "Price Radar offers, and monthly price curves (prices in INR)."
        ),
        "is_active": True,
    }

    categories_out = [dict(c) for c in manifest.categories]
    cat_ids = {c["id"] for c in categories_out}

    brands_out: List[Dict[str, Any]] = []
    brand_slugs_seen = set()
    for b_name in manifest.brands:
        b_slug = slugify_identifier(b_name)
        if b_slug in brand_slugs_seen:
            raise DemoMigrationValidationError(f"Duplicate brand slug {b_slug!r} for {b_name!r}.")
        brand_slugs_seen.add(b_slug)
        brands_out.append(
            {
                "slug": b_slug,
                "canonical_name": b_name,
                "aliases": [],
            }
        )

    retailers_out: List[Dict[str, Any]] = []
    retailer_slug_by_name: Dict[str, str] = {}
    for r_name in manifest.retailers:
        r_slug = slugify_identifier(r_name)
        if r_slug in retailer_slug_by_name.values():
            raise DemoMigrationValidationError(f"Duplicate retailer slug {r_slug!r} for {r_name!r}.")
        retailer_slug_by_name[r_name] = r_slug
        retailers_out.append(
            {
                "slug": r_slug,
                "display_name": r_name,
                "country_code": "IN",
                "default_currency": "INR",
                "domain": None,
                "integration_mode": "demo",
                "is_active": True,
            }
        )

    families_out: List[Dict[str, Any]] = []
    variants_out: List[Dict[str, Any]] = []
    evals_out: List[Dict[str, Any]] = []
    provenance_out: List[Dict[str, Any]] = []
    seen_pids = set()
    variant_by_id: Dict[str, Dict[str, Any]] = {}

    for pos, p in enumerate(manifest.products):
        pid = str(p["id"]).strip()
        if not pid or pid in seen_pids:
            raise DemoMigrationValidationError(f"Duplicate or empty product ID: {pid!r}.")
        seen_pids.add(pid)
        cat_id = str(p["category"])
        if cat_id not in cat_ids:
            raise DemoMigrationValidationError(f"Unknown category {cat_id!r} on product {pid}.")

        if p.get("is_demo") is not True or p.get("data_origin") != "demo":
            raise DemoMigrationValidationError(f"Product {pid} is not honestly marked demo.")
        if p.get("spec_verification") != "unverified":
            raise DemoMigrationValidationError(f"Demo product {pid} must remain unverified.")
        _validate_sentinel_cleanliness(p)

        brand_name = str(p["brand"]).strip()
        model = str(p["model"]).strip()
        # Conservative 1:1 deterministic family grouping avoids merging distinct configurations
        # solely by name similarity when no authoritative OEM series mapping exists.
        family_id = f"fam-{pid}"
        families_out.append(
            {
                "id": family_id,
                "category_id": cat_id,
                "brand_name": brand_name,
                "family_name": model,
                "normalized_name": model.lower(),
                "series_code": None,
            }
        )

        sig_comp, identity_status = _classify_variant_signature(p)
        active_radar_entry = manifest.active_offers.get(pid)
        variant_label = (
            str(active_radar_entry["variant_label"])
            if active_radar_entry and active_radar_entry.get("variant_label")
            else None
        )
        last_upd_date = _parse_iso_date(str(p["last_updated"]), label=f"{pid}.last_updated")
        ref_price = Decimal(str(p["price"])).quantize(Decimal("0.01"))
        if ref_price <= 0:
            raise DemoMigrationValidationError(f"Product {pid} must have positive reference price.")
        rating_dec = (
            Decimal(f"{float(p['rating']):.2f}") if p.get("rating") is not None else None
        )

        variant_row = {
            "id": pid,
            "family_id": family_id,
            "category_id": cat_id,
            "brand_name": brand_name,
            "model": model,
            "full_name": str(p["full_name"]),
            "manufacturer_model_number": None,
            "mpn": None,
            "gtin_14": None,
            "gtin_raw": None,
            "gtin_format": None,
            "region_code": None,
            "variant_label": variant_label,
            "internal_dedup_key": pid,
            "signature_completeness": sig_comp,
            "variant_identity_status": identity_status,
            "description": str(p.get("description") or ""),
            "image_path": str(p["image"]),
            "purchase_url": str(p["purchase_url"]) if p.get("purchase_url") else None,
            "highlights": copy.deepcopy(list(p.get("highlights") or [])),
            "caveats": copy.deepcopy(list(p.get("caveats") or [])),
            "reference_price_amount": ref_price,
            "reference_price_currency": "INR",
            "reference_price_type": str(p["reference_price_type"]),
            "reference_price_origin": str(p["reference_price_origin"]),
            "reference_price_verification": "unverified",
            "rating": rating_dec,
            "review_count": int(p["review_count"]) if p.get("review_count") is not None else None,
            "rating_origin": str((p.get("trust") or {}).get("rating_origin", "demo")),
            "rating_verification": "unverified",
            "is_demo": True,
            "data_origin": "demo",
            "lifecycle_status": str(p["lifecycle_status"]),
            "spec_verification": "unverified",
            "schema_version": str(p["schema_version"]),
            "schema_normalization_level": str(p["schema_normalization_level"]),
            "capabilities": copy.deepcopy(dict(p.get("capabilities") or {})),
            "objective_specs": copy.deepcopy(dict(p.get("objective_specs") or {})),
            "spec_field_states": copy.deepcopy(dict(p.get("spec_field_states") or {})),
            "migration_meta": copy.deepcopy(dict(p.get("migration_meta") or {})),
            "catalog_position": pos,
            "is_active_in_catalog": True,
            "last_updated": last_upd_date,
        }
        variants_out.append(variant_row)
        variant_by_id[pid] = variant_row

        # Evaluations
        eval_block = p.get("evaluations") or {}
        metrics = eval_block.get("metrics") or {}
        for mkey, m in metrics.items():
            status = str(m["status"])
            if status not in ("present", "missing", "not_applicable"):
                raise DemoMigrationValidationError(f"Invalid metric status {status!r} on {pid}.{mkey}.")
            raw_val = m.get("value")
            if status == "present" and raw_val is None:
                raise DemoMigrationValidationError(f"Present metric {pid}.{mkey} has NULL value.")
            if status != "present" and raw_val is not None:
                raise DemoMigrationValidationError(f"Non-present metric {pid}.{mkey} must have NULL value.")
            if m.get("verification_status") != "unverified" or m.get("is_independent_benchmark") is not False:
                raise DemoMigrationValidationError(f"Demo evaluation {pid}.{mkey} must remain unverified.")
            evals_out.append(
                {
                    "variant_id": pid,
                    "category_id": cat_id,
                    "metric_key": str(mkey),
                    "metric_value": Decimal(str(raw_val)).quantize(Decimal("0.01")) if raw_val is not None else None,
                    "scale_label": m.get("scale"),
                    "scale_min": None,
                    "scale_max": Decimal(str(m["scale_max"])).quantize(Decimal("0.01"))
                    if m.get("scale_max") is not None
                    else None,
                    "scale_note": str(eval_block.get("scale_note") or ""),
                    "metric_status": status,
                    "scoring_version": str(m["scoring_version"]),
                    "evaluation_origin": str(m["evaluation_origin"]),
                    "verification_status": "unverified",
                    "is_independent_benchmark": False,
                    "source_note": str(m.get("source") or ""),
                    "evidence_url": None,
                    "evaluated_at": None,
                    "is_active": True,
                }
            )

        # Honest field-level provenance from existing Python demo records (zero fabricated evidence)
        ref_prov_payload = {
            "variant_id": pid,
            "field_group": "reference_price",
            "field_key": "reference_price_inr",
            "field_state": "present",
            "raw_value_text": str(p["price"]),
            "unit_basis": "INR",
            "source_locator": f"backend/data/catalog.py#CANONICAL_PRODUCTS[{pos}]",
            "observed_at": last_upd_date.isoformat(),
            "reference_price_type": p["reference_price_type"],
        }
        provenance_out.append(
            {
                "variant_id": pid,
                "field_group": "reference_price",
                "field_key": "reference_price_inr",
                "field_state": "present",
                "raw_value_text": str(p["price"]),
                "unit_basis": "INR",
                "data_origin": "demo",
                "verification_status": "unverified",
                "source_url": None,
                "source_locator": f"backend/data/catalog.py#CANONICAL_PRODUCTS[{pos}]",
                "assumption_or_ambiguity": (
                    "Demo importer estimate in INR (unverified; not official India distribution)."
                    if p["reference_price_type"] == "importer_estimate"
                    else "Illustrative demo reference price in INR (unverified)."
                ),
                "observed_at": last_upd_date,
                "verified_at": None,
                "verified_by": None,
                "is_current": True,
                "evidence_hash": _provenance_hash(ref_prov_payload),
            }
        )

        mig_meta = p.get("migration_meta") or {}
        if _BINARY_1024_AMBIGUITY_TOKEN in (mig_meta.get("ambiguities") or []):
            stor_payload = {
                "variant_id": pid,
                "field_group": "objective_spec",
                "field_key": "storage_gb",
                "raw_value_text": "1024",
                "unit_basis": "legacy_binary_1024_preserved",
                "ambiguity": _BINARY_1024_AMBIGUITY_TOKEN,
            }
            provenance_out.append(
                {
                    "variant_id": pid,
                    "field_group": "objective_spec",
                    "field_key": "storage_gb",
                    "field_state": "present",
                    "raw_value_text": "1024",
                    "unit_basis": "legacy_binary_1024_preserved",
                    "data_origin": "demo",
                    "verification_status": "unverified",
                    "source_url": None,
                    "source_locator": f"backend/data/catalog.py#CANONICAL_PRODUCTS[{pos}].objective_specs.storage_gb",
                    "assumption_or_ambiguity": _BINARY_1024_AMBIGUITY_TOKEN,
                    "observed_at": last_upd_date,
                    "verified_at": None,
                    "verified_by": None,
                    "is_current": True,
                    "evidence_hash": _provenance_hash(stor_payload),
                }
            )

        if cat_id == "laptops" and (p.get("objective_specs") or {}).get("battery_wh") is None:
            bwh_payload = {
                "variant_id": pid,
                "field_group": "objective_spec",
                "field_key": "battery_wh",
                "field_state": "missing",
                "ambiguity": "optional_battery_wh_unreported",
            }
            provenance_out.append(
                {
                    "variant_id": pid,
                    "field_group": "objective_spec",
                    "field_key": "battery_wh",
                    "field_state": "missing",
                    "raw_value_text": None,
                    "unit_basis": "Wh",
                    "data_origin": "demo",
                    "verification_status": "unverified",
                    "source_url": None,
                    "source_locator": f"backend/data/catalog.py#CANONICAL_PRODUCTS[{pos}].objective_specs.battery_wh",
                    "assumption_or_ambiguity": "optional_battery_wh_unreported",
                    "observed_at": last_upd_date,
                    "verified_at": None,
                    "verified_by": None,
                    "is_current": True,
                    "evidence_hash": _provenance_hash(bwh_payload),
                }
            )

        cap_assumptions = list(mig_meta.get("capability_assumptions") or [])
        rem_sentinels = list(mig_meta.get("removed_sentinels") or [])
        if cap_assumptions or rem_sentinels:
            note_text = "; ".join(cap_assumptions) if cap_assumptions else "Legacy artificial sentinels removed."
            if rem_sentinels:
                sentinel_desc = ", ".join(
                    f"{s['field']}={s['legacy_value']}->{s['new_state']}" for s in rem_sentinels
                )
                note_text = f"{note_text} | removed_sentinels: {sentinel_desc}"
            note_payload = {
                "variant_id": pid,
                "field_group": "migration_note",
                "field_key": "step2b_capability_and_sentinel_audit",
                "note": note_text,
            }
            provenance_out.append(
                {
                    "variant_id": pid,
                    "field_group": "migration_note",
                    "field_key": "step2b_capability_and_sentinel_audit",
                    "field_state": "present",
                    "raw_value_text": None,
                    "unit_basis": None,
                    "data_origin": "demo",
                    "verification_status": "unverified",
                    "source_url": None,
                    "source_locator": f"backend/data/catalog.py#CANONICAL_PRODUCTS[{pos}].migration_meta",
                    "assumption_or_ambiguity": note_text,
                    "observed_at": last_upd_date,
                    "verified_at": None,
                    "verified_by": None,
                    "is_current": True,
                    "evidence_hash": _provenance_hash(note_payload),
                }
            )

    # Quarantine records & retailer offers
    quarantines_out: List[Dict[str, Any]] = []
    offers_out: List[Dict[str, Any]] = []

    def _map_offer(
        pid: str,
        offer: Dict[str, Any],
        *,
        scope: str,
        idx: int,
        is_quarantined: bool,
        quarantine_dedup_key: Optional[str],
    ) -> Dict[str, Any]:
        if offer.get("is_demo") is not True or offer.get("data_origin") != "demo":
            raise DemoMigrationValidationError(f"Demo offer for {pid} must retain demo origin.")
        if offer.get("offer_verification") != "unverified":
            raise DemoMigrationValidationError(f"Demo offer for {pid} must remain unverified.")
        if offer.get("discount_verified") is not False:
            raise DemoMigrationValidationError(f"Demo offer for {pid} cannot claim verified discount.")

        retailer_name = str(offer["retailer"]).strip()
        r_slug = retailer_slug_by_name[retailer_name]
        price_dec = Decimal(str(offer["price"])).quantize(Decimal("0.01"))
        orig_dec = (
            Decimal(str(offer["original_price"])).quantize(Decimal("0.01"))
            if offer.get("original_price") is not None
            else None
        )
        if price_dec <= 0 or (orig_dec is not None and orig_dec <= 0):
            raise DemoMigrationValidationError(f"Offer price must be positive on {pid} ({retailer_name}).")

        src_ts = _parse_iso_datetime(
            str(offer["last_verified"]), label=f"{pid}.{retailer_name}.last_verified"
        )
        return {
            "variant_id": pid,
            "retailer_name": retailer_name,
            "quarantine_dedup_key": quarantine_dedup_key,
            "quarantine_entity_scope": "offer_bundle" if is_quarantined else None,
            "retailer_listing_id": build_demo_listing_id(
                scope=scope,
                product_id=pid,
                retailer_slug=r_slug,
                index=idx,
            ),
            "retailer_sku": None,
            "listing_url": str(offer["listing_url"]),
            "offer_scope": "platform_selected",
            "seller_id_external": None,
            "seller_name": None,
            "item_condition": "unknown",
            "variant_config_fingerprint": None,
            "price_amount": price_dec,
            "original_price_amount": orig_dec,
            "currency": "INR",
            "discount_verified": False,
            "availability_status": map_availability_status(str(offer["availability"])),
            "availability_label": str(offer["availability"]),
            "is_demo": True,
            "data_origin": "demo",
            "offer_verification": "unverified",
            "variant_match_confidence": "demo_illustrative",
            "match_evidence": None,
            "is_quarantined": is_quarantined,
            "source_reported_at": src_ts,
            "last_checked_at": None,
            "last_verified_at": None,
            "is_archived": False,
            "archived_at": None,
        }

    for pid, entry in manifest.active_offers.items():
        if pid not in variant_by_id:
            raise DemoMigrationValidationError(f"Active offer references unknown product {pid}.")
        if pid in manifest.quarantined_offers:
            raise DemoMigrationValidationError(f"Product {pid} appears in both active and quarantined offers.")
        for idx, offer in enumerate(entry.get("offers", []), start=1):
            offers_out.append(
                _map_offer(
                    pid,
                    offer,
                    scope="active",
                    idx=idx,
                    is_quarantined=False,
                    quarantine_dedup_key=None,
                )
            )

    for pid, q_entry in manifest.quarantined_offers.items():
        if pid not in variant_by_id:
            raise DemoMigrationValidationError(f"Quarantined offer references unknown product {pid}.")
        v_row = variant_by_id[pid]
        dedup_key = f"demo:offer_bundle:{pid}:{q_entry['conflict_type']}"
        quarantines_out.append(
            {
                "entity_scope": "offer_bundle",
                "variant_id": pid,
                "category_id": v_row["category_id"],
                "brand_name": v_row["brand_name"],
                "retailer_name": None,
                "conflict_dedup_key": dedup_key,
                "status": str(q_entry["status"]),
                "conflict_type": str(q_entry["conflict_type"]),
                "conflicting_fields": list(q_entry.get("conflicting_fields") or []),
                "conflict_reason": str(q_entry["conflict_reason"]),
                "confidence_score": None,
                "catalog_configuration": copy.deepcopy(q_entry.get("catalog_configuration")),
                "incoming_configuration": copy.deepcopy(q_entry.get("radar_configuration")),
                "original_payload": copy.deepcopy(q_entry["original_entry"]),
                "data_origin": "demo",
                "quarantined_at": _parse_iso_datetime(
                    str(q_entry["quarantined_at"]), label=f"quarantine.offer.{pid}"
                ),
            }
        )
        orig_entry = q_entry.get("original_entry") or {}
        for idx, offer in enumerate(orig_entry.get("offers", []), start=1):
            offers_out.append(
                _map_offer(
                    pid,
                    offer,
                    scope="quar",
                    idx=idx,
                    is_quarantined=True,
                    quarantine_dedup_key=dedup_key,
                )
            )

    # Historical monthly observations + quarantined series
    observations_out: List[Dict[str, Any]] = []

    def _map_observation(
        pid: str,
        pt: Dict[str, Any],
        *,
        is_quarantined: bool,
        quarantine_dedup_key: Optional[str],
    ) -> Dict[str, Any]:
        v_row = variant_by_id[pid]
        obs_date = date(int(pt["year"]), int(pt["month"]), 1)
        obs_price = Decimal(str(pt["price"])).quantize(Decimal("0.01"))
        if obs_price <= 0:
            raise DemoMigrationValidationError(f"Historical price must be positive on {pid} {obs_date}.")
        price_type = (
            "importer_estimate"
            if v_row["reference_price_type"] == "importer_estimate"
            else "demo_reference"
        )
        return {
            "variant_id": pid,
            "retailer_id": None,
            "retailer_offer_id": None,
            "quarantine_dedup_key": quarantine_dedup_key,
            "quarantine_entity_scope": "price_history_series" if is_quarantined else None,
            "retailer_listing_id_snapshot": None,
            "seller_id_external_snapshot": None,
            "seller_name_snapshot": None,
            "variant_config_fingerprint_snapshot": None,
            "item_condition": "unknown",
            "price_type": price_type,
            "observed_price_amount": obs_price,
            "original_price_amount": None,
            "currency": "INR",
            "observation_granularity": "month",
            "observed_date": obs_date,
            "observed_at": None,
            "is_demo": True,
            "data_origin": "demo",
            "verification_status": "unverified",
            "is_quarantined": is_quarantined,
        }

    for pid, points in manifest.active_history.items():
        if pid not in variant_by_id:
            raise DemoMigrationValidationError(f"Active history references unknown product {pid}.")
        if pid in manifest.quarantined_history:
            raise DemoMigrationValidationError(f"Product {pid} appears in both active and quarantined history.")
        for pt in sorted(points, key=lambda item: (int(item["year"]), int(item["month"]))):
            observations_out.append(
                _map_observation(
                    pid,
                    pt,
                    is_quarantined=False,
                    quarantine_dedup_key=None,
                )
            )

    for pid, q_hist in manifest.quarantined_history.items():
        if pid not in variant_by_id:
            raise DemoMigrationValidationError(f"Quarantined history references unknown product {pid}.")
        v_row = variant_by_id[pid]
        dedup_key = f"demo:price_history_series:{pid}:{q_hist['conflict_type']}"
        hist_points = sorted(
            list(q_hist.get("history") or []),
            key=lambda item: (int(item["year"]), int(item["month"])),
        )
        quarantines_out.append(
            {
                "entity_scope": "price_history_series",
                "variant_id": pid,
                "category_id": v_row["category_id"],
                "brand_name": v_row["brand_name"],
                "retailer_name": None,
                "conflict_dedup_key": dedup_key,
                "status": str(q_hist["status"]),
                "conflict_type": str(q_hist["conflict_type"]),
                "conflicting_fields": [],
                "conflict_reason": str(q_hist["conflict_reason"]),
                "confidence_score": None,
                "catalog_configuration": None,
                "incoming_configuration": None,
                "original_payload": {"history": copy.deepcopy(hist_points)},
                "data_origin": "demo",
                "quarantined_at": _parse_iso_datetime(
                    str(q_hist["quarantined_at"]), label=f"quarantine.history.{pid}"
                ),
            }
        )
        for pt in hist_points:
            observations_out.append(
                _map_observation(
                    pid,
                    pt,
                    is_quarantined=True,
                    quarantine_dedup_key=dedup_key,
                )
            )

    return MappedDemoDataset(
        source_spec=source_spec,
        categories=tuple(categories_out),
        brands=tuple(brands_out),
        retailers=tuple(retailers_out),
        product_families=tuple(families_out),
        product_variants=tuple(variants_out),
        product_evaluations=tuple(evals_out),
        quarantine_records=tuple(quarantines_out),
        retailer_offers=tuple(offers_out),
        price_observations=tuple(observations_out),
        field_provenance=tuple(provenance_out),
    )
