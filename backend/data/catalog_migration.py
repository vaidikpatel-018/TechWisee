"""
Catalogue Schema Migration, Evaluation Separation & Audit Module (Phase 2.1 — Step 2B).

Provides:
1. Structured evaluation payload builder (`build_evaluation_payload`) strictly
   separating TechWisee editorial/demo heuristic scores (`*_score`) from
   objective hardware specs (`objective_specs`).
2. Schema-aligned field-state classifier (`compute_spec_field_states`) covering
   all 12 registry categories, preserving genuine zero values (`allow_zero=True`)
   while flagging missing (`"missing"`) and inapplicable (`"not_applicable"`) specs.
3. Deterministic, reversible migration (`migrate_legacy_product`,
   `revert_to_legacy_record`) replacing artificial sentinels (`battery_hours=99`,
   `mic_score=0`, AC speaker `battery_hours=0`) with capability metadata and `None`.
4. Authoritative Step 2B migration audit generator (`build_migration_audit`).
"""

from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Tuple

from backend.categories.registry import CATEGORIES
from backend.categories.spec_schemas import (
    EDITORIAL_SCORE_FIELDS,
    get_category_schema,
)
from backend.data.compat import (
    CANONICAL_TO_LEGACY_KEY_MAP,
    LEGACY_SCORING_VERSION,
    LEGACY_TO_CANONICAL_KEY_MAP,
    SCHEMA_VERSION_STEP2B,
    summarize_compatibility_mappings,
)


EVALUATION_ORIGIN = "demo_editorial"
EVALUATION_VERIFICATION_STATUS = "unverified"
LEGACY_EVALUATION_SCALE = "/10"
LEGACY_EVALUATION_SCALE_MAX = 10.0
LEGACY_EVALUATION_SCALE_NOTE = (
    "Registry comparison_fields declare unit='/10' and UI formats scores out of 10; "
    "across all 441 present legacy slots observed values span 1.0–10.0 with no verified "
    "lower bound (0 vs 1) specified in legacy metadata."
)
EVALUATION_SOURCE_NOTE = (
    "TechWisee internal demo catalogue heuristics "
    "(migrated from legacy embedded *_score values; not an independent lab benchmark)"
)

LEGACY_BINARY_STORAGE_TB_IDS = frozenset({
    "lap-zenbook-14",
    "lap-zephyrus-g14",
    "lap-legion-5i",
    "lap-framework-13",
    "lap-xps-16",
})

WIRED_HEADPHONE_SENTINEL_IDS = frozenset({
    "hp-ath-m50x",
    "hp-beyer-dt770",
    "hp-senn-hd600",
})

AC_SPEAKER_SENTINEL_IDS = frozenset({
    "spk-edifier-mr4",
    "spk-audioengine-a2",
    "spk-yamaha-hs5",
    "spk-sonos-era100",
    "spk-sonos-era300",
    "spk-marshall-acton3",
    "spk-edifier-r1280db",
})


