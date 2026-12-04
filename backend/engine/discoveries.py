"""
TechWisee Today's Tech Discoveries Engine.

Deterministically curates a balanced discovery showcase from the existing catalog
across four editorial lenses:
- Popular picks (high ratings and review depth across categories)
- Good-value picks (strong capability relative to INR reference price)
- Interesting discoveries (modular, specialized, or standout engineering hardware)
- Worth exploring (notable options with Price Radar / Best Time to Buy insights)
"""

import math
from statistics import median
from typing import Any, Dict, List, Set

from backend.data.catalog import PRODUCTS, get_product_by_id
from backend.data.price_history import get_price_history
from backend.engine.price_radar import get_price_radar_for_product


INTERESTING_DISCOVERY_IDS = [
    ("lap-framework-13", "Modular DIY repairability with swappable expansion ports"),
    ("mon-dell-aw3423dwf", "34-inch curved QD-OLED ultrawide balancing gaming & HDR"),
    ("gam-steamdeck-oled", "90Hz HDR OLED handheld gaming PC with dual trackpads"),
    ("mic-rode-nt1-5g", "32-bit float unclippable USB-C + XLR studio condenser"),
    ("kb-wooting-60he", "Adjustable 0.1mm Hall-effect magnetic esports actuation"),
    ("ph-nothing-2a", "Transparent industrial design & clean OS under ₹28,000"),
]


def _enrich_discovery(
    product: Dict[str, Any],
    bucket: str,
    badge: str,
    reason: str,
) -> Dict[str, Any]:
    radar = get_price_radar_for_product(product)
    has_history = len(get_price_history(product["id"])) >= 6
    return {
        "product": product,
        "bucket": bucket,
        "badge": badge,
        "reason": reason,
        "has_price_radar": radar["has_radar_data"],
        "radar_lowest_price": radar["lowest_offer"]["price"] if radar.get("lowest_offer") else None,
        "radar_savings": radar["potential_savings"],
        "has_price_history": has_history,
    }


def get_todays_discoveries() -> Dict[str, Any]:
    """Build deterministic discovery selections across editorial buckets."""
    used_ids: Set[str] = set()

    # 1. Popular picks: top score across distinct categories
    popular_ranked = sorted(
        PRODUCTS,
        key=lambda p: (-(p["rating"] * math.log1p(p["review_count"])), -p["rating"], p["price"]),
    )
    popular: List[Dict[str, Any]] = []
    popular_cats: Set[str] = set()
    for p in popular_ranked:
        if p["category"] in popular_cats:
            continue
        popular_cats.add(p["category"])
        used_ids.add(p["id"])
        popular.append(
            _enrich_discovery(
                p,
                "popular",
                "Popular Pick",
                f"Rated {p['rating']}/5 across {p['review_count']} reference reviews in {p['category']}.",
            )
        )
        if len(popular) == 4:
            break

    # 2. Good value picks: <= category median price, high rating, distinct categories
    by_cat_prices: Dict[str, List[int]] = {}
    for p in PRODUCTS:
        by_cat_prices.setdefault(p["category"], []).append(p["price"])
    cat_medians = {c: median(vals) for c, vals in by_cat_prices.items()}

    value_candidates = [
        p for p in PRODUCTS
        if p["id"] not in used_ids and p["price"] <= cat_medians[p["category"]] and p["rating"] >= 4.5
    ]
    value_candidates.sort(
        key=lambda p: (-(p["rating"] / max(p["price"] / cat_medians[p["category"]], 0.25)), p["price"])
    )
    good_value: List[Dict[str, Any]] = []
    value_cats: Set[str] = set()
    for p in value_candidates:
        if p["category"] in value_cats:
            continue
        value_cats.add(p["category"])
        used_ids.add(p["id"])
        good_value.append(
            _enrich_discovery(
                p,
                "good_value",
                "Good Value",
                p["highlights"][0] if p.get("highlights") else "Strong real-world specs below category median price.",
            )
        )
        if len(good_value) == 4:
            break

    # 3. Interesting discoveries: standout engineering or niche strengths
    discoveries: List[Dict[str, Any]] = []
    for pid, note in INTERESTING_DISCOVERY_IDS:
        p = get_product_by_id(pid)
        if not p or p["id"] in used_ids:
            continue
        used_ids.add(p["id"])
        discoveries.append(_enrich_discovery(p, "discoveries", "Interesting Find", note))
        if len(discoveries) == 4:
            break

    # 4. Worth exploring: products with Price Radar savings or price history in remaining items
    explore_candidates = [p for p in PRODUCTS if p["id"] not in used_ids and p["rating"] >= 4.6]
    worth_exploring: List[Dict[str, Any]] = []
    explore_cats: Set[str] = set()
    for p in sorted(
        explore_candidates,
        key=lambda item: (
            -(get_price_radar_for_product(item)["potential_savings"]),
            -(1 if len(get_price_history(item["id"])) >= 6 else 0),
            -item["rating"],
        ),
    ):
        if p["category"] in explore_cats:
            continue
        radar = get_price_radar_for_product(p)
        if not radar["has_radar_data"] and len(get_price_history(p["id"])) < 6:
            continue
        explore_cats.add(p["category"])
        used_ids.add(p["id"])
        reason = (
            radar["status_message"]
            if radar["has_radar_data"]
            else "Includes 12-month reference price history for Best Time to Buy."
        )
        worth_exploring.append(_enrich_discovery(p, "worth_exploring", "Worth Exploring", reason))
        if len(worth_exploring) == 4:
            break

    # Interleave 8 balanced items for default "All" view (2 from each lens)
    featured_mix: List[Dict[str, Any]] = []
    for idx in range(2):
        for group in (popular, discoveries, good_value, worth_exploring):
            if idx < len(group):
                featured_mix.append(group[idx])

    return {
        "featured_mix": featured_mix,
        "buckets": {
            "popular": popular,
            "good_value": good_value,
            "discoveries": discoveries,
            "worth_exploring": worth_exploring,
        },
        "is_demo_data": True,
        "data_origin": "demo",
    }
