"""
Adaptive Budget Tolerance & Effective Price Resolution Policy (Step 2C).

Design principles:
- Treat user budgets as flexible targets by default unless `budget_strict=True`
  (explicit zero-tolerance ceiling toggle).
- Use continuous piecewise-linear interpolation across low-budget anchors
  (Rs. 400 -> +100, Rs. 500 -> +100, Rs. 750 -> +175, Rs. 1,000 -> +250,
  Rs. 1,500 -> +175, Rs. 2,000 -> +100, and ~5% above Rs. 2,000) so the total
  permitted purchase price (budget + tolerance) is always monotonically
  non-decreasing across all budgets without sacrificing strict-mode zero tolerance.
- Resolve verified, non-stale, available exact-variant Price Radar offers when
  present; reject expired/stale verified offers as current guaranteed pricing
  while preserving timestamps, provenance, and honest demo disclosures.
- Never synthesize `0` for unknown or missing prices, and never reward higher
  price alone without real suitability gain.
"""

from dataclasses import dataclass
from datetime import date, datetime, timezone
import math
from typing import Any, Dict, List, Optional, Tuple, Union

from backend.categories.registry import CATEGORIES
from backend.engine.price_radar import get_price_radar_for_product
from backend.repositories import OfferRepository, RepositoryContainer
from backend.utils import format_inr

_UNSET = object()

NO_BUDGET_LIMIT = 9999999

LOW_BUDGET_TOLERANCE_ANCHORS: Tuple[Tuple[float, float], ...] = (
    (0.0, 0.0),
    (400.0, 100.0),
    (500.0, 100.0),
    (750.0, 175.0),
    (1000.0, 250.0),
    (1500.0, 175.0),
    (2000.0, 100.0),
)


@dataclass(frozen=True)
class BudgetPolicyConfig:
    """Configurable parameters for adaptive budget tolerance, staleness, and penalties."""

    version: str = "step2c_budget_policy_v2"
    proportional_rate: float = 0.05
    proportional_anchor_inr: float = 2000.0
    max_verified_offer_age_days: int = 7
    stretch_penalty_max_pts: float = 8.0
    value_headroom_max_pts: float = 0.6
    priority_value_max_pts: float = 2.0


DEFAULT_BUDGET_POLICY = BudgetPolicyConfig()


def _interpolate_low_budget_tolerance(budget_val: float) -> float:
    anchors = LOW_BUDGET_TOLERANCE_ANCHORS
    if budget_val <= anchors[0][0]:
        return anchors[0][1]
    for idx in range(len(anchors) - 1):
        b0, t0 = anchors[idx]
        b1, t1 = anchors[idx + 1]
        if b0 <= budget_val <= b1:
            if b1 == b0:
                return t1
            frac = (budget_val - b0) / (b1 - b0)
            return t0 + frac * (t1 - t0)
    return anchors[-1][1]


def compute_budget_tolerance(
    target_budget: Optional[float],
    category_id: Optional[str] = None,
    strict: bool = False,
    config: BudgetPolicyConfig = DEFAULT_BUDGET_POLICY,
) -> int:
    """
    Return smooth adaptive budget tolerance in INR with guaranteed monotonic total
    permitted price (`target + tolerance`).

    Anchor points:
    - Rs. 400 -> +Rs. 100 (Rs. 500 permitted)
    - Rs. 500 -> +Rs. 100 (Rs. 600 permitted)
    - Rs. 750 -> +Rs. 175 (Rs. 925 permitted)
    - Rs. 1,000 -> +Rs. 250 (Rs. 1,250 permitted)
    - Rs. 1,500 -> +Rs. 175 (Rs. 1,675 permitted)
    - Rs. 2,000 -> +Rs. 100 (Rs. 2,100 permitted)
    - Above Rs. 2,000 -> proportional 5% (Rs. 10,000 -> +Rs. 500, Rs. 30,000 -> +Rs. 1,500, Rs. 70,000 -> +Rs. 3,500)
    """
    _ = category_id
    if strict or target_budget is None:
        return 0
    try:
        budget_val = float(target_budget)
    except (TypeError, ValueError):
        return 0
    if math.isnan(budget_val) or math.isinf(budget_val) or budget_val <= 0 or budget_val >= NO_BUDGET_LIMIT:
        return 0

    if budget_val < config.proportional_anchor_inr:
        return int(round(_interpolate_low_budget_tolerance(budget_val)))

    return int(round(budget_val * config.proportional_rate))


