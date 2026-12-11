"""
TechWisee Step 2C Content-Based Recommendation Engine.

Orchestrates capability-aware constraint filtering, adaptive budget policy,
domain-anchored diminishing-returns utility curves, explicit evidence-coverage
adjustment, and grounded human-friendly explanations:
1. Resolves verified retailer pricing vs honest demo reference pricing without
   inventing 0 for unknown prices.
2. Enforces capability-aware hard constraints strictly (distinguishing confirmed
   passes, confirmed failures, and unknown capability states cleanly).
3. Treats budgets as flexible targets by default (smooth monotonic tolerance) and
   enforces zero tolerance when `budget_strict=True`.
4. Scores qualified products via weighted multi-attribute domain utility +
   coverage-adjusted uncertainty handling (`step2c_weighted_utility_v1`).
5. Never silently relaxes essential constraints or budgets; requires explicit
   approval before returning violated alternatives.
"""

import math
from typing import Any, Dict, List, Optional

from backend.categories.registry import CATEGORIES
from backend.data.compat import is_external_product
from backend.engine.budget_policy import (
    compute_budget_tradeoff_adjustment,
    resolve_budget_target,
    resolve_effective_price,
)
from backend.engine.constraints import evaluate_constraints, extract_constraints
from backend.engine.explanations import build_product_explanation
from backend.engine.objective_features import OBJECTIVE_CATEGORIES
from backend.engine.profiler import build_tech_profile
from backend.engine.utility_model import (
    ALGORITHM_VERSION,
    DEFAULT_SCORING_CONFIG,
    OBJECTIVE_ALGORITHM_VERSION,
    compute_dynamic_weights,
    score_candidate,
)
from backend.repositories import (
    OfferRepository,
    ProductRepository,
    RepositoryContainer,
    resolve_repositories,
)

# Provisional engineering heuristic, pending empirical calibration.
MIN_EXTERNAL_EVIDENCE_COVERAGE = 0.5


def _has_external_evidence_coverage(scoring: Dict[str, Any]) -> bool:
    coverage = scoring["evidence_coverage_unrounded"]
    return coverage >= MIN_EXTERNAL_EVIDENCE_COVERAGE or math.isclose(
        coverage, MIN_EXTERNAL_EVIDENCE_COVERAGE, rel_tol=0.0, abs_tol=1e-12,
    )


def assess_specification_recommendation(product: dict, answers: dict, mandatory_flags: dict) -> dict:
    """Assess a staged specification projection without prices, offers or repositories."""
    category = product["category"]
    objective = is_external_product(product) and category in OBJECTIVE_CATEGORIES
    weights = compute_dynamic_weights(category, answers, objective=objective)
    scoring = score_candidate(product, category, answers, weights, set(), {}, objective=objective)
    enough_evidence = _has_external_evidence_coverage(scoring)
    blockers = []
    if not enough_evidence:
        blockers.append({"code": "insufficient_weighted_evidence", "field": "specifications"})
    budget = resolve_budget_target(category, answers, mandatory_flags)
    constraints = []
    for constraint in extract_constraints(category, answers, mandatory_flags, budget):
        status, message = constraint["eval_fn"](product, {"has_price": False, "effective_price": None})
        constraints.append({"question_id": constraint["question_id"], "field": constraint["field"],
                            "label": constraint["label"],
                            "status": status, "reason": message})
        if status != "pass":
            blockers.append({"code": "requirement_unknown" if status == "unknown" else "requirement_failed",
                             "field": constraint["question_id"], "reason": message})
    return {"evidence_coverage": scoring["evidence_coverage"],
            "minimum_evidence_coverage": MIN_EXTERNAL_EVIDENCE_COVERAGE,
            "evidence_eligible": enough_evidence,
            "constraints_satisfied": all(item["status"] == "pass" for item in constraints),
            "constraints": constraints,
            "known_suitability": scoring["known_suitability"],
            "suitability_score": scoring["suitability_score"],
            "feature_contributions": scoring["feature_contributions"],
            "missing_weighted_features": scoring["missing_features"], "blockers": blockers}


