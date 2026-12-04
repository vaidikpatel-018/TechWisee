"""
Centralized Compatibility Adapter & Product Serializer (Phase 2.1 — Step 2B).

Maintains a single authoritative canonical catalog source while deriving:
1. `specs`: read-only backward-compatible dictionary for Flask endpoints, search,
   comparison, and frontend JS components—WITHOUT re-injecting artificial
   sentinel values (wired headphone battery_hours=99, wired mic_score=0, or
   AC speaker battery_hours=0 remain `None`).
2. `extract_recommender_feature_row()`: numeric feature extraction for the
   Step 2B unchanged Pandas/MinMaxScaler recommender pipeline. Where a legacy
   ranking weight still depends on a removed sentinel on wired headphones
   (`battery_hours`, `mic_score`), Step 2B documents and defers that ranking
   policy change to Step 2C while preserving baseline ranking parity.
"""

import copy
from typing import Any, Dict, Tuple


SCHEMA_VERSION_STEP2B = "step2b_v1"
LEGACY_SCORING_VERSION = "legacy_demo_v1"

# Explicit mapping from canonical Step 2A field keys to legacy catalog/UI keys
CANONICAL_TO_LEGACY_KEY_MAP: Dict[str, Dict[str, str]] = {
    "laptops": {
        "processor": "cpu_label",
        "gpu": "gpu_label",
        "display_size_in": "screen_in",
    },
    "smartphones": {
        "processor": "chipset",
        "display_size_in": "screen_in",
    },
}

LEGACY_TO_CANONICAL_KEY_MAP: Dict[str, Dict[str, str]] = {
    cat: {legacy_k: canon_k for canon_k, legacy_k in mapping.items()}
    for cat, mapping in CANONICAL_TO_LEGACY_KEY_MAP.items()
}


# Capability fields live natively on `canonical["capabilities"]` and `objective_specs`
# rather than leaking into legacy UI `Additional Specifications` leftover sections.
_LEGACY_SPECS_EXCLUDE = frozenset({
    "is_battery_powered",
    "requires_battery",
    "has_microphone",
    "power_source",
})


def build_legacy_specs_view(canonical: Dict[str, Any]) -> Dict[str, Any]:
    """
    Derive the legacy-compatible `specs` dictionary strictly from canonical
    `objective_specs` and `evaluations`, never emitting artificial sentinels.
    """
    cat = canonical["category"]
    obj = canonical.get("objective_specs") or {}
    evals = canonical.get("evaluations") or {}
    scores = evals.get("scores") or {}
    states = canonical.get("spec_field_states") or {}
    key_map = CANONICAL_TO_LEGACY_KEY_MAP.get(cat, {})

    compat_specs: Dict[str, Any] = {}

    for canon_k, val in obj.items():
        if canon_k in _LEGACY_SPECS_EXCLUDE:
            continue
        legacy_k = key_map.get(canon_k, canon_k)
        # Keep non-None objective values cleanly; preserve battery_hours=None on
        # inapplicable wired/AC audio so callers never see sentinels (99 or 0).
        if val is not None:
            compat_specs[legacy_k] = val
        elif states.get(canon_k) == "not_applicable" and canon_k == "battery_hours":
            compat_specs[legacy_k] = None

    for metric_key, score_val in scores.items():
        metric_meta = (evals.get("metrics") or {}).get(metric_key, {})
        if score_val is not None:
            compat_specs[metric_key] = score_val
        elif metric_meta.get("status") == "not_applicable":
            # Explicitly expose None rather than artificial 0.0 sentinel
            compat_specs[metric_key] = None

    return compat_specs


def serialize_product(canonical: Dict[str, Any]) -> Dict[str, Any]:
    """
    Produce an isolated API- and engine-ready serialized product dictionary from a
    single canonical record, attaching a derived read-only `specs` compatibility view.
    Deep copies all nested structures so serialized consumers can never mutate
    the canonical source of truth through shared nested dicts or lists.
    """
    serialized = copy.deepcopy(canonical)
    serialized["specs"] = build_legacy_specs_view(serialized)
    return serialized


def get_spec_or_eval(product: Dict[str, Any], key: str, default: Any = None) -> Any:
    """
    Resolve an attribute or evaluation score cleanly from a product dictionary.
    Prefers `specs` when present (so mutated test copies still work), falling back
    to canonical `objective_specs` and `evaluations.scores`.
    """
    specs = product.get("specs")
    if isinstance(specs, dict) and key in specs:
        return specs[key]

    obj = product.get("objective_specs") or {}
    if key in obj:
        return obj[key]

    cat = product.get("category", "")
    canon_alias = LEGACY_TO_CANONICAL_KEY_MAP.get(cat, {}).get(key)
    if canon_alias and canon_alias in obj:
        return obj[canon_alias]

    scores = (product.get("evaluations") or {}).get("scores") or {}
    if key in scores:
        return scores[key]

    return default


def get_field_state(product: Dict[str, Any], key: str) -> str:
    """Return canonical field state (`present`, `missing`, `not_applicable`, `invalid`)."""
    states = product.get("spec_field_states") or {}
    if key in states:
        return states[key]
    cat = product.get("category", "")
    canon_alias = LEGACY_TO_CANONICAL_KEY_MAP.get(cat, {}).get(key)
    if canon_alias and canon_alias in states:
        return states[canon_alias]
    metrics = (product.get("evaluations") or {}).get("metrics") or {}
    if key in metrics and "status" in metrics[key]:
        return metrics[key]["status"]
    val = get_spec_or_eval(product, key)
    return "missing" if val is None else "present"


def extract_recommender_feature_row(product: Dict[str, Any]) -> Dict[str, Any]:
    """
    Build one canonical feature row for recommender inspection or diagnostics.

    Reads objective specs, capabilities, and separated evaluation scores without
    injecting artificial sentinel values (`99`, `0.0`, or proxy weights). Genuine
    `None` values for missing or `not_applicable` fields remain `None`.
    """
    row: Dict[str, Any] = {
        "id": product["id"],
        "brand": product["brand"],
        "model": product["model"],
        "price": float(product["price"]) if product.get("price") is not None else None,
        "rating": float(product["rating"]) if product.get("rating") is not None else None,
    }

    compat_view = (
        dict(product["specs"])
        if isinstance(product.get("specs"), dict)
        else build_legacy_specs_view(product)
    )
    row.update(compat_view)

    # Preserve explicit capability fields and verification metadata cleanly
    for cap_key, cap_val in (product.get("capabilities") or {}).items():
        if cap_key not in row:
            row[cap_key] = cap_val

    return row


def summarize_compatibility_mappings() -> Dict[str, Any]:
    """Document compatibility field mappings and canonical engine reads for auditability."""
    return {
        "canonical_to_legacy_aliases": CANONICAL_TO_LEGACY_KEY_MAP,
        "derived_legacy_specs_rule": (
            "`product['specs']` is read-only derived at build/serialize time from canonical "
            "`objective_specs` and `evaluations['scores']`; sentinel values (battery_hours=99, "
            "mic_score=0.0, AC speaker battery_hours=0) are excluded (remain None)."
        ),
        "recommender_reads_canonical_states": (
            "Step 2C recommender consumes canonical `objective_specs`, `capabilities`, "
            "`spec_field_states`, and `evaluations` directly with zero artificial sentinel injection."
        ),
    }
