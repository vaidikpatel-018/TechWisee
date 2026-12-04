"""
Versioned Evaluation Selection & Precedence Configuration (Python Domain Config).

Keeps evaluation-version precedence out of persistence internals and enforces
metric semantics + compatible scales + scoring versions cleanly before source trust.
"""

from typing import Any, Dict, Iterable, List, Optional, Tuple

from backend.categories.spec_schemas import EDITORIAL_SCORE_FIELDS
from backend.data.catalog_migration import (
    EVALUATION_ORIGIN,
    EVALUATION_SOURCE_NOTE,
    EVALUATION_VERIFICATION_STATUS,
    LEGACY_EVALUATION_SCALE,
    LEGACY_EVALUATION_SCALE_MAX,
    LEGACY_EVALUATION_SCALE_NOTE,
)
from backend.data.compat import LEGACY_SCORING_VERSION

# Ordered highest precedence -> fallback version (versioned Python configuration)
SCORING_VERSION_PRECEDENCE: Tuple[str, ...] = (
    "step4_verified_v2",
    LEGACY_SCORING_VERSION,
)

# Compatible canonical evaluation origins ordered highest precedence -> lowest
EVALUATION_ORIGIN_PRECEDENCE: Dict[str, int] = {
    "lab_benchmark": 0,
    "editorial_review": 1,
    "derived_heuristic": 2,
    "demo_editorial": 3,
}

# Compatible scales recognized for category evaluation aggregation (lower = preferred)
COMPATIBLE_SCALE_PRECEDENCE: Dict[Optional[str], int] = {
    "/10": 0,
    "0-10": 1,
    "0-100": 2,
}

SOURCE_TRUST_PRECEDENCE: Dict[str, int] = {
    "official_oem": 0,
    "verified_feed": 1,
    "provisional": 2,
    "unverified": 3,
}

VERIFICATION_PRECEDENCE: Dict[str, int] = {
    "verified": 0,
    "stale": 1,
    "unverified": 2,
}


def _scoring_version_rank(scoring_version: str) -> Tuple[int, str]:
    try:
        return (SCORING_VERSION_PRECEDENCE.index(scoring_version), scoring_version)
    except ValueError:
        return (len(SCORING_VERSION_PRECEDENCE), scoring_version)


def _scale_rank(scale_label: Optional[str]) -> Tuple[int, str]:
    if scale_label in COMPATIBLE_SCALE_PRECEDENCE:
        return (COMPATIBLE_SCALE_PRECEDENCE[scale_label], scale_label or "")
    return (len(COMPATIBLE_SCALE_PRECEDENCE), scale_label or "")


def _metric_candidate_sort_key(row: Dict[str, Any]) -> Tuple[Any, ...]:
    """
    Deterministic evaluation candidate priority:
    1. Expected metric relevance / verified vs demo verification tier
    2. Compatible scale normalization rank
    3. Configured scoring_version precedence
    4. Evaluation origin & independent benchmark status
    5. Data source trust tier
    6. Most recent evaluation timestamp, then row id
    """
    verif_rank = VERIFICATION_PRECEDENCE.get(str(row.get("verification_status", "unverified")), 99)
    indep_rank = 0 if row.get("is_independent_benchmark") else 1
    origin_rank = EVALUATION_ORIGIN_PRECEDENCE.get(str(row.get("evaluation_origin", "demo_editorial")), 99)
    scale_rank = _scale_rank(row.get("scale_label"))
    ver_rank = _scoring_version_rank(str(row.get("scoring_version", "")))
    trust_rank = SOURCE_TRUST_PRECEDENCE.get(str(row.get("source_trust_tier", "unverified")), 99)
    eval_ts = row.get("evaluated_at")
    ts_rank = (0, -eval_ts.timestamp()) if eval_ts is not None else (1, 0.0)
    return (
        scale_rank,
        ver_rank,
        verif_rank,
        indep_rank,
        origin_rank,
        trust_rank,
        ts_rank,
        int(row.get("id") or 0),
    )


def assemble_variant_evaluation_payload(
    category_id: str,
    eval_rows: Iterable[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Build structured canonical `evaluations` dictionary deterministically from
    `product_evaluations` rows without dropping unknown scale bounds or metric provenance.
    """
    rows = list(eval_rows)
    if not rows:
        return {
            "scoring_version": None,
            "evaluation_origin": None,
            "verification_status": "unverified",
            "is_independent_benchmark": False,
            "scale": None,
            "scale_note": "",
            "source": None,
            "evaluated_at": None,
            "metrics": {},
            "scores": {},
        }

    expected_keys = EDITORIAL_SCORE_FIELDS.get(category_id, ())
    rows_by_metric: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        rows_by_metric.setdefault(row["metric_key"], []).append(row)

    ordered_keys = list(expected_keys) + sorted(k for k in rows_by_metric.keys() if k not in expected_keys)
    winners: Dict[str, Dict[str, Any]] = {}
    for mkey in ordered_keys:
        cands = rows_by_metric.get(mkey)
        if not cands:
            continue
        cands_sorted = sorted(cands, key=_metric_candidate_sort_key)
        winners[mkey] = cands_sorted[0]

    if not winners:
        return assemble_variant_evaluation_payload(category_id, [])

    # Determine dominant cohort metadata from highest-priority present metric winner
    dominant_pool = [w for w in winners.values() if w.get("metric_status") == "present"] or list(winners.values())
    dominant = sorted(dominant_pool, key=_metric_candidate_sort_key)[0]

    metrics: Dict[str, Dict[str, Any]] = {}
    scores: Dict[str, Optional[float]] = {}
    for mkey in ordered_keys:
        if mkey not in winners:
            continue
        w = winners[mkey]
        raw_val = w.get("metric_value")
        val = float(raw_val) if (w.get("metric_status") == "present" and raw_val is not None) else None
        eval_dt = w.get("evaluated_at")
        eval_iso = eval_dt.isoformat() if eval_dt is not None else None
        scale_max = float(w["scale_max"]) if w.get("scale_max") is not None else None
        scores[mkey] = val
        metric_entry: Dict[str, Any] = {
            "metric": mkey,
            "value": val,
            "scale": w.get("scale_label"),
            "scale_max": scale_max,
            "status": w["metric_status"],
            "scoring_version": w["scoring_version"],
            "evaluation_origin": w["evaluation_origin"],
            "verification_status": w["verification_status"],
            "is_independent_benchmark": bool(w["is_independent_benchmark"]),
            "source": w.get("source_note") or w.get("source_display_name") or EVALUATION_SOURCE_NOTE,
            "evaluated_at": eval_iso,
        }
        if w.get("scale_min") is not None:
            metric_entry["scale_min"] = float(w["scale_min"])
        if w.get("evidence_url"):
            metric_entry["evidence_url"] = w["evidence_url"]
        metrics[mkey] = metric_entry

    dom_eval_dt = dominant.get("evaluated_at")
    return {
        "scoring_version": dominant["scoring_version"],
        "evaluation_origin": dominant["evaluation_origin"],
        "verification_status": dominant["verification_status"],
        "is_independent_benchmark": bool(dominant["is_independent_benchmark"]),
        "scale": dominant.get("scale_label") or LEGACY_EVALUATION_SCALE,
        "scale_note": dominant.get("scale_note") or LEGACY_EVALUATION_SCALE_NOTE,
        "source": dominant.get("source_note") or dominant.get("source_display_name") or EVALUATION_SOURCE_NOTE,
        "evaluated_at": dom_eval_dt.isoformat() if dom_eval_dt is not None else None,
        "metrics": metrics,
        "scores": scores,
    }