def _find_budget_option(category_id: str, budget_answer: Any) -> Optional[Dict[str, Any]]:
    cat = CATEGORIES.get(category_id)
    if not cat:
        return None
    for q in cat.get("questionnaire", []):
        if q.get("id") == "budget":
            for opt in q.get("options", []):
                if opt.get("id") == budget_answer:
                    return opt
    return None


def _parse_numeric_budget(raw: Any) -> Optional[float]:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if (not math.isnan(val) and not math.isinf(val) and val > 0) else None
    if isinstance(raw, str):
        cleaned = raw.strip().replace(",", "").replace("₹", "")
        if cleaned.isdigit():
            val = float(cleaned)
            return val if val > 0 else None
    return None


def _parse_iso_date(raw: Any) -> Optional[date]:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            return None


def resolve_budget_target(
    category_id: str,
    answers: Optional[Dict[str, Any]] = None,
    mandatory_flags: Optional[Dict[str, bool]] = None,
    config: BudgetPolicyConfig = DEFAULT_BUDGET_POLICY,
) -> Dict[str, Any]:
    """
    Resolve target spend, strictness mode, adaptive tolerance, and permitted max price.
    """
    ans = answers or {}
    flags = mandatory_flags or {}
    strict_requested = bool(flags.get("budget", False))

    target_price: Optional[float] = None
    budget_label = "Flexible"

    explicit_numeric = _parse_numeric_budget(ans.get("budget_target"))
    if explicit_numeric is not None:
        target_price = explicit_numeric
        budget_label = f"Target {format_inr(int(round(target_price)))}"
    else:
        raw_budget = ans.get("budget")
        opt = _find_budget_option(category_id, raw_budget)
        if opt is not None:
            mp = float(opt.get("max_price", NO_BUDGET_LIMIT))
            target_price = mp if mp < NO_BUDGET_LIMIT else None
            budget_label = opt.get("label", budget_label)
        else:
            parsed = _parse_numeric_budget(raw_budget)
            if parsed is not None and parsed < NO_BUDGET_LIMIT:
                target_price = parsed
                budget_label = f"Target {format_inr(int(round(target_price)))}"

    has_budget_limit = target_price is not None and target_price > 0 and target_price < NO_BUDGET_LIMIT
    budget_strict = bool(strict_requested and has_budget_limit)
    tolerance_inr = (
        compute_budget_tolerance(target_price, category_id=category_id, strict=budget_strict, config=config)
        if has_budget_limit
        else 0
    )
    permitted_max_price = (
        float(target_price + tolerance_inr) if has_budget_limit else float(NO_BUDGET_LIMIT)
    )

    return {
        "has_budget_limit": has_budget_limit,
        "max_price": int(round(target_price)) if has_budget_limit else NO_BUDGET_LIMIT,
        "target_price": float(target_price) if has_budget_limit else None,
        "budget_label": budget_label,
        "budget_strict": budget_strict,
        "tolerance_inr": int(tolerance_inr),
        "permitted_max_price": int(round(permitted_max_price)) if has_budget_limit else NO_BUDGET_LIMIT,
        "policy_version": config.version,
    }