def recommend_products(
    category_id: str,
    answers: Dict[str, Any],
    mandatory_flags: Optional[Dict[str, bool]] = None,
    limit: int = 8,
    *,
    include_relaxed_alternatives: bool = False,
    allow_budget_violation_preview: bool = False,
    as_of_date: Optional[Any] = None,
    candidate_products: Optional[List[Dict[str, Any]]] = None,
    product_repo: Optional[ProductRepository] = None,
    offer_repo: Optional[OfferRepository] = None,
    repositories: Optional[RepositoryContainer] = None,
) -> Dict[str, Any]:
    """
    Generate capability-filtered, suitability-ranked electronics recommendations.
    """
    if category_id not in CATEGORIES:
        raise ValueError(f"Unknown category: {category_id}")

    repos = resolve_repositories(
        repositories,
        product_repo=product_repo,
        offer_repo=offer_repo,
    )

    flags = dict(mandatory_flags or {})
    if "budget" not in flags:
        flags["budget"] = False
    if category_id == "microphones" and "connection" not in flags:
        flags["connection"] = True

    profile = build_tech_profile(category_id, answers, flags)
    budget_info = resolve_budget_target(category_id, answers, flags)
    products = (
        list(candidate_products)
        if candidate_products is not None
        else repos.products.list_by_category(category_id)
    )
    weights = compute_dynamic_weights(category_id, answers)
    uses_objective_weights = category_id in OBJECTIVE_CATEGORIES and any(map(is_external_product, products))
    objective_weights = compute_dynamic_weights(category_id, answers, objective=True) if uses_objective_weights else {}
    methodology = {
        "algorithm_version": ALGORITHM_VERSION,
        "engine": "TechWisee Weighted Utility Engine (Capability Filtering + Domain Utility Curves + Evidence Coverage)",
        "is_trained_ml": False,
        "budget_policy_version": budget_info["policy_version"],
        "active_weights": {k: round(v, 3) for k, v in weights.items()},
    }
    if uses_objective_weights:
        external_weights = {k: round(v, 3) for k, v in objective_weights.items()}
        if all(map(is_external_product, products)):
            methodology.update(algorithm_version=OBJECTIVE_ALGORITHM_VERSION, active_weights=external_weights)
        else:
            methodology["external_active_weights"] = external_weights

    if not products:
        return {
            "category_id": category_id,
            "profile": profile,
            "total_catalog_count": 0,
            "matched_count": 0,
            "recommendations": [],
            "fallback": {
                "triggered": True,
                "message": "No products are available in this category yet.",
                "active_constraints": [],
                "diagnostics": [],
                "relaxed_alternatives": [],
                "relaxed_constraints": [],
                "preview_only": bool(include_relaxed_alternatives),
                "strict_budget_enforced_in_preview": bool(budget_info["budget_strict"] and not allow_budget_violation_preview),
                "near_match_count": 0,
                "budget_excluded_near_match_count": 0,
                "requires_explicit_approval": True,
            },
            "methodology": methodology,
        }

    # Batch-fetch active offers once to prevent N+1 OfferRepository lookups
    offer_entries = repos.offers.get_offers_by_product_ids([p["id"] for p in products])
    radar_disclosure = repos.offers.get_disclosure()
    price_map = {
        p["id"]: resolve_effective_price(
            p,
            as_of_date=as_of_date,
            radar_entry=offer_entries.get(p["id"]),
            radar_disclosure=radar_disclosure,
        )
        for p in products
    }
    constraints = extract_constraints(category_id, answers, flags, budget_info)
    eval_result = evaluate_constraints(products, price_map, constraints)
    passed_products = eval_result["passed_products"]
    preferred_brands = set(profile.get("preferred_brands") or [])
    prioritize_value = answers.get("priority") == "value"

    def score_for_recommendation(product):
        external = is_external_product(product)
        publication = product.get("publication") or {}
        if external:
            if product.get("spec_verification") != "verified" or publication.get("eligible") is False:
                return None
            if "publication" in product and isinstance(product["publication"], dict):
                pub_caps = publication.get("capabilities") or {}
                if not pub_caps or pub_caps.get("personalized_recommendations") is not True:
                    return None
        objective = external and uses_objective_weights
        tradeoff = compute_budget_tradeoff_adjustment(
            effective_price=price_map[product["id"]].get("effective_price"),
            target_price=budget_info.get("target_price"),
            permitted_max_price=budget_info.get("permitted_max_price"),
            budget_strict=bool(budget_info["budget_strict"]),
            prioritize_value=prioritize_value,
        )
        scoring = score_candidate(
            product=product,
            category_id=category_id,
            answers=answers,
            weights=objective_weights if objective else weights,
            preferred_brands=preferred_brands,
            budget_tradeoff=tradeoff,
            config=DEFAULT_SCORING_CONFIG,
            objective=objective,
        )
        if external and not _has_external_evidence_coverage(scoring):
            return None
        return scoring, tradeoff

    # Structured conflict diagnostics whenever 0 products satisfy all constraints
    if not passed_products:
        diagnostics = []
        per_constraint_passes = eval_result["per_constraint_passes"]
        for idx, c in enumerate(constraints):
            unlocks = 0
            for prod_idx in range(len(products)):
                if all(
                    per_constraint_passes[other_idx][prod_idx]
                    for other_idx in range(len(constraints))
                    if other_idx != idx
                ):
                    unlocks += 1
            diagnostics.append({
                "question_id": c["question_id"],
                "constraint": c["label"],
                "relax_hint": c["relax_hint"],
                "unlocks_count": unlocks,
            })

        near_matches = sorted(
            (item for item in eval_result["near_matches"]
             if not is_external_product(item["product"]) or score_for_recommendation(item["product"]) is not None),
            key=lambda item: (
                item["gap_count"],
                abs(
                    (item["price_info"].get("effective_price") or 9999999)
                    - (budget_info.get("target_price") or 0)
                ),
            ),
        )
        # Never bypass an explicit strict budget during read-only preview
        strict_enforced = bool(budget_info["budget_strict"] and not allow_budget_violation_preview)
        if strict_enforced:
            max_strict = float(budget_info["permitted_max_price"])
            preview_pool = [
                nm for nm in near_matches
                if nm["price_info"].get("has_price")
                and nm["price_info"].get("effective_price") is not None
                and float(nm["price_info"]["effective_price"]) <= max_strict
            ]
        else:
            preview_pool = near_matches

        budget_excluded_count = len(near_matches) - len(preview_pool)
        relaxed_list = (
            [
                {
                    **nm["product"],
                    "violated_constraints": nm["gaps"],
                }
                for nm in preview_pool[:3]
            ]
            if include_relaxed_alternatives
            else []
        )

        return {
            "category_id": category_id,
            "profile": profile,
            "total_catalog_count": len(products),
            "matched_count": 0,
            "recommendations": [],
            "fallback": {
                "triggered": True,
                "message": "No products satisfy all active constraints without relaxing a rule.",
                "active_constraints": [c["label"] for c in constraints],
                "diagnostics": diagnostics,
                "relaxed_alternatives": relaxed_list,
                "relaxed_constraints": [],
                "preview_only": bool(include_relaxed_alternatives),
                "strict_budget_enforced_in_preview": strict_enforced,
                "near_match_count": len(preview_pool),
                "budget_excluded_near_match_count": budget_excluded_count,
                "requires_explicit_approval": True,
            },
            "methodology": methodology,
        }

    scored_items: List[tuple[float, float, Dict[str, Any]]] = []

    for p in passed_products:
        pid = p["id"]
        price_info = price_map[pid]
        eff_price = price_info.get("effective_price")

        scored = score_for_recommendation(p)
        if scored is None:
            continue
        scoring, tradeoff = scored
        explanation = build_product_explanation(
            category_id=category_id,
            product=p,
            answers=answers,
            profile=profile,
            budget_info=budget_info,
            price_info=price_info,
            budget_tradeoff=tradeoff,
            scoring=scoring,
        )

        record = {
            **p,
            "effective_price": eff_price,
            "price_resolution": price_info,
            "budget_fit": tradeoff,
            "algorithm_version": scoring["algorithm_version"],
            "known_suitability": scoring["known_suitability"],
            "evidence_coverage": scoring["evidence_coverage"],
            "suitability_score": scoring["suitability_score"],
            "internal_rank_score": scoring["internal_rank_score"],
            "feature_contributions": scoring["feature_contributions"],
            "score_breakdown": scoring["score_breakdown"],
            "reasons": explanation["reasons"],
            "compromise_note": explanation["compromise_note"],
        }
        tie_price = -(eff_price if eff_price is not None else 1e12)
        scored_items.append((scoring["internal_rank_score"], tie_price, record))

    # Higher internal rank score wins; exact ties prefer lower effective price cleanly
    scored_items.sort(key=lambda item: (item[0], item[1], item[2]["id"]), reverse=True)
    safe_limit = max(1, min(20, int(limit)))
    top_items: List[Dict[str, Any]] = []
    for idx, (_, _, rec) in enumerate(scored_items[:safe_limit], start=1):
        rec["rank"] = idx
        top_items.append(rec)

    return {
        "category_id": category_id,
        "profile": profile,
        "total_catalog_count": len(products),
        "matched_count": len(scored_items),
        "recommendations": top_items,
        "fallback": {"triggered": False} if top_items else {
            "triggered": True,
            "reason": "insufficient_evidence",
            "message": "There is not enough verified product evidence to recommend a reliable match.",
            "active_constraints": [],
            "diagnostics": [],
            "relaxed_alternatives": [],
            "relaxed_constraints": [],
            "preview_only": False,
            "strict_budget_enforced_in_preview": bool(budget_info["budget_strict"] and not allow_budget_violation_preview),
            "near_match_count": 0,
            "budget_excluded_near_match_count": 0,
            "requires_explicit_approval": False,
        },
        "methodology": methodology,
    }


