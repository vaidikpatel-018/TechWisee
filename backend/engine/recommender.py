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
        if external and (product.get("spec_verification") != "verified" or publication.get("eligible") is False):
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