def resolve_effective_price(
    product: Dict[str, Any],
    *,
    as_of_date: Optional[Union[date, datetime, str]] = None,
    config: BudgetPolicyConfig = DEFAULT_BUDGET_POLICY,
    radar_entry: Any = _UNSET,
    offer_repo: Optional[OfferRepository] = None,
    repositories: Optional[RepositoryContainer] = None,
    radar_disclosure: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Resolve candidate pricing cleanly while honoring verification & staleness gates:
    - Live current pricing is accepted ONLY from non-demo, non-quarantined,
      exact-variant, available offers whose `offer_verification == 'verified'`,
      not marked stale, and carrying a fresh `last_verified` timestamp within
      `max_verified_offer_age_days`.
    - Stale or expired previously verified offers are NEVER treated as guaranteed
      current pricing; their timestamps & provenance are preserved in `stale_offer_summary`.
    - Falls back honestly to reference pricing (preserving origin, verification,
      reference_price_type, and demo disclosures), keeping unknown prices missing (`None`).
    """
    ref_today = _parse_iso_date(as_of_date) or datetime.now(timezone.utc).date()

    embedded_radar = product.get("price_radar")
    if isinstance(embedded_radar, dict) and "offers" in embedded_radar:
        radar = embedded_radar
    elif radar_entry is not _UNSET:
        radar = get_price_radar_for_product(
            product,
            preloaded_entry=radar_entry,
            preloaded_quarantined=None,
            disclosure=radar_disclosure or "",
        )
    else:
        radar = get_price_radar_for_product(
            product,
            offer_repo=offer_repo,
            repositories=repositories,
        )

    stale_offers: List[Dict[str, Any]] = []
    verified_live_offers: List[Tuple[float, Dict[str, Any]]] = []

    if (
        isinstance(radar, dict)
        and radar.get("exact_variant_matched")
        and not radar.get("is_quarantined", False)
        and isinstance(radar.get("offers"), list)
    ):
        for offer in radar["offers"]:
            is_demo = bool(offer.get("is_demo", True))
            verification = str(offer.get("offer_verification", "unverified")).lower()
            avail_text = str(offer.get("availability", "")).lower()
            is_avail = offer.get("is_available")
            if is_avail is None:
                is_avail = "out of stock" not in avail_text and "unavailable" not in avail_text

            raw_price = offer.get("price")
            valid_price = (
                isinstance(raw_price, (int, float))
                and not isinstance(raw_price, bool)
                and not math.isnan(float(raw_price))
                and not math.isinf(float(raw_price))
                and float(raw_price) > 0
            )
            if not valid_price or not bool(is_avail) or is_demo:
                continue

            raw_ts = offer.get("last_verified")
            verified_date = _parse_iso_date(raw_ts)
            explicitly_stale = (
                verification == "stale"
                or bool(offer.get("is_stale"))
                or str(offer.get("price_status", "")).lower() == "stale"
            )
            timestamp_expired = (
                verified_date is None
                or (ref_today - verified_date).days > config.max_verified_offer_age_days
            )

            if explicitly_stale or (verification == "verified" and timestamp_expired):
                stale_offers.append({
                    "retailer": offer.get("retailer"),
                    "price": float(raw_price),
                    "offer_verification": "stale" if explicitly_stale else "stale_expired",
                    "data_origin": offer.get("data_origin", "external"),
                    "last_verified": str(raw_ts) if raw_ts is not None else None,
                    "age_days": (ref_today - verified_date).days if verified_date else None,
                })
                continue

            if verification == "verified":
                verified_live_offers.append((float(raw_price), offer))

    if verified_live_offers:
        verified_live_offers.sort(key=lambda item: item[0])
        best_price, best_offer = verified_live_offers[0]
        return {
            "has_price": True,
            "effective_price": best_price,
            "price_source": "verified_retailer_offer",
            "price_origin": best_offer.get("data_origin", "external"),
            "price_verification": "verified",
            "is_verified_offer": True,
            "is_stale_fallback": False,
            "retailer": best_offer.get("retailer"),
            "last_verified": best_offer.get("last_verified"),
            "stale_offers_count": len(stale_offers),
            "stale_offer_summary": stale_offers[0] if stale_offers else None,
            "reference_price": product.get("price"),
            "reference_price_type": product.get("reference_price_type", "demo_reference"),
            "disclosure": (
                f"Current verified listing from {best_offer.get('retailer', 'retailer')} "
                f"(verified {best_offer.get('last_verified')})."
            ),
        }

    # Fall back cleanly to product reference pricing (preserving stale/demo metadata honestly)
    latest_stale = stale_offers[0] if stale_offers else None
    ref_price = product.get("price")
    is_demo = bool(product.get("is_demo", True))
    ref_type = product.get("reference_price_type", "demo_reference")
    origin = product.get("reference_price_origin", "demo" if is_demo else "external")
    verification = product.get("reference_price_verification", "unverified")
    ref_ts = product.get("last_verified")

    if (
        ref_price is None
        or isinstance(ref_price, bool)
        or not isinstance(ref_price, (int, float))
        or math.isnan(float(ref_price))
        or math.isinf(float(ref_price))
        or float(ref_price) <= 0
    ):
        return {
            "has_price": False,
            "effective_price": None,
            "price_source": "missing",
            "price_origin": origin if stale_offers == [] else latest_stale.get("data_origin", origin),
            "price_verification": "stale" if latest_stale else "unverified",
            "is_verified_offer": False,
            "is_stale_fallback": bool(latest_stale),
            "retailer": latest_stale.get("retailer") if latest_stale else None,
            "last_verified": latest_stale.get("last_verified") if latest_stale else ref_ts,
            "stale_offers_count": len(stale_offers),
            "stale_offer_summary": latest_stale,
            "reference_price": None,
            "reference_price_type": ref_type,
            "disclosure": (
                "Previously verified listing is stale and no current reference price is available."
                if latest_stale
                else "Reference price is missing or unavailable."
            ),
        }

    if latest_stale:
        disclosure = (
            f"Using unverified {'demo ' if is_demo else ''}reference price because prior verified offer "
            f"from {latest_stale.get('retailer') or 'retailer'} "
            f"(dated {latest_stale.get('last_verified') or 'unknown'}) is stale."
        )
    elif ref_type == "importer_estimate":
        disclosure = "Illustrative demo importer price estimate — unverified."
    elif ref_type == "official_mrp" and not is_demo:
        disclosure = "Manufacturer MRP — not a verified current selling price or live stock."
    elif ref_type == "observed_offer" and not is_demo:
        publisher = product.get("price_source_publisher") or "retailer"
        disclosure = (
            f"Observed retailer offer from {publisher} "
            f"(dated {ref_ts or 'unknown'}) — unverified live availability."
        )
    elif is_demo:
        disclosure = "Illustrative demo reference price — unverified."
    else:
        disclosure = "Reference price — unverified live availability."

    return {
        "has_price": True,
        "effective_price": float(ref_price),
        "price_source": "reference_price",
        "price_origin": origin,
        "price_verification": verification,
        "reference_price_type": ref_type,
        "is_verified_offer": False,
        "is_stale_fallback": bool(latest_stale),
        "retailer": latest_stale.get("retailer") if latest_stale else None,
        "last_verified": latest_stale.get("last_verified") if latest_stale else ref_ts,
        "stale_offers_count": len(stale_offers),
        "stale_offer_summary": latest_stale,
        "reference_price": float(ref_price),
        "disclosure": disclosure,
    }


def compute_budget_tradeoff_adjustment(
    effective_price: Optional[float],
    target_price: Optional[float],
    permitted_max_price: Optional[float],
    budget_strict: bool,
    prioritize_value: bool = False,
    config: BudgetPolicyConfig = DEFAULT_BUDGET_POLICY,
) -> Dict[str, Any]:
    """
    Evaluate within-target value headroom vs adaptive stretch penalty.

    Guarantees:
    - Products inside [0, target_price] incur zero stretch penalty and receive a
      small value efficiency nudge when cheaper (never rewarding higher price).
    - Products in (target_price, permitted_max_price] incur an explicit proportional
      stretch penalty so they only overtake within-budget items when their weighted
      suitability benefit justifies the additional spend.
    """
    if effective_price is None or target_price is None or target_price <= 0:
        return {
            "within_target": True if effective_price is not None else None,
            "within_permitted": True if effective_price is not None else None,
            "in_flexible_band": False,
            "stretch_penalty_pts": 0.0,
            "value_bonus_pts": 0.0,
            "price_delta": 0.0 if effective_price is not None else None,
        }

    delta = float(effective_price - target_price)
    if effective_price <= target_price:
        headroom_ratio = max(0.0, min(1.0, (target_price - effective_price) / target_price))
        cap = config.priority_value_max_pts if prioritize_value else config.value_headroom_max_pts
        return {
            "within_target": True,
            "within_permitted": True,
            "in_flexible_band": False,
            "stretch_penalty_pts": 0.0,
            "value_bonus_pts": round(headroom_ratio * cap, 3),
            "price_delta": delta,
        }

    max_allowed = float(permitted_max_price) if permitted_max_price else float(target_price)
    tolerance = max(1.0, max_allowed - float(target_price))
    within_permitted = (not budget_strict) and (effective_price <= max_allowed)
    overshoot_ratio = max(0.0, min(1.5, delta / tolerance))
    penalty = config.stretch_penalty_max_pts * overshoot_ratio

    return {
        "within_target": False,
        "within_permitted": within_permitted,
        "in_flexible_band": within_permitted,
        "stretch_penalty_pts": round(penalty, 3),
        "value_bonus_pts": 0.0,
        "price_delta": delta,
    }
