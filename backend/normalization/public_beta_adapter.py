"""Adapter mapping the Indian public-beta research export into TechWisee Step 6K and preview formats."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.categories.registry import CATEGORIES
from backend.categories.spec_schemas import get_category_schema
from backend.data.compat import build_legacy_specs_view
from backend.normalization.external_catalogue import map_catalogue, mapping_preview
from backend.normalization.ingestion import _digest
from backend.normalization.parsers import normalize_category, parse_megapixels, parse_watts_rms
from backend.normalization.public_beta_images import load_preview_images


DEFAULT_PUBLIC_BETA_DIR = Path(__file__).resolve().parents[1] / "data" / "pilot" / "public-beta"
RESOLVED_PUBLIC_BETA_DIR = DEFAULT_PUBLIC_BETA_DIR.with_name("public-beta-resolved")
INTEGRATION_PUBLIC_BETA_DIR = DEFAULT_PUBLIC_BETA_DIR.with_name("public-beta-integration")

# Targeted Step 8D reviews of the supplemental measurements retained in Step 8C.
_REVIEWED_MEASUREMENTS = {
    "TW-IN-MIC-136C4761": (
        "M171", "weight_g", "exact_weight_with_battery_g", 71, 70.5, "g",
        "S65dd5db3a1",
        "https://support.logi.com/hc/hu/articles/360023301754-Wireless-Mouse-M171-Technical-Specifications",
        "Product dimensions: M171 M-R0060 weight with AA battery",
    ),
    "TW-IN-SPE-9F7CC6E2": (
        "SRS-XB100", "watts_rms", "watts_rms_min_4ohm", None, 2.0, "W RMS",
        "S3ec7a7d642",
        "https://fccid.io/m/f11cc8ba87ae42c9eff60a09ffd095d70ff22af511578e90938bc67b67d24f4b.pdf#page=1",
        "Sony Reference Guide, amplifier section: minimum RMS at 4 ohms, 100 Hz–15 kHz, ≤1% THD",
    ),
}

_CAMERA_MP_ALLOWED_LOCATORS = frozenset({"Effective still pixels", "Effective pixels"})
_SPEAKER_RMS_ALLOWED_LOCATORS = frozenset({"Output power • rated RMS", "Output power - rated RMS"})
_ALLOWED_PROMOTION_VERIFICATIONS = frozenset({
    "retailer_evidence",
    "brand_or_brand_store_evidence",
    "oem_evidence",
    "manufacturer_evidence",
})

_CONFLICT_NOTE_RULES: Tuple[Tuple[str, str, str], ...] = (
    ("conflicting offer amounts", "price", "conflicting_price_observations"),
    ("conflicting battery durations", "battery_hours", "conflicting_battery_observations"),
    ("kit page also says body only", "price", "bundle_identity_conflict"),
    ("inconsistent listing weights", "weight_g", "conflicting_weight_observations"),
    ("multiple revisions", "model_number", "ambiguous_hardware_revision"),
    ("logitech documents 8 khz", "polling_hz", "conflicting_polling_observations"),
    ("older 16k copy conflicts", "sensor_dpi", "conflicting_sensor_dpi_observations"),
    ("razer documents direct usb-c", "connectivity", "conflicting_connectivity_observations"),
    ("retailer classification uncertain", "switch_type", "uncertain_switch_classification"),
)


def _review_timestamp(review_date: Optional[str]) -> Optional[str]:
    if not review_date:
        return None
    text = str(review_date).strip()
    if not text:
        return None
    if "T" in text:
        return text
    return f"{text}T00:00:00+05:30"


def _promote_supplemental_measurement(
    record: Dict[str, Any],
    prov_entry: Dict[str, Any],
    sources: Dict[str, Dict[str, Any]],
    *,
    category: str,
    field: str,
    parser,
    allowed_locators: frozenset[str],
    unit: str,
    method: str,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """Promote a retained decimal supplemental measurement when provenance, units, and identity support it."""
    if record.get("category") != category:
        return record, None
    obj = record.get("objective_specs") or {}
    states = record.get("spec_field_states") or {}
    supp = record.get("supplemental_facts") or {}
    if obj.get(field) is not None or states.get(field) != "missing":
        return record, None
    raw_val = supp.get(field)
    if raw_val is None:
        return record, None

    if not (record.get("id") and record.get("brand") and record.get("name") and (record.get("model_number") or record.get("retailer_sku"))):
        return record, None

    parsed = parser(raw_val)
    if parsed["status"] != "present" or parsed.get(field) is None:
        return record, None

    fields_prov = prov_entry.get("fields") or {}
    f_prov = fields_prov.get(f"supplemental_facts.{field}")
    if not isinstance(f_prov, dict):
        return record, None
    src_id = f_prov.get("source_id")
    src = sources.get(src_id) if src_id else None
    if not src or not src.get("url"):
        return record, None
    if f_prov.get("locator") not in allowed_locators:
        return record, None
    if f_prov.get("verification") not in _ALLOWED_PROMOTION_VERIFICATIONS:
        return record, None
    prov_val = f_prov.get("normalized_value")
    if prov_val is None or float(prov_val) != float(parsed[field]):
        return record, None

    updated = copy.deepcopy(record)
    updated["objective_specs"][field] = parsed[field]
    updated["spec_field_states"][field] = "present"
    promoted_obs = {
        "source_id": src_id,
        "locator": f_prov["locator"],
        "normalized_value": parsed[field],
        "raw_value": raw_val,
        "method": method,
        "verification": f_prov["verification"],
        "reuse_status": f_prov.get("reuse_status", src.get("reuse_status", "unresolved")),
        "selected": True,
        "scope": "configuration",
        "bound_to_configuration": True,
        "configuration_evidence": True,
        "unit": unit,
    }
    updated.setdefault("field_provenance", {})[field] = [promoted_obs]

    _refresh_required_specs(updated)
    return updated, promoted_obs


def _refresh_required_specs(record: Dict[str, Any]) -> None:
    required = get_category_schema(record["category"], external=True).required_keys()
    missing = [key for key in required if record["spec_field_states"].get(key) != "present"]
    record["missing_required"] = missing
    record["required_total"] = len(required)
    record["required_present"] = len(required) - len(missing)
    if not missing:
        record["publication_blockers"] = [
            blocker for blocker in record.get("publication_blockers", []) if blocker != "missing_required"
        ]


def _apply_reviewed_measurement(record: Dict[str, Any], sources: Dict[str, Any]) -> None:
    review = _REVIEWED_MEASUREMENTS.get(record["id"])
    if review is None:
        return
    model, field, supplemental, previous, value, unit, source_id, url, locator = review
    specs = record.get("objective_specs") or {}
    states = record.get("spec_field_states") or {}
    if (
        record.get("model_number") != model
        or (record.get("supplemental_facts") or {}).get(supplemental) != value
        or specs.get(field) != previous
        or states.get(field) != ("missing" if previous is None else "present")
        or source_id not in sources
        or get_category_schema(record["category"], external=True).classify_value(field, value) != "present"
    ):
        return

    record["objective_specs"][field] = value
    record["spec_field_states"][field] = "present"
    observations = record.setdefault("field_provenance", {}).get(field, [])
    if isinstance(observations, dict):
        observations = [observations]
    record["field_provenance"][field] = [
        {**obs, "selected": False} for obs in observations
    ] + [{
        "source_id": source_id,
        "source_url": url,
        "review_date": "2026-12-10",
        "locator": locator,
        "normalized_value": value,
        "method": "reviewed_supplemental_measurement",
        "verification": "manufacturer_evidence",
        "reuse_status": "unresolved",
        "scope": "configuration",
        "configuration_evidence": True,
        "bound_to_configuration": True,
        "selected": True,
        "unit": unit,
    }]
    _refresh_required_specs(record)


def _promote_camera_megapixels(
    record: Dict[str, Any],
    prov_entry: Dict[str, Any],
    sources: Dict[str, Dict[str, Any]],
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    return _promote_supplemental_measurement(
        record,
        prov_entry,
        sources,
        category="cameras",
        field="megapixels",
        parser=parse_megapixels,
        allowed_locators=_CAMERA_MP_ALLOWED_LOCATORS,
        unit="MP",
        method="promoted_decimal_megapixels",
    )


def _promote_speaker_watts_rms(
    record: Dict[str, Any],
    prov_entry: Dict[str, Any],
    sources: Dict[str, Dict[str, Any]],
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    return _promote_supplemental_measurement(
        record,
        prov_entry,
        sources,
        category="speakers",
        field="watts_rms",
        parser=parse_watts_rms,
        allowed_locators=_SPEAKER_RMS_ALLOWED_LOCATORS,
        unit="W RMS",
        method="promoted_decimal_watts_rms",
    )


def load_public_beta_catalogue(
    data_dir: Optional[Path] = None,
    *,
    promote_camera_megapixels: bool = True,
    promote_speaker_watts_rms: bool = True,
) -> Dict[str, Any]:
    """Load the research export read-only and apply validated schema promotions in memory."""
    base = Path(data_dir) if data_dir is not None else DEFAULT_PUBLIC_BETA_DIR
    with open(base / "techwisee_catalogue.json", "r", encoding="utf-8") as fh:
        raw_products = json.load(fh)
    with open(base / "field_provenance.json", "r", encoding="utf-8") as fh:
        provenance_doc = json.load(fh)

    sources = provenance_doc.get("sources") or {}
    prov_products = provenance_doc.get("products") or {}
    products: List[Dict[str, Any]] = []
    promoted_camera_ids: List[str] = []
    promoted_speaker_ids: List[str] = []
    seen_ids = set()

    for raw in raw_products:
        rec = copy.deepcopy(raw)
        if rec["id"] in seen_ids:
            raise ValueError(f"Duplicate public-beta product ID {rec['id']!r}.")
        seen_ids.add(rec["id"])
        cat_norm = normalize_category(rec.get("category"))
        if cat_norm["value"]:
            rec["category"] = cat_norm["value"]
        prov_entry = prov_products.get(rec["id"], {})
        if promote_camera_megapixels:
            rec, promoted_cam = _promote_camera_megapixels(rec, prov_entry, sources)
            if promoted_cam is not None:
                promoted_camera_ids.append(rec["id"])
        if promote_speaker_watts_rms:
            rec, promoted_spk = _promote_speaker_watts_rms(rec, prov_entry, sources)
            if promoted_spk is not None:
                promoted_speaker_ids.append(rec["id"])
        if rec["category"] != "speakers" or promote_speaker_watts_rms:
            _apply_reviewed_measurement(rec, sources)
        products.append(rec)

    return {
        "review_date": provenance_doc.get("review_date"),
        "products": products,
        "sources": sources,
        "prov_products": prov_products,
        "promoted_camera_ids": promoted_camera_ids,
        "promoted_speaker_ids": promoted_speaker_ids,
    }


def _build_source_permissions(sources: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    permissions: Dict[str, Dict[str, Any]] = {}
    for sid, src in sorted(sources.items()):
        url = src.get("url") or "https://example.invalid/"
        review_date = src.get("review_date") or "unknown"
        reviewed_at = review_date if review_date != "unknown" else None
        restriction = src.get("restriction") or "Public reuse unresolved in research package."

        def _entry(status: str, rationale: str, scope: Tuple[str, ...] = ()) -> Dict[str, Any]:
            return {
                "status": status,
                "evidence_url": url,
                "rationale": rationale,
                "source_id": sid,
                "field_scope": list(scope),
                "reviewer": None,
                "reviewed_at": reviewed_at,
                "expires_at": None,
            }

        decisions = {
            "retrieval": _entry("allowed", f"Collected as factual review data on {review_date}."),
            "local_storage": _entry("allowed", "Permitted for local offline normalization and private review only."),
            "normalization": _entry("allowed", "Permitted for schema alignment and offline dry-run validation."),
            "public_display": _entry("not_assessed", restriction),
            "redistribution": _entry("not_assessed", restriction),
            "media": _entry("denied", "No cleared photographs bundled; use generic category placeholders."),
            "machine_learning": _entry("not_assessed", "Machine learning reuse not assessed."),
            "factual_spec_citation": _entry("not_assessed", restriction),
            "first_party_catalog_display": _entry("not_assessed", restriction),
            "third_party_redistribution": _entry("not_assessed", restriction),
            "commercial_offers": _entry("not_assessed", restriction),
            "media_redistribution": _entry("denied", "Commercial media redistribution not permitted."),
            "editorial_content": _entry("not_assessed", restriction),
        }
        permissions[sid] = {
            "licence": src.get("reuse_status", "unresolved"),
            "attribution": src.get("publisher") or sid,
            "policy_reference": url,
            "decisions": decisions,
        }
    return permissions


def _quarantine_conflicts(record: Dict[str, Any]) -> List[Dict[str, str]]:
    conflicts: List[Dict[str, str]] = []
    seen = set()
    for note in record.get("validation_notes") or ():
        low = str(note).lower()
        for phrase, field, code in _CONFLICT_NOTE_RULES:
            if phrase in low and (field, code) not in seen:
                seen.add((field, code))
                conflicts.append({"field": field, "code": code, "detail": note})
    return conflicts


def _map_provenance_item(
    obs: Dict[str, Any],
    *,
    record_id: str,
    sources: Dict[str, Dict[str, Any]],
    default_value: Any,
    exact_variant_evidence: bool = False,
) -> Dict[str, Any]:
    sid = obs["source_id"]
    src = sources.get(sid, {})
    review_date = obs.get("review_date") or src.get("review_date")
    stamp = _review_timestamp(review_date)
    return {
        "source_id": sid,
        "external_record_key": record_id,
        "revision": review_date,
        "retrieved_at": stamp,
        "source_url": obs.get("source_url") or src.get("url"),
        "source_locator": obs.get("locator") or "research_export",
        "field_state": "present" if obs.get("normalized_value", default_value) is not None else "missing",
        "raw_value": obs.get("raw_value", obs.get("normalized_value", default_value)),
        "normalized_value": obs.get("normalized_value", default_value),
        "scope": obs.get("scope", "configuration"),
        "verified_at": stamp,
        "exact_variant_evidence": exact_variant_evidence,
        "configuration_evidence": bool(obs.get("configuration_evidence", True)),
        "bound_to_configuration": bool(obs.get("bound_to_configuration", True)),
        "selected": bool(obs.get("selected", True)),
        "licence": obs.get("reuse_status") or src.get("reuse_status", "unresolved"),
        "attribution": src.get("publisher") or sid,
        "method": obs.get("method"),
        "verification": obs.get("verification"),
        "unit": obs.get("unit"),
    }


def _to_step6k_entry(
    record: Dict[str, Any],
    prov_entry: Dict[str, Any],
    sources: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    pid = record["id"]
    category = record["category"]
    brand = record["brand"]
    model = record["name"]
    mpn = record.get("model_number")
    region_code = record.get("market") or "IN"
    is_cross_checked = record.get("verification_status") == "configuration_cross_checked" and bool(mpn)

    identity = {
        "category": category,
        "brand": brand,
        "model": model,
        "mpn": mpn,
        "gtin": None,
        "region_code": region_code,
    }
    defining_fields = ["category", "brand", "model", "region_code", "product_family"]
    if mpn:
        defining_fields.append("manufacturer_model")

    config_key = (
        _digest({
            "category": category,
            "brand": brand.casefold(),
            "model": model.casefold(),
            "region_code": region_code,
            "manufacturer_model": str(mpn).casefold(),
            "configuration": (record.get("configuration") or "").casefold(),
        })
        if is_cross_checked
        else None
    )

    configuration_identity = {
        "status": "verified_configuration" if is_cross_checked else "unresolved",
        "key": config_key,
        "product_family": model,
        "manufacturer_model": mpn,
        "defining_fields": defining_fields,
        "reviews": [],
    }

    retail_status = (
        "provisional_spec_match"
        if is_cross_checked and record.get("retailer_sku")
        else "ambiguous"
    )

    mapped_prov: Dict[str, List[Dict[str, Any]]] = {}
    for field_key, items in (record.get("field_provenance") or {}).items():
        if isinstance(items, dict):
            items = [items]
        observations = [
            _map_provenance_item(
                item,
                record_id=pid,
                sources=sources,
                default_value=(record.get("objective_specs") or {}).get(field_key),
            )
            for item in items
        ]
        mapped_prov[field_key] = list({_digest(item): item for item in observations}.values())

    fields_prov = prov_entry.get("fields") or {}
    id_field_map = {
        "category": ("category", category),
        "brand": ("brand", brand),
        "model": ("name", model),
        "region_code": ("market", region_code),
        "product_family": ("name", model),
        "manufacturer_model": ("model_number", mpn),
        "mpn": ("model_number", mpn),
    }
    for target_key, (src_field, val) in id_field_map.items():
        if val is None:
            continue
        raw_obs = fields_prov.get(src_field)
        if isinstance(raw_obs, dict) and raw_obs.get("source_id"):
            obs = dict(raw_obs)
            obs["normalized_value"] = val
            obs.setdefault("scope", "configuration")
            obs.setdefault("selected", True)
            obs.setdefault("configuration_evidence", True)
            obs.setdefault("bound_to_configuration", True)
            mapped_prov[target_key] = [
                _map_provenance_item(obs, record_id=pid, sources=sources, default_value=val)
            ]
    # Keep reviewed identity, listing and supplemental evidence with the objective observations.
    identity_sources = {src_field for src_field, _ in id_field_map.values()}
    for key, obs in fields_prov.items():
        if key not in identity_sources and key not in mapped_prov and isinstance(obs, dict) and obs.get("source_id"):
            mapped_prov[key] = [
                _map_provenance_item(
                    obs, record_id=pid, sources=sources, default_value=record.get(key),
                )
            ]

    blockers = [{"code": b, "field": "catalogue"} for b in (record.get("publication_blockers") or [])]
    quarantine = _quarantine_conflicts(record)
    pub_decision = {"eligible": False, "blockers": blockers}
    eligibility = {
        "search_and_discovery": pub_decision,
        "product_detail": pub_decision,
        "objective_specifications": pub_decision,
        "specification_comparison": pub_decision,
        "personalized_recommendations": {
            "eligible": False,
            "blockers": blockers,
            "configuration_evidence_assessment": None,
            "public_evidence_assessment": None,
        },
        "verified_budget_recommendations": pub_decision,
        "verified_current_prices": pub_decision,
        "retailer_offer_matching": pub_decision,
        "retailer_purchase_links": pub_decision,
        "price_movement_tracking": pub_decision,
        "historical_price_display": pub_decision,
        "product_image": {"eligible": False, "blockers": blockers},
        "editorial_evaluations": {"eligible": False, "blockers": blockers},
        "third_party_redistribution": {"eligible": False, "blockers": blockers},
    }

    return {
        "anchor": f"{record['source_id']}:{pid}",
        "original_product_id": pid,
        "is_demo": False,
        "is_active": False,
        "data_origin": "external",
        "identity": identity,
        "identity_status": retail_status,
        "configuration_identity": configuration_identity,
        "retail_identity_status": retail_status,
        "objective_specs": copy.deepcopy(record.get("objective_specs") or {}),
        "spec_field_states": copy.deepcopy(record.get("spec_field_states") or {}),
        "field_provenance": mapped_prov,
        "price": record.get("price_inr"),
        "price_type": record.get("price_type"),
        "price_observation_date": record.get("price_observation_date"),
        "price_source_id": record.get("price_source_id"),
        "mrp_inr": record.get("mrp_inr", record.get("price_inr") if record.get("price_type") == "MRP" else None),
        "price_retailer": record.get("price_retailer"),
        "price_url": record.get("price_url"),
        "price_conditionality": record.get("price_conditionality"),
        "price_evidence_tier": record.get("price_evidence_tier"),
        "availability": record.get("availability"),
        "availability_checked": record.get("availability_checked"),
        "retailer_sku": record.get("retailer_sku"),
        "configuration": record.get("configuration"),
        "source_urls": list(record.get("source_urls") or []),
        "supplemental_facts": copy.deepcopy(record.get("supplemental_facts") or {}),
        "validation_notes": list(record.get("validation_notes") or []),
        "quarantine": quarantine,
        "publication": {
            "eligible": False,
            "blockers": blockers,
            "withheld_fields": [],
            "approved_fields": [],
            "output_licence": None,
        },
        "eligibility": eligibility,
        "indian_market_evidence": mapped_prov.get("region_code", []),
        "sources_contributing": sorted({
            item["source_id"] for items in mapped_prov.values() for item in items if item.get("source_id")
        }),
    }


def build_step6k_review(
    data_dir: Optional[Path] = None,
    *,
    promote_camera_megapixels: bool = True,
    promote_speaker_watts_rms: bool = True,
) -> Dict[str, Any]:
    """Convert the 240-product research export into the Step 6K review input format."""
    loaded = load_public_beta_catalogue(
        data_dir,
        promote_camera_megapixels=promote_camera_megapixels,
        promote_speaker_watts_rms=promote_speaker_watts_rms,
    )
    sources = loaded["sources"]
    prov_products = loaded["prov_products"]
    source_permissions = _build_source_permissions(sources)
    candidates = [
        _to_step6k_entry(rec, prov_products.get(rec["id"], {}), sources)
        for rec in loaded["products"]
    ]
    return {
        "mode": "public_beta_converted",
        "review_date": loaded["review_date"],
        "promoted_camera_ids": loaded["promoted_camera_ids"],
        "promoted_speaker_ids": loaded["promoted_speaker_ids"],
        "source_permissions": source_permissions,
        "candidates": candidates,
        "blocked_candidates": [],
        "denied_sources": [],
    }


def run_public_beta_dry_run(
    data_dir: Optional[Path] = None,
    *,
    promote_camera_megapixels: bool = True,
    promote_speaker_watts_rms: bool = True,
) -> Dict[str, Any]:
    """Run Step 6K offline mapping and dry-run preview without touching any database."""
    review = build_step6k_review(
        data_dir,
        promote_camera_megapixels=promote_camera_megapixels,
        promote_speaker_watts_rms=promote_speaker_watts_rms,
    )
    candidates, unrepresented = map_catalogue(review)
    preview = mapping_preview(candidates, unrepresented)

    entry_by_anchor = {entry["anchor"]: entry for entry in review["candidates"]}
    quarantined = 0
    provisional = 0
    accepted = 0
    rejected = len(unrepresented)
    missing_required_records = 0

    for cand in candidates:
        entry = entry_by_anchor[cand.anchor]
        if not cand.storage_blockers and not cand.activation_blockers:
            accepted += 1
        elif cand.snapshot.get("quarantine"):
            quarantined += 1
        else:
            provisional += 1
        if any(b.get("code") == "missing_required" for b in entry["publication"]["blockers"]):
            missing_required_records += 1

    return {
        "preview": preview,
        "candidates": candidates,
        "review": review,
        "disposition_summary": {
            "total_records": len(review["candidates"]),
            "representable": preview["representable"],
            "can_stage_private": preview["can_stage"],
            "accepted_for_public_activation": accepted,
            "provisional_staged_only": provisional,
            "quarantined_conflicts": quarantined,
            "rejected_unrepresented": rejected,
            "missing_required_records": missing_required_records,
            "promoted_camera_megapixels_count": len(review["promoted_camera_ids"]),
            "promoted_speaker_watts_rms_count": len(review["promoted_speaker_ids"]),
        },
    }


def _product_full_name(brand: str, name: str) -> str:
    clean_brand = (brand or "").strip()
    clean_name = (name or "").strip()
    if clean_brand and clean_name.lower().startswith(clean_brand.lower()):
        return clean_name
    return f"{clean_brand} {clean_name}".strip()


def _format_preview_description(record: Dict[str, Any], cat_name: str) -> str:
    parts = [f"Private Indian catalogue preview ({cat_name})"]
    if record.get("configuration"):
        parts.append(str(record["configuration"]))
    if record.get("model_number"):
        parts.append(f"Model {record['model_number']}")
    return " · ".join(parts)


def _format_preview_highlights(record: Dict[str, Any]) -> List[str]:
    items: List[str] = []
    if record.get("configuration"):
        items.append(f"Configuration: {record['configuration']}")
    if record.get("verification_status") == "configuration_cross_checked":
        items.append("Cross-checked across multiple sources (review pending)")
    else:
        items.append("Listing reviewed")
    return items


def _format_preview_caveats(record: Dict[str, Any]) -> List[str]:
    caveats: List[str] = ["Inactive research record — private local preview only"]
    for missing_key in record.get("missing_required") or ():
        caveats.append(f"Missing required specification: {missing_key}")
    return caveats


def build_preview_products(
    data_dir: Optional[Path] = None,
    *,
    promote_camera_megapixels: bool = True,
    promote_speaker_watts_rms: bool = True,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Build canonical-shaped product records for explicit opted-in private local preview."""
    loaded = load_public_beta_catalogue(
        data_dir,
        promote_camera_megapixels=promote_camera_megapixels,
        promote_speaker_watts_rms=promote_speaker_watts_rms,
    )
    sources = loaded["sources"]
    prov_products = loaded["prov_products"]
    preview_products: List[Dict[str, Any]] = []
    photos = load_preview_images(Path(data_dir) if data_dir is not None else DEFAULT_PUBLIC_BETA_DIR, loaded["products"])

    for rec in loaded["products"]:
        cat_id = rec["category"]
        cat_meta = CATEGORIES[cat_id]
        schema = get_category_schema(cat_id, external=True)
        fmap = schema.field_map()
        obj_specs = copy.deepcopy(rec.get("objective_specs") or {})
        states = copy.deepcopy(rec.get("spec_field_states") or {})
        capabilities = {
            k: v for k, v in obj_specs.items()
            if k in fmap and fmap[k].data_type == "bool" and isinstance(v, bool)
        }

        price_val = rec.get("price_inr")
        raw_ptype = rec.get("price_type")
        if raw_ptype == "MRP":
            ref_price_type = "official_mrp"
        elif raw_ptype == "current_offer":
            ref_price_type = "observed_offer"
        else:
            ref_price_type = "missing"

        price_src = sources.get(rec.get("price_source_id") or "")
        primary_src = sources.get(rec.get("source_id") or "")
        full_name = _product_full_name(rec["brand"], rec["name"])
        photo = photos.get(rec["id"])

        entry = _to_step6k_entry(rec, prov_products.get(rec["id"], {}), sources)
        caveats = _format_preview_caveats(rec)
        if entry["quarantine"]:
            caveats.append("Open research conflict. Excluded from recommendation diagnostics.")
        product: Dict[str, Any] = {
            "id": rec["id"],
            "category": cat_id,
            "brand": rec["brand"],
            "model": rec["name"],
            "full_name": full_name,
            "manufacturer_model_number": rec.get("model_number"),
            "mpn": rec.get("model_number"),
            "gtin_14": None,
            "region_code": rec.get("market") or "IN",
            "variant_label": rec.get("configuration"),
            "retailer_sku": rec.get("retailer_sku"),
            "price": price_val,
            "price_inr": price_val,
            "price_type": raw_ptype,
            "price_observation_date": rec.get("price_observation_date"),
            "price_source_id": rec.get("price_source_id"),
            "price_source_publisher": price_src.get("publisher") if price_src else None,
            "mrp_inr": entry["mrp_inr"],
            "price_retailer": entry["price_retailer"],
            "price_url": entry["price_url"],
            "price_conditionality": entry["price_conditionality"],
            "price_evidence_tier": entry["price_evidence_tier"],
            "availability": rec.get("availability"),
            "availability_checked": rec.get("availability_checked"),
            "image": f"/api/preview/photo/{rec['id']}" if photo else cat_meta["image"],
            "image_attribution": photo,
            "description": _format_preview_description(rec, cat_meta["name"]),
            "rating": None,
            "review_count": None,
            "purchase_url": None,
            "data_source": (
                f"Public-Beta Research Preview ({primary_src['publisher']})"
                if primary_src and primary_src.get("publisher")
                else "Public-Beta Research Preview"
            ),
            "is_demo": False,
            "is_active": False,
            "is_preview_only": True,
            "data_origin": "external",
            "lifecycle_status": "unknown",
            "spec_verification": "unverified",
            "variant_identity_status": entry["retail_identity_status"],
            "reference_price_type": ref_price_type,
            "reference_price_origin": "external",
            "reference_price_verification": "unverified",
            "last_updated": rec.get("price_observation_date") or rec.get("availability_checked") or loaded["review_date"],
            "last_verified": rec.get("price_observation_date"),
            "highlights": _format_preview_highlights(rec),
            "caveats": caveats,
            "capabilities": capabilities,
            "objective_specs": obj_specs,
            "spec_field_states": states,
            "field_provenance": entry["field_provenance"],
            "evaluations": {"metrics": {}, "scores": {}},
            "publication": {"eligible": False, "blockers": rec.get("publication_blockers") or []},
            "publication_eligible": False,
            "publication_blockers": list(rec.get("publication_blockers") or []),
            "verification_status": rec.get("verification_status"),
            "configuration_identity": entry["configuration_identity"],
            "missing_required": list(rec.get("missing_required") or []),
            "required_present": rec.get("required_present"),
            "required_total": rec.get("required_total"),
            "supplemental_facts": copy.deepcopy(rec.get("supplemental_facts") or {}),
            "validation_notes": list(rec.get("validation_notes") or []),
            "quarantine": copy.deepcopy(entry["quarantine"]),
            "source_urls": list(rec.get("source_urls") or []),
            "trust": {
                "data_origin": "external",
                "lifecycle_status": "unknown",
                "spec_verification": "unverified",
                "variant_identity_status": entry["retail_identity_status"],
                "reference_price_type": ref_price_type,
                "reference_price_origin": "external",
                "reference_price_verification": "unverified",
                "rating_origin": None,
                "rating_verification": "unverified",
            },
        }
        product["specs"] = build_legacy_specs_view(product)
        preview_products.append(product)

    metadata = {
        "review_date": loaded["review_date"],
        "total_products": len(preview_products),
        "promoted_camera_ids": loaded["promoted_camera_ids"],
        "promoted_speaker_ids": loaded["promoted_speaker_ids"],
    }
    return preview_products, metadata