def _classify_indicative_budget(
    product: Dict[str, Any],
    price_info: Dict[str, Any],
    budget_info: Dict[str, Any],
) -> Dict[str, Any]:
    """Separate confirmed live budget eligibility from unverified MRP/offer price compatibility."""
    has_limit = bool(budget_info.get("has_budget_limit"))
    target = budget_info.get("target_price")
    permitted_max = budget_info.get("permitted_max_price")
    strict = bool(budget_info.get("budget_strict"))

    ref = product.get("price_reference") or {}
    raw_amount = ref.get("amount_inr")
    if raw_amount is None:
        raw_amount = product.get("price_inr") if product.get("price_inr") is not None else product.get("price")
    if raw_amount is None and price_info.get("has_price"):
        raw_amount = price_info.get("effective_price")
    ref_type = (
        price_info.get("reference_price_type")
        or product.get("reference_price_type")
        or ref.get("type")
        or product.get("price_type")
        or ("missing" if raw_amount is None else "unverified")
    )
    observed_at = product.get("price_observation_date") or ref.get("observed_at") or price_info.get("last_verified")

    if bool(price_info.get("is_verified_offer")) and price_info.get("effective_price") is not None:
        eff = float(price_info["effective_price"])
        if not has_limit:
            status = "confirmed_offer_no_limit"
            indicative_ok = True
            confirmed_ok = True
        elif eff <= float(target if strict else permitted_max):
            status = "confirmed_budget_match"
            indicative_ok = True
            confirmed_ok = True
        else:
            status = "above_confirmed_budget"
            indicative_ok = False
            confirmed_ok = False
        return {
            "status": status,
            "confirmed_budget_eligible": confirmed_ok,
            "indicative_price_compatible": indicative_ok,
            "recorded_price_inr": eff,
            "price_type": "verified_offer",
            "observed_at": observed_at,
            "note": "Verified offer pricing.",
        }

    if raw_amount is None:
        return {
            "status": "unknown_budget" if has_limit else "missing_price_no_limit",
            "confirmed_budget_eligible": False,
            "indicative_price_compatible": None if has_limit else True,
            "recorded_price_inr": None,
            "price_type": "missing",
            "observed_at": None,
            "note": "No verified price or reference price recorded.",
        }

    amt = float(raw_amount)
    is_mrp = ref_type in ("official_mrp", "mrp")
    conditionality = product.get("price_conditionality")
    if not is_mrp and conditionality not in (None, "unconditional"):
        return {
            "status": "conditional_offer",
            "confirmed_budget_eligible": False,
            "indicative_price_compatible": None,
            "recorded_price_inr": amt,
            "price_type": ref_type,
            "observed_at": observed_at,
            "note": "Recorded conditional offer. Eligibility and current availability are unverified.",
        }
    kind_label = "manufacturer MRP (not a confirmed retail selling price)" if is_mrp else "observed offer (unverified)"
    if not has_limit:
        return {
            "status": "mrp_recorded_no_limit" if is_mrp else "observed_offer_no_limit",
            "confirmed_budget_eligible": False,
            "indicative_price_compatible": True,
            "recorded_price_inr": amt,
            "price_type": ref_type,
            "observed_at": observed_at,
            "note": f"Recorded {kind_label}; no budget filter selected.",
        }

    cap = float(target if strict else permitted_max)
    if amt <= float(target):
        status = "indicative_mrp_within_budget" if is_mrp else "indicative_offer_within_budget"
        indicative_ok = True
    elif amt <= cap:
        status = "indicative_mrp_within_tolerance" if is_mrp else "indicative_offer_within_tolerance"
        indicative_ok = True
    else:
        status = "above_indicative_budget"
        indicative_ok = False

    return {
        "status": status,
        "confirmed_budget_eligible": False,
        "indicative_price_compatible": indicative_ok,
        "recorded_price_inr": amt,
        "price_type": ref_type,
        "observed_at": observed_at,
        "note": (
            f"Indicative check against ₹{int(round(amt)):,} {kind_label}; "
            "not a confirmed live budget match."
        ),
    }