def build_evaluation_payload(
    category_id: str,
    scores: Dict[str, Optional[float]],
    *,
    not_applicable_scores: Iterable[str] = (),
    scale_map: Optional[Dict[str, str]] = None,
    default_scale: str = LEGACY_EVALUATION_SCALE,
    scoring_version: str = LEGACY_SCORING_VERSION,
    evaluation_origin: str = EVALUATION_ORIGIN,
    verification_status: str = EVALUATION_VERIFICATION_STATUS,
    source: str = EVALUATION_SOURCE_NOTE,
    evaluated_at: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Construct a structured evaluation object separated from hardware specs.
    Missing or inapplicable evaluation scores remain `None`, never `0`.
    Scale metadata reflects the legacy `/10` convention from `registry.py` and UI
    or an explicit per-metric override—never assuming `0-10` without evidence.
    Evaluation dates stay `None` unless genuinely known.
    """
    na_set = set(not_applicable_scores)
    custom_scales = scale_map or {}
    expected_keys = EDITORIAL_SCORE_FIELDS.get(category_id, tuple(sorted(scores.keys())))
    ordered_keys = list(expected_keys) + [k for k in sorted(scores.keys()) if k not in expected_keys]

    metrics: Dict[str, Dict[str, Any]] = {}
    clean_scores: Dict[str, Optional[float]] = {}

    for key in ordered_keys:
        raw_val = scores.get(key)
        if key in na_set:
            val = None
            status = "not_applicable"
        elif raw_val is None:
            val = None
            status = "missing"
        else:
            val = float(raw_val)
            status = "present"

        metric_scale = custom_scales.get(key, default_scale)
        scale_max = LEGACY_EVALUATION_SCALE_MAX if metric_scale == "/10" else None

        clean_scores[key] = val
        metrics[key] = {
            "metric": key,
            "value": val,
            "scale": metric_scale,
            "scale_max": scale_max,
            "status": status,
            "scoring_version": scoring_version,
            "evaluation_origin": evaluation_origin,
            "verification_status": verification_status,
            "is_independent_benchmark": False,
            "source": source,
            "evaluated_at": evaluated_at,
        }

    return {
        "scoring_version": scoring_version,
        "evaluation_origin": evaluation_origin,
        "verification_status": verification_status,
        "is_independent_benchmark": False,
        "scale": default_scale,
        "scale_note": LEGACY_EVALUATION_SCALE_NOTE,
        "source": source,
        "evaluated_at": evaluated_at,
        "metrics": metrics,
        "scores": clean_scores,
    }


def compute_spec_field_states(
    category_id: str,
    objective_specs: Dict[str, Any],
    *,
    not_applicable_fields: Iterable[str] = (),
) -> Dict[str, str]:
    """
    Classify every schema field for `category_id` into:
    `"present"` | `"missing"` | `"not_applicable"` | `"invalid"`.
    Genuine zero values (where `allow_zero=True`) classify cleanly as `"present"`.
    """
    schema = get_category_schema(category_id)
    explicit_na = set(not_applicable_fields) | set(schema.not_applicable_fields)
    states: Dict[str, str] = {}

    for fdef in schema.objective_fields:
        if fdef.key in explicit_na:
            states[fdef.key] = "not_applicable"
        else:
            states[fdef.key] = schema.classify_value(fdef.key, objective_specs.get(fdef.key))

    for na_key in sorted(schema.not_applicable_fields):
        if na_key not in states:
            states[na_key] = "not_applicable"

    # Also capture any extra non-schema objective keys explicitly present
    for extra_k, extra_v in objective_specs.items():
        if extra_k not in states:
            if extra_k in explicit_na:
                states[extra_k] = "not_applicable"
            else:
                states[extra_k] = "missing" if extra_v is None else "present"

    return states


def _derive_audio_capabilities(
    category_id: str,
    objective_specs: Dict[str, Any],
    *,
    description: str = "",
    highlights: Iterable[str] = (),
    caveats: Iterable[str] = (),
    scores: Optional[Dict[str, Optional[float]]] = None,
) -> Tuple[Dict[str, Any], set, List[Dict[str, Any]], List[str]]:
    """
    Derive hardware capability fields strictly from recorded legacy fields,
    recording explicit uncertainty assumptions whenever a capability was inferred
    rather than directly stated as an OEM hardware specification.
    """
    caps: Dict[str, Any] = {}
    na_specs: set = set()
    sentinel_events: List[Dict[str, Any]] = []
    assumptions: List[str] = []
    combined_text = " ".join([description, *highlights, *caveats]).lower()
    score_map = scores or {}

    if category_id == "headphones":
        is_wired = bool(objective_specs.get("is_wired"))
        is_wireless = bool(objective_specs.get("is_wireless"))
        conn_low = str(objective_specs.get("connectivity") or "").lower()
        passive_wired_only = is_wired and not is_wireless
        bat_powered = (
            not passive_wired_only
            if ("is_battery_powered" not in objective_specs)
            else bool(objective_specs["is_battery_powered"])
        )
        has_mic = (
            not passive_wired_only
            if ("has_microphone" not in objective_specs)
            else bool(objective_specs["has_microphone"])
        )
        power_src = objective_specs.get("power_source") or (
            "passive_wired" if not bat_powered else "rechargeable_battery"
        )

        has_cabled_input = any(tok in conn_low for tok in ("3.5mm", "2.5mm", "usb-c", "dongle"))
        explicit_cabled_bat_req = "requires battery even when cabled" in combined_text
        if not bat_powered:
            req_bat: Optional[bool] = False
            assumptions.append(
                "power_source='passive_wired' and requires_battery=False inferred from "
                "is_wired=True, is_wireless=False, and legacy battery_hours=99 placeholder (unverified demo data)."
            )
        elif explicit_cabled_bat_req:
            req_bat = True
        elif is_wireless and not has_cabled_input:
            req_bat = True
            assumptions.append(
                "requires_battery=True supported by wireless-only BT connectivity with no passive 3.5mm input listed."
            )
        else:
            # Wireless model also lists 3.5mm / USB-C / dongle; legacy text does not specify passive cabled playback
            req_bat = None
            assumptions.append(
                "requires_battery left unknown (None): legacy data lists 3.5mm/USB-C/dongle alongside wireless BT "
                "without stating whether passive cabled playback works with a depleted battery."
            )

        if not has_mic:
            if "microphone" in combined_text or "no mic" in combined_text:
                assumptions.append(
                    "has_microphone=False supported by explicit no-microphone caveat and legacy mic_score=0.0 placeholder."
                )
            else:
                assumptions.append(
                    "has_microphone=False inferred from legacy mic_score=0.0 placeholder and passive wired studio class; "
                    "not explicitly stated in legacy product caveats."
                )
        else:
            if score_map.get("mic_score") is not None and "mic" not in combined_text:
                assumptions.append(
                    "has_microphone=True inferred from positive legacy mic_score; not independently verified."
                )

        if power_src == "rechargeable_battery":
            assumptions.append(
                "power_source='rechargeable_battery' inferred from is_wireless=True and rated battery_hours (unverified demo data)."
            )

        caps = {
            "is_wired": is_wired,
            "is_wireless": is_wireless,
            "is_battery_powered": bat_powered,
            "requires_battery": req_bat,
            "has_microphone": has_mic,
            "power_source": power_src,
            "capabilities_origin": "derived_from_legacy_demo_data",
            "capabilities_verification": "unverified",
        }
        objective_specs["is_battery_powered"] = bat_powered
        objective_specs["requires_battery"] = req_bat
        objective_specs["has_microphone"] = has_mic
        objective_specs["power_source"] = power_src

        if not bat_powered:
            na_specs.add("battery_hours")
            raw_bat = objective_specs.get("battery_hours")
            if raw_bat == 99:
                sentinel_events.append({
                    "field": "battery_hours",
                    "legacy_value": 99,
                    "new_value": None,
                    "new_state": "not_applicable",
                    "reason": "Wired-only passive headphone has no internal battery.",
                })
            objective_specs["battery_hours"] = None

    elif category_id == "speakers":
        spk_type = str(objective_specs.get("speaker_type") or "").lower()
        is_portable = "portable" in spk_type
        if "is_battery_powered" in objective_specs:
            bat_powered = bool(objective_specs["is_battery_powered"])
        else:
            bat_powered = is_portable and (objective_specs.get("battery_hours") or 0) > 0
        power_src = objective_specs.get("power_source") or (
            "rechargeable_battery" if bat_powered else "ac_mains"
        )

        if not bat_powered:
            req_bat_spk: Optional[bool] = False
            if "ac power" in combined_text:
                assumptions.append(
                    "is_battery_powered=False and power_source='ac_mains' directly supported by explicit AC-power caveat."
                )
            else:
                assumptions.append(
                    "power_source='ac_mains' and is_battery_powered=False inferred from stationary speaker_type and "
                    "legacy battery_hours=0 placeholder; exact external power brick / USB-DAC power details unverified."
                )
        else:
            req_bat_spk = None
            assumptions.append(
                "is_battery_powered=True supported by portable speaker_type and positive battery_hours; "
                "requires_battery left unknown (None) because USB/AC-powered operation without battery is unreported."
            )

        caps = {
            "is_battery_powered": bat_powered,
            "requires_battery": req_bat_spk,
            "power_source": power_src,
            "capabilities_origin": "derived_from_legacy_demo_data",
            "capabilities_verification": "unverified",
        }
        objective_specs["is_battery_powered"] = bat_powered
        objective_specs["requires_battery"] = req_bat_spk
        objective_specs["power_source"] = power_src

        if not bat_powered:
            na_specs.add("battery_hours")
            raw_bat = objective_specs.get("battery_hours")
            if raw_bat == 0:
                sentinel_events.append({
                    "field": "battery_hours",
                    "legacy_value": 0,
                    "new_value": None,
                    "new_state": "not_applicable",
                    "reason": "AC-powered speaker has no internal battery.",
                })
            objective_specs["battery_hours"] = None

    elif category_id == "monitors":
        pd_w = objective_specs.get("usbc_pd_watts")
        if pd_w is not None:
            caps["supports_usbc_power_delivery"] = bool(pd_w > 0)
            caps["capabilities_origin"] = "derived_from_legacy_demo_data"
            caps["capabilities_verification"] = "unverified"
    elif category_id == "cameras":
        ibis = objective_specs.get("ibis_stops")
        if ibis is not None:
            caps["has_in_body_stabilization"] = bool(ibis > 0)
            caps["capabilities_origin"] = "derived_from_legacy_demo_data"
            caps["capabilities_verification"] = "unverified"
    elif category_id == "televisions":
        hdmi = objective_specs.get("hdmi_21_ports")
        if hdmi is not None:
            caps["supports_hdmi_21"] = bool(hdmi > 0)
            caps["capabilities_origin"] = "derived_from_legacy_demo_data"
            caps["capabilities_verification"] = "unverified"
    elif category_id == "microphones":
        caps["supports_usb"] = bool(objective_specs.get("supports_usb"))
        caps["supports_xlr"] = bool(objective_specs.get("supports_xlr"))
        caps["capabilities_origin"] = "derived_from_legacy_demo_data"
        caps["capabilities_verification"] = "unverified"
    elif category_id == "smartphones":
        if "has_telephoto" in objective_specs:
            caps["has_telephoto"] = bool(objective_specs.get("has_telephoto"))
            caps["capabilities_origin"] = "derived_from_legacy_demo_data"
            caps["capabilities_verification"] = "unverified"

    return caps, na_specs, sentinel_events, assumptions


def build_canonical_product(
    pid: str,
    category: str,
    brand: str,
    model: str,
    price: int,
    rating: float,
    reviews: int,
    description: str,
    objective_specs: Dict[str, Any],
    scores: Dict[str, Optional[float]],
    highlights: List[str],
    caveats: List[str],
    *,
    capabilities: Optional[Dict[str, Any]] = None,
    not_applicable_scores: Iterable[str] = (),
    not_applicable_specs: Iterable[str] = (),
    migration_notes: Optional[Dict[str, Any]] = None,
    data_origin: str = "demo",
    lifecycle_status: str = "unknown",
    spec_verification: str = "unverified",
    reference_price_type: str = "demo_reference",
    reference_price_origin: str = "demo",
    reference_price_verification: str = "unverified",
    data_source: str = "TechWisee Demo Reference Catalog",
    last_updated: str = "2026-12-02",
) -> Dict[str, Any]:
    """
    Build one authoritative Step 2B canonical product record with strict
    separation between `objective_specs` and `evaluations`, capability flags,
    and Step 2A field states.
    """
    schema = get_category_schema(category)
    clean_obj = dict(objective_specs)
    derived_caps, auto_na_specs, _, cap_assumptions = _derive_audio_capabilities(
        category,
        clean_obj,
        description=description,
        highlights=highlights,
        caveats=caveats,
        scores=scores,
    )
    final_caps = {**derived_caps, **(capabilities or {})}
    all_na_specs = set(auto_na_specs) | set(not_applicable_specs)

    field_states = compute_spec_field_states(
        category,
        clean_obj,
        not_applicable_fields=all_na_specs,
    )

    eval_payload = build_evaluation_payload(
        category,
        scores,
        not_applicable_scores=not_applicable_scores,
    )

    is_demo = data_origin == "demo"
    if is_demo:
        spec_verification = "unverified"
        reference_price_verification = "unverified"

    norm_level = "detailed_schema_mapped" if schema.detailed_normalization else "baseline_schema_mapped"
    ambiguities: List[str] = []
    if category == "laptops":
        if pid in LEGACY_BINARY_STORAGE_TB_IDS or clean_obj.get("storage_gb") == 1024:
            ambiguities.append("storage_gb=1024_legacy_binary_convention_vs_step2a_decimal_1000gb")
        if clean_obj.get("battery_wh") is None:
            ambiguities.append("optional_battery_wh_unreported")

    ext = "svg" if category in ("speakers", "tablets", "gaming") else "jpg"
    return {
        "id": pid,
        "category": category,
        "brand": brand,
        "model": model,
        "full_name": f"{brand} {model}",
        "price": price,
        "image": f"/static/images/cat-{category}.{ext}",
        "description": description,
        "rating": rating,
        "review_count": reviews,
        "purchase_url": f"https://example.com/demo-retailer/{category}/{pid}",
        "data_source": data_source,
        "is_demo": is_demo,
        "data_origin": data_origin,
        "lifecycle_status": lifecycle_status,
        "spec_verification": spec_verification,
        "reference_price_inr": price,
        "reference_price_type": reference_price_type,
        "reference_price_origin": reference_price_origin,
        "reference_price_verification": reference_price_verification,
        "trust": {
            "data_origin": data_origin,
            "lifecycle_status": lifecycle_status,
            "spec_verification": spec_verification,
            "reference_price_type": reference_price_type,
            "reference_price_origin": reference_price_origin,
            "reference_price_verification": reference_price_verification,
            "rating_origin": data_origin,
            "rating_verification": "unverified" if is_demo else spec_verification,
        },
        "last_updated": last_updated,
        "highlights": list(highlights),
        "caveats": list(caveats),
        "schema_version": SCHEMA_VERSION_STEP2B,
        "schema_normalization_level": norm_level,
        "capabilities": final_caps,
        "objective_specs": clean_obj,
        "spec_field_states": field_states,
        "evaluations": eval_payload,
        "migration_meta": {
            "migration_step": "phase2_1_step2b",
            "schema_normalization_level": norm_level,
            "is_fully_normalized": False,
            "is_factually_verified": False,
            "removed_sentinels": list((migration_notes or {}).get("removed_sentinels") or []),
            "ambiguities": sorted(set(ambiguities + list((migration_notes or {}).get("ambiguities") or []))),
            "capability_assumptions": sorted(set(cap_assumptions + list((migration_notes or {}).get("capability_assumptions") or []))),
            "storage_unit_basis": (
                "legacy_binary_1024_preserved"
                if clean_obj.get("storage_gb") == 1024
                else ("legacy_gb_preserved" if "storage_gb" in clean_obj else "not_applicable")
            ),
        },
    }


def migrate_legacy_product(legacy_record: Dict[str, Any]) -> Dict[str, Any]:
    """
    Deterministically migrate one pre-Step-2B product dict into the canonical
    Step 2B structure without modifying input in place.
    """
    cat = legacy_record["category"]
    raw_specs = dict(legacy_record.get("specs") or {})
    legacy_to_canon = LEGACY_TO_CANONICAL_KEY_MAP.get(cat, {})

    raw_obj: Dict[str, Any] = {}
    raw_scores: Dict[str, Optional[float]] = {}

    for k, v in raw_specs.items():
        if k.endswith("_score"):
            raw_scores[k] = v
        else:
            canon_k = legacy_to_canon.get(k, k)
            raw_obj[canon_k] = v

    # Map optional battery_wh explicitly for laptops and optional gpu for smartphones if absent
    if cat == "laptops" and "battery_wh" not in raw_obj:
        raw_obj["battery_wh"] = None
    if cat == "smartphones" and "gpu" not in raw_obj:
        raw_obj["gpu"] = None

    caps, na_specs, sentinel_events, cap_assumptions = _derive_audio_capabilities(
        cat,
        raw_obj,
        description=legacy_record.get("description", ""),
        highlights=legacy_record.get("highlights") or [],
        caveats=legacy_record.get("caveats") or [],
        scores=raw_scores,
    )
    na_scores: set = set()
    if cat == "headphones" and caps.get("has_microphone") is False:
        if raw_scores.get("mic_score") == 0 or raw_scores.get("mic_score") == 0.0:
            sentinel_events.append({
                "field": "mic_score",
                "legacy_value": 0.0,
                "new_value": None,
                "new_state": "not_applicable",
                "reason": "Wired studio headphone has no built-in microphone; 0.0 was an inapplicable placeholder, not a quality score.",
            })
        raw_scores["mic_score"] = None
        na_scores.add("mic_score")

    return build_canonical_product(
        pid=legacy_record["id"],
        category=cat,
        brand=legacy_record["brand"],
        model=legacy_record["model"],
        price=legacy_record["price"],
        rating=legacy_record["rating"],
        reviews=legacy_record["review_count"],
        description=legacy_record["description"],
        objective_specs=raw_obj,
        scores=raw_scores,
        highlights=legacy_record.get("highlights") or [],
        caveats=legacy_record.get("caveats") or [],
        capabilities=caps,
        not_applicable_scores=na_scores,
        not_applicable_specs=na_specs,
        migration_notes={"removed_sentinels": sentinel_events, "capability_assumptions": cap_assumptions},
        data_origin=legacy_record.get("data_origin", "demo"),
        lifecycle_status=legacy_record.get("lifecycle_status", "unknown"),
        spec_verification=legacy_record.get("spec_verification", "unverified"),
        reference_price_type=legacy_record.get("reference_price_type", "demo_reference"),
        reference_price_origin=legacy_record.get("reference_price_origin", "demo"),
        reference_price_verification=legacy_record.get("reference_price_verification", "unverified"),
        data_source=legacy_record.get("data_source", "TechWisee Demo Reference Catalog"),
        last_updated=legacy_record.get("last_updated", "2026-12-02"),
    )


def revert_to_legacy_record(canonical: Dict[str, Any]) -> Dict[str, Any]:
    """
    Reversible downgrade helper reconstructing pre-Step-2B flat `specs` layout
    using recorded `migration_meta["removed_sentinels"]` and key aliases.
    """
    cat = canonical["category"]
    obj = canonical.get("objective_specs") or {}
    eval_scores = (canonical.get("evaluations") or {}).get("scores") or {}
    alias_map = CANONICAL_TO_LEGACY_KEY_MAP.get(cat, {})
    exclude = {"is_battery_powered", "requires_battery", "has_microphone", "power_source"}

    legacy_specs: Dict[str, Any] = {}
    for k, v in obj.items():
        if k in exclude:
            continue
        if v is not None:
            legacy_specs[alias_map.get(k, k)] = v

    for k, v in eval_scores.items():
        if v is not None:
            legacy_specs[k] = v

    for s in (canonical.get("migration_meta") or {}).get("removed_sentinels") or []:
        legacy_specs[s["field"]] = s["legacy_value"]

    reverted = {
        k: canonical[k]
        for k in (
            "id", "category", "brand", "model", "full_name", "price", "image",
            "description", "rating", "review_count", "purchase_url", "data_source",
            "is_demo", "data_origin", "lifecycle_status", "spec_verification",
            "reference_price_inr", "reference_price_type", "reference_price_origin",
            "reference_price_verification", "trust", "last_updated", "highlights", "caveats",
        )
        if k in canonical
    }
    reverted["specs"] = legacy_specs
    return reverted


def build_migration_audit(
    canonical_products: List[Dict[str, Any]],
    serialized_products: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Build deterministic verification and audit statistics for Step 2B migration."""
    cat_counts = dict(Counter(p["category"] for p in canonical_products))
    eval_metrics_total = 0
    eval_present = 0
    eval_na = 0
    eval_missing = 0
    sentinels_removed: List[Dict[str, Any]] = []
    genuine_zeros_preserved: List[Dict[str, Any]] = []
    missing_counts_by_cat: Dict[str, Dict[str, int]] = {}
    ambiguities_by_id: Dict[str, List[str]] = {}
    norm_levels: Dict[str, str] = {}

    for p in canonical_products:
        cat = p["category"]
        pid = p["id"]
        norm_levels.setdefault(cat, p.get("schema_normalization_level", "baseline_schema_mapped"))

        eval_metrics = (p.get("evaluations") or {}).get("metrics") or {}
        for mk, mv in eval_metrics.items():
            eval_metrics_total += 1
            st = mv.get("status")
            if st == "present":
                eval_present += 1
            elif st == "not_applicable":
                eval_na += 1
            else:
                eval_missing += 1

        states = p.get("spec_field_states") or {}
        cat_bucket = missing_counts_by_cat.setdefault(cat, {"present": 0, "missing": 0, "not_applicable": 0, "invalid": 0})
        for fk, fstate in states.items():
            cat_bucket[fstate] = cat_bucket.get(fstate, 0) + 1
            val = (p.get("objective_specs") or {}).get(fk)
            if fstate == "present" and isinstance(val, (int, float)) and not isinstance(val, bool) and val == 0:
                genuine_zeros_preserved.append({"id": pid, "category": cat, "field": fk, "value": val})

        for rem in (p.get("migration_meta") or {}).get("removed_sentinels") or []:
            sentinels_removed.append({"id": pid, "category": cat, **rem})

        amb = (p.get("migration_meta") or {}).get("ambiguities") or []
        if amb:
            ambiguities_by_id[pid] = list(amb)

    serialized_leak_check = 0
    if serialized_products:
        for sp in serialized_products:
            sp_specs = sp.get("specs") or {}
            if sp["category"] == "headphones" and (sp_specs.get("battery_hours") == 99 or sp_specs.get("mic_score") == 0):
                serialized_leak_check += 1
            if sp["category"] == "speakers" and sp.get("capabilities", {}).get("is_battery_powered") is False and sp_specs.get("battery_hours") == 0:
                serialized_leak_check += 1

    return {
        "migration_step": "phase2_1_step2b",
        "schema_version": SCHEMA_VERSION_STEP2B,
        "counts": {
            "products_before": len(canonical_products),
            "products_after": len(canonical_products),
            "unique_ids": len({p["id"] for p in canonical_products}),
            "categories_before": len(CATEGORIES),
            "categories_after": len(cat_counts),
            "category_counts_after": {k: cat_counts.get(k, 0) for k in CATEGORIES},
        },
        "evaluations": {
            "total_metric_slots": eval_metrics_total,
            "present_scores": eval_present,
            "not_applicable_scores": eval_na,
            "missing_scores": eval_missing,
            "scale": LEGACY_EVALUATION_SCALE,
            "scale_note": LEGACY_EVALUATION_SCALE_NOTE,
            "scoring_version": LEGACY_SCORING_VERSION,
            "evaluation_origin": EVALUATION_ORIGIN,
            "verification_status": EVALUATION_VERIFICATION_STATUS,
        },
        "sentinels_removed": {
            "total_removed": len(sentinels_removed),
            "records_affected": len({s["id"] for s in sentinels_removed}),
            "sentinel_leaks_in_serialized_api": serialized_leak_check,
            "details": sentinels_removed,
        },
        "genuine_zeros_preserved": {
            "total": len(genuine_zeros_preserved),
            "details": genuine_zeros_preserved,
        },
        "unresolved_ambiguities": ambiguities_by_id,
        "missing_specification_counts": missing_counts_by_cat,
        "schema_normalization_levels": norm_levels,
        "compatibility_mappings": summarize_compatibility_mappings(),
        "behavioral_differences": [
            (
                "API product payloads preserve all existing top-level keys and `specs` values, "
                "except artificial sentinels (`battery_hours=99`, `mic_score=0` on passive wired "
                "headphones and `battery_hours=0` on AC-powered speakers) are now `None` (`null`) "
                "in both canonical `objective_specs`/`evaluations` and derived `specs`, with hardware "
                "applicability conveyed via `capabilities` and `spec_field_states`."
            ),
            (
                "Recommender ranking math and category baselines remain identical in Step 2B via "
                "the narrow internal compatibility bridge in `compat.extract_recommender_feature_row()`; "
                "missing/inapplicable feature weighting policy for headphones is deferred to Step 2C."
            ),
        ],
    }
