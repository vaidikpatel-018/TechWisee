"""
TechWisee Best Time to Buy — Price Timing & Seasonal Advisory Engine.

Architecture note:
Intentionally decoupled from the recommendation (recommender.py) and comparison
(comparator.py) engines. Exposes a stable contract so time-series or ML
forecasting models can replace or augment `_analyze_product_history` later
without modifying UI components or API consumers.

Rules:
- Never fabricate historical prices if none exist.
- Never claim a future discount is guaranteed.
- Clearly distinguish product-specific price history analysis from general
  category seasonal patterns.
- Display "Not enough price history to predict yet." when sufficient product
  history (>= 6 records) is unavailable.
"""

from calendar import month_name
from datetime import date
from typing import Any, Dict, List, Optional
import numpy as np

from backend.repositories import (
    PriceHistoryRepository,
    RepositoryContainer,
    resolve_repositories,
)
from backend.utils import format_inr

MIN_HISTORY_POINTS = 6

# General category seasonal patterns (used distinctly from product-specific history)
CATEGORY_SEASONAL_PATTERNS: Dict[str, Dict[str, Any]] = {
    "laptops": {
        "months": [7, 8, 11, 12],
        "window_label": "July–August & November–December",
        "rationale": "Back-to-school promos and year-end festive sales have historically brought notable laptop markdowns.",
    },
    "smartphones": {
        "months": [9, 10, 11],
        "window_label": "September–November",
        "rationale": "Autumn flagship launches and festive/holiday events typically trigger older-tier and carrier promotions.",
    },
    "televisions": {
        "months": [11, 1, 2],
        "window_label": "November & January–February",
        "rationale": "Holiday sales and pre-spring model clearances have historically offered strong TV discounts.",
    },
    "monitors": {
        "months": [7, 11, 12],
        "window_label": "July & November–December",
        "rationale": "Mid-year tech sales and year-end retail events commonly feature display promotions.",
    },
    "cameras": {
        "months": [10, 11, 12],
        "window_label": "October–December",
        "rationale": "Festive and holiday manufacturer instant-rebate windows typically arrive in Q4.",
    },
    "headphones": {
        "months": [7, 10, 11],
        "window_label": "July & October–November",
        "rationale": "Mid-year audio promos and autumn festive sales have historically discounted wireless ANC models.",
    },
    "microphones": {
        "months": [10, 11, 12],
        "window_label": "October–December",
        "rationale": "Creator gear promotions tend to cluster around Q4 holiday and studio-bundle events.",
    },
    "keyboards": {
        "months": [7, 11],
        "window_label": "July & November",
        "rationale": "Peripheral brands frequently run mid-year and November seasonal markdowns.",
    },
    "mice": {
        "months": [7, 11],
        "window_label": "July & November",
        "rationale": "Mid-year and late-autumn sales historically account for the steepest peripheral discounts.",
    },
    "speakers": {
        "months": [10, 11, 12],
        "window_label": "October–December",
        "rationale": "Home audio and portable speakers commonly see Q4 festive and gifting markdowns.",
    },
    "tablets": {
        "months": [7, 8, 11],
        "window_label": "July–August & November",
        "rationale": "Student back-to-school periods and November holiday sales often include tablet price drops.",
    },
    "gaming": {
        "months": [10, 11, 12],
        "window_label": "October–December",
        "rationale": "Autumn game releases and holiday sales historically drive controller and capture-gear deals.",
    },
}


def _months_until_next_window(current_month: int, target_months: List[int]) -> int:
    if current_month in target_months:
        return 0
    distances = [((m - current_month) % 12) for m in target_months]
    return min(distances) if distances else 12


def _format_discount_months(months: List[int]) -> str:
    if not months:
        return "Seasonal retail events"
    ordered = sorted(set(months))
    if len(ordered) == 1:
        return month_name[ordered[0]]
    # Group consecutive months into clean ranges like October–November
    ranges: List[str] = []
    start = prev = ordered[0]
    for m in ordered[1:]:
        if m == prev + 1:
            prev = m
        else:
            ranges.append(month_name[start] if start == prev else f"{month_name[start]}–{month_name[prev]}")
            start = prev = m
    ranges.append(month_name[start] if start == prev else f"{month_name[start]}–{month_name[prev]}")
    return " & ".join(ranges)