def _product_label(product: Dict[str, Any]) -> str:
    return str(product.get("name") or product.get("full_name") or product.get("model") or product.get("id") or "")


def _quarantine_reasons(product: Dict[str, Any]) -> List[str]:
    q = product.get("quarantine")
    if isinstance(q, dict) and q.get("reasons"):
        return list(q["reasons"])
    if isinstance(q, list) and q:
        return [str(x) for x in q]
    if product.get("quarantined") or product.get("ingestion_status") == "quarantined":
        return ["quarantined_external_record"]
    return []


def recommend_diagnostic_products(
    category_id: str,
    answers: Dict[str, Any],
    mandatory_flags: Optional[Dict[str, bool]] = None,
    limit: int = 8,
    *,
    as_of_date: Optional[Any] = None,
    repositories: Optional[RepositoryContainer] = None,
) -> Dict[str, Any]:
    """
    Local-only private recommendation diagnostics for external memory-preview catalogues.

    Never activates external products, never bypasses production publication gates on
    `recommend_products`, and keeps spec suitability distinct from price/budget evidence.
    """
    if category_id not in CATEGORIES:
        raise ValueError(f"Unknown category: {category_id}")

    repos = resolve_repositories(repositories)
    meta = repos.products.get_metadata() or {}
    if getattr(repos.products, "session_manager", None) is not None:
        raise PermissionError("Private recommendation diagnostics cannot run against a database backend.")
    if not meta.get("preview_mode") or meta.get("data_origin") != "external":
        raise PermissionError("Private recommendation diagnostics require an opted-in external memory preview repository.")

    flags = dict(mandatory_flags or {})
    if "budget" not in flags:
        flags["budget"] = False
    if category_id == "microphones" and "connection" not in flags:
        flags["connection"] = True
    # The existing laptop questionnaire describes gaming as modern titles and 3D.
    # An explicit light or moderate graphics answer keeps casual play eligible.
    if category_id == "laptops" and (
        answers.get("graphics") == "heavy"
        or (answers.get("usage") == "gaming" and answers.get("graphics") not in {"light", "moderate"})
    ):
        flags["dedicated_gpu"] = True

    profile = build_tech_profile(category_id, answers, flags)
    budget_info = resolve_budget_target(category_id, answers, flags)
    products = repos.products.list_by_category(category_id)

    base_weights = compute_dynamic_weights(category_id, answers, objective=False)
    obj_weights = compute_dynamic_weights(category_id, answers, objective=True)
    preferred_brands = set(profile.get("preferred_brands") or [])

    offer_entries = repos.offers.get_offers_by_product_ids([p["id"] for p in products])
    radar_disclosure = repos.offers.get_disclosure()
    price_map = {
        p["id"]: resolve_effective_price(
            p,
            as_of_date=as_of_date,
            radar_entry=offer_entries.get(p["id"]),
            radar_disclosure=radar_disclosure,
        )
        for p in products
    }

    quarantined_excluded: List[Dict[str, Any]] = []
    active_pool: List[Dict[str, Any]] = []
    for p in products:
        q_reasons = _quarantine_reasons(p)
        if q_reasons or p.get("ingestion_status") == "quarantined":
            quarantined_excluded.append({
                "id": p["id"],
                "name": _product_label(p),
                "reasons": q_reasons or ["quarantined_record"],
            })
        else:
            active_pool.append(p)

    all_constraints = extract_constraints(category_id, answers, flags, budget_info)
    spec_constraints = [c for c in all_constraints if c.get("question_id") != "budget"]
    spec_eval = evaluate_constraints(active_pool, price_map, spec_constraints)
    confirmed_prices = {
        pid: info if info.get("is_verified_offer") else {}
        for pid, info in price_map.items()
    }
    full_eval = evaluate_constraints(active_pool, confirmed_prices, all_constraints)

    spec_failed_excluded = [
        {"id": nm["product"]["id"], "name": _product_label(nm["product"]), "reasons": nm["gaps"]}
        for nm in spec_eval["near_matches"]
    ]

    production_eligible_count = sum(
        1
        for p in products
        if not (is_external_product(p) and (p.get("spec_verification") != "verified" or (p.get("publication") or {}).get("eligible") is False))
    )

    spec_eligible_records: List[tuple[float, float, float, Dict[str, Any]]] = []
    partial_evidence_records: List[tuple[float, float, float, Dict[str, Any]]] = []
    insufficient_evidence_excluded: List[Dict[str, Any]] = []
    above_indicative_budget_ids: List[str] = []
    unknown_budget_spec_matches: List[Dict[str, Any]] = []
    indicative_compatible_count = 0
    confirmed_budget_eligible_count = 0

    for p in spec_eval["passed_products"]:
        pid = p["id"]
        price_info = price_map[pid]
        diag_budget = _classify_indicative_budget(p, price_info, budget_info)
        if diag_budget["confirmed_budget_eligible"]:
            confirmed_budget_eligible_count += 1
        if diag_budget["indicative_price_compatible"] is True and budget_info["has_budget_limit"]:
            indicative_compatible_count += 1
        elif diag_budget["indicative_price_compatible"] is False:
            above_indicative_budget_ids.append(pid)

        baseline_scoring = score_candidate(
            product=p,
            category_id=category_id,
            answers=answers,
            weights=base_weights,
            preferred_brands=preferred_brands,
            budget_tradeoff={},
            config=DEFAULT_SCORING_CONFIG,
            objective=False,
        )
        obj_scoring = score_candidate(
            product=p,
            category_id=category_id,
            answers=answers,
            weights=obj_weights,
            preferred_brands=preferred_brands,
            budget_tradeoff={},
            config=DEFAULT_SCORING_CONFIG,
            objective=True,
        )
        spec_eligible = bool(obj_scoring["evidence_coverage_unrounded"] >= MIN_EXTERNAL_EVIDENCE_COVERAGE)
        explanation = build_product_explanation(
            category_id=category_id,
            product=p,
            answers=answers,
            profile=profile,
            budget_info=budget_info,
            price_info=price_info,
            budget_tradeoff={},
            scoring=obj_scoring,
        )

        record = {
            **p,
            "is_diagnostic_preview": True,
            "is_verified_recommendation": False,
            "diagnostic_notice": (
                "Private local research preview only — unverified provisional record; "
                "do not present as a confirmed purchase recommendation."
            ),
            "spec_suitability_eligible": spec_eligible,
            "baseline_evidence_coverage": baseline_scoring["evidence_coverage"],
            "evidence_coverage": obj_scoring["evidence_coverage"],
            "known_suitability": obj_scoring["known_suitability"],
            "suitability_score": obj_scoring["suitability_score"],
            "internal_rank_score": obj_scoring["internal_rank_score"],
            "feature_contributions": obj_scoring["feature_contributions"],
            "missing_weighted_features": obj_scoring["missing_features"],
            "unsupported_weighted_features": obj_scoring["unsupported_features"],
            "indicative_budget": diag_budget,
            "price_resolution": price_info,
            "reasons": explanation["reasons"],
            "compromise_note": explanation["compromise_note"],
        }

        if diag_budget["status"] == "unknown_budget" and spec_eligible:
            unknown_budget_spec_matches.append({"id": pid, "name": _product_label(p), "suitability_score": obj_scoring["suitability_score"]})

        # Sort compatible/unknown-limit before over-indicative-budget when budget limit exists
        budget_tier = 1.0 if (not budget_info["has_budget_limit"] or diag_budget["indicative_price_compatible"] is True) else (0.5 if diag_budget["indicative_price_compatible"] is None else 0.0)
        sort_key = (budget_tier, obj_scoring["internal_rank_score"], obj_scoring["known_suitability"], record)

        if spec_eligible:
            spec_eligible_records.append(sort_key)
        else:
            partial_evidence_records.append(sort_key)
            insufficient_evidence_excluded.append({
                "id": pid,
                "name": _product_label(p),
                "evidence_coverage": obj_scoring["evidence_coverage"],
                "missing_weighted_features": obj_scoring["missing_features"],
                "reasons": [f"weighted_evidence_coverage ({obj_scoring['evidence_coverage']:.3f}) < {MIN_EXTERNAL_EVIDENCE_COVERAGE}"],
            })

    spec_eligible_records.sort(key=lambda item: (item[0], item[1], item[2], item[3]["id"]), reverse=True)
    partial_evidence_records.sort(key=lambda item: (item[0], item[1], item[2], item[3]["id"]), reverse=True)

    safe_limit = max(1, min(20, int(limit)))
    top_diag: List[Dict[str, Any]] = []
    for idx, (_, _, _, rec) in enumerate(spec_eligible_records[:safe_limit], start=1):
        rec["rank"] = idx
        top_diag.append(rec)

    top_partial: List[Dict[str, Any]] = []
    for idx, (_, _, _, rec) in enumerate(partial_evidence_records[:safe_limit], start=1):
        rec["diagnostic_partial_rank"] = idx
        top_partial.append(rec)

    all_obj_cov = [item[3]["evidence_coverage"] for item in (spec_eligible_records + partial_evidence_records)]
    all_base_cov = [item[3]["baseline_evidence_coverage"] for item in (spec_eligible_records + partial_evidence_records)]

    return {
        "category_id": category_id,
        "diagnostic_mode": True,
        "private_preview_only": True,
        "is_verified_recommendation": False,
        "diagnostic_banner": (
            "Private local diagnostic preview: provisional research records are not verified "
            "or publicly approved for production recommendation."
        ),
        "profile": profile,
        "summary": {
            "total_candidates": len(products),
            "non_quarantined_candidates": len(active_pool),
            "quarantined_excluded_count": len(quarantined_excluded),
            "spec_constraint_pass_count": len(spec_eval["passed_products"]),
            "hard_constraint_pass_count": len(full_eval["passed_products"]),
            "weighted_coverage_before_range": (round(min(all_base_cov), 4), round(max(all_base_cov), 4)) if all_base_cov else (0.0, 0.0),
            "weighted_coverage_after_range": (round(min(all_obj_cov), 4), round(max(all_obj_cov), 4)) if all_obj_cov else (0.0, 0.0),
            "spec_suitability_eligible_count": len(spec_eligible_records),
            "indicative_price_compatible_count": indicative_compatible_count,
            "indicative_spec_match_count": sum(
                item[3]["indicative_budget"]["indicative_price_compatible"] is True
                for item in spec_eligible_records
            ) if budget_info["has_budget_limit"] else 0,
            "confirmed_budget_eligible_count": confirmed_budget_eligible_count,
            "unknown_budget_spec_match_count": len(unknown_budget_spec_matches),
            "production_eligible_count": production_eligible_count,
        },
        "diagnostic_recommendations": top_diag,
        "partial_evidence_candidates": top_partial,
        "unknown_budget_spec_matches": unknown_budget_spec_matches,
        "excluded_candidates": {
            "quarantined": quarantined_excluded,
            "failed_spec_constraints": spec_failed_excluded,
            "insufficient_evidence": insufficient_evidence_excluded,
            "above_indicative_budget_ids": above_indicative_budget_ids,
        },
        "methodology": {
            "algorithm_version": OBJECTIVE_ALGORITHM_VERSION,
            "is_trained_ml": False,
            "min_evidence_coverage_threshold": MIN_EXTERNAL_EVIDENCE_COVERAGE,
            "active_objective_weights": {k: round(v, 3) for k, v in obj_weights.items()},
        },
    }