def _analyze_product_history(
    product: Dict[str, Any],
    history: List[Dict[str, Any]],
    seasonal: Dict[str, Any],
    today: date,
) -> Dict[str, Any]:
    """Statistical analysis on product-specific price history (replaceable by ML later)."""
    prices = np.array([pt["price"] for pt in history], dtype=float)
    current_price = float(product["price"])
    hist_min = float(np.min(prices))
    hist_max = float(np.max(prices))
    hist_avg = float(np.mean(prices))

    # Identify historical dip months where price was noticeably below historical average
    dip_months = [pt["month"] for pt in history if pt["price"] <= hist_avg * 0.96]
    if not dip_months:
        dip_months = list(seasonal["months"])

    expected_period = _format_discount_months(dip_months)
    months_away = _months_until_next_window(today.month, dip_months)

    price_spread = max(hist_max - hist_min, 1.0)
    position_ratio = (current_price - hist_min) / price_spread  # 0.0 = at historical low, 1.0 = at high

    # Determine action honestly without promising guaranteed discounts
    if current_price <= hist_min * 1.03 or (current_price <= hist_avg * 0.97 and months_away == 0):
        action = "BUY NOW"
        explanation = (
            f"The current reference price ({format_inr(current_price)}) is near its recorded historical low "
            f"({format_inr(hist_min)}; avg {format_inr(hist_avg)}). Waiting may not yield a larger drop, though prices are never guaranteed."
        )
    elif months_away <= 1 and current_price > hist_avg * 0.98:
        action = "WAIT"
        explanation = (
            f"Historically, {expected_period} has shown lower prices (down near {format_inr(hist_min)} vs. "
            f"{format_inr(current_price)} now). Consider waiting if your purchase is not urgent, though discounts are not guaranteed."
        )
    elif current_price <= hist_avg:
        action = "BUY NOW"
        explanation = (
            f"Current reference pricing ({format_inr(current_price)}) sits at or below the recorded average "
            f"({format_inr(hist_avg)}). Further dips around {expected_period} are possible, not guaranteed."
        )
    else:
        action = "MONITOR"
        explanation = (
            f"Current price ({format_inr(current_price)}) is above the recorded average ({format_inr(hist_avg)}). "
            f"Recorded dips clustered around {expected_period}; monitor for promotional drops if you can wait."
        )

    confidence = "High" if len(history) >= 10 else "Medium"

    first_pt = history[0] if history else {}
    data_origin = str(first_pt.get("data_origin") or product.get("data_origin") or "demo")
    is_demo = bool(product.get("is_demo", data_origin == "demo"))

    return {
        "has_sufficient_history": True,
        "prediction_scope": "product_history",
        "scope_label": "Product Price History Analysis (Demo)" if is_demo else "Product Price History Analysis",
        "status_message": None,
        "expected_discount_period": expected_period,
        "suggested_action": action,
        "explanation": explanation,
        "confidence": confidence,
        "general_seasonal_period": seasonal["window_label"],
        "is_forecast_ml": False,
        "is_demo_data": is_demo,
        "data_origin": data_origin,
        "is_history_quarantined": False,
        "quarantine_reason": None,
        "history_summary": {
            "data_points": len(history),
            "recorded_low": int(round(hist_min)),
            "recorded_avg": int(round(hist_avg)),
            "recorded_high": int(round(hist_max)),
        },
    }


def predict_best_time_to_buy(
    product: Dict[str, Any],
    current_date: date | None = None,
    *,
    history_repo: Optional[PriceHistoryRepository] = None,
    repositories: Optional[RepositoryContainer] = None,
    preloaded_history: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Predict best buying window and suggested action for a product via `PriceHistoryRepository`.
    Clearly separates product-specific history from general seasonal expectations.
    """
    today = current_date or date.today()
    category_id = product.get("category", "laptops")
    seasonal = CATEGORY_SEASONAL_PATTERNS.get(
        category_id,
        {
            "months": [11, 12],
            "window_label": "November–December",
            "rationale": "Year-end seasonal events have historically brought broader electronics promotions.",
        },
    )

    repos = (
        resolve_repositories(repositories, history_repo=history_repo)
        if preloaded_history is None
        else None
    )
    pub_caps = (product.get("publication") or {}).get("capabilities") or {}
    history_blocked = (
        product.get("is_demo") is False
        and not product.get("is_preview_only")
        and isinstance(product.get("publication"), dict)
        and not pub_caps.get("historical_price_display")
    )
    history = (
        []
        if history_blocked
        else list(preloaded_history)
        if preloaded_history is not None
        else repos.price_history.get_history(product["id"])  # type: ignore[union-attr]
    )

    current_price = product.get("price")
    has_current_price = current_price is not None and current_price > 0
    if len(history) >= MIN_HISTORY_POINTS and has_current_price:
        return _analyze_product_history(product, history, seasonal, today)

    if repos is None:
        repos = resolve_repositories(repositories, history_repo=history_repo)
    quarantined = None if history_blocked else repos.price_history.get_quarantined_history(product["id"])
    quarantine_note = (
        " Existing demo price history for this model is quarantined because its exact variant configuration could not be established."
        if quarantined
        else ""
    )

    # Insufficient or quarantined product-specific history: never invent historical prices
    return {
        "has_sufficient_history": False,
        "prediction_scope": "seasonal_only",
        "scope_label": "General Category Seasonal Pattern (Not product-specific)",
        "status_message": (
            "Not enough price history to predict yet." if has_current_price
            else "A current reference price is unavailable."
        ),
        "expected_discount_period": seasonal["window_label"],
        "suggested_action": "MONITOR",
        "explanation": (
            ("Product-specific price history is unavailable." if has_current_price else
             "Product-specific timing requires a current reference price.")
            + f"{quarantine_note} In general, {seasonal['rationale']} "
            f"Monitor pricing if your purchase is not urgent; discounts are never guaranteed."
        ),
        "confidence": "Low",
        "general_seasonal_period": seasonal["window_label"],
        "is_forecast_ml": False,
        "is_demo_data": bool(product.get("is_demo", True)),
        "data_origin": product.get("data_origin", "demo"),
        "is_history_quarantined": quarantined is not None,
        "quarantine_reason": quarantined["conflict_reason"] if quarantined else None,
        "history_summary": None,
    }
