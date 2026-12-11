"""
TechWisee Today's Tech Discoveries Engine (Step 3 Repository-Backed).

Deterministically curates a balanced discovery showcase using batch repository
retrievals across products, exact-variant retailer offers, and historical price series:
- Popular picks (high ratings and review depth across categories)
- Good-value picks (strong capability relative to INR reference price)
- Interesting discoveries (modular, specialized, or standout engineering hardware)
- Worth exploring (notable options with Price Radar / Best Time to Buy insights)
"""

import math
from statistics import median
from typing import Any, Dict, List, Optional, Set

from backend.engine.price_radar import get_price_radar_for_product
from backend.repositories import (
    OfferRepository,
    PriceHistoryRepository,
    ProductRepository,
    RepositoryContainer,
    resolve_repositories,
)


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
    radar: Dict[str, Any],
    history_count: int,
) -> Dict[str, Any]:
    return {
        "product": product,
        "bucket": bucket,
        "badge": badge,
        "reason": reason,
        "has_price_radar": radar["has_radar_data"],
        "radar_lowest_price": radar["lowest_offer"]["price"] if radar.get("lowest_offer") else None,
        "radar_savings": radar["potential_savings"],
        "has_price_history": history_count >= 6,
    }


def get_todays_discoveries(
    *,
    product_repo: Optional[ProductRepository] = None,
    offer_repo: Optional[OfferRepository] = None,
    history_repo: Optional[PriceHistoryRepository] = None,
    repositories: Optional[RepositoryContainer] = None,
) -> Dict[str, Any]:
    """Build deterministic discovery selections across editorial buckets via single-batch repo queries."""
    repos = resolve_repositories(
        repositories,
        product_repo=product_repo,
        offer_repo=offer_repo,
        history_repo=history_repo,
    )
    prod_meta = repos.products.get_metadata()
    all_products = repos.products.list_all()
    if not all_products:
        return {
            "featured_mix": [],
            "buckets": {
                "popular": [],
                "good_value": [],
                "discoveries": [],
                "worth_exploring": [],
            },
            "is_demo_data": bool(prod_meta.get("is_demo_data", True)),
            "data_origin": prod_meta.get("data_origin", "demo"),
        }

    by_id = {p["id"]: p for p in all_products}

    used_ids: Set[str] = set()

    # 1. Popular picks: top score across distinct categories
    popular_ranked = sorted(
        (p for p in all_products if p.get("rating") is not None and p.get("review_count") is not None),
        key=lambda p: (
            -(p["rating"] * math.log1p(p["review_count"])), -p["rating"],
            p.get("price") is None, p.get("price"),
        ),
    )
    popular_picks = []
    popular_cats: Set[str] = set()
    for p in popular_ranked:
        if p["category"] in popular_cats:
            continue
        popular_cats.add(p["category"])
        used_ids.add(p["id"])
        popular_picks.append((p, f"Rated {p['rating']}/5 across {p['review_count']} reference reviews in {p['category']}."))
        if len(popular_picks) == 4:
            break

    # 2. Good value picks: <= category median price, high rating, distinct categories
    by_cat_prices: Dict[str, List[int]] = {}
    for p in all_products:
        price = p.get("price")
        if price is not None and price > 0:
            by_cat_prices.setdefault(p["category"], []).append(price)
    cat_medians = {c: median(vals) for c, vals in by_cat_prices.items()}

    value_candidates = [
        p for p in all_products
        if p["id"] not in used_ids
        and p.get("price") is not None and p.get("rating") is not None
        and 0 < p["price"] <= cat_medians[p["category"]] and p["rating"] >= 4.5
    ]
    value_candidates.sort(
        key=lambda p: (-(p["rating"] / max(p["price"] / cat_medians[p["category"]], 0.25)), p["price"])
    )
    value_picks = []
    value_cats: Set[str] = set()
    for p in value_candidates:
        if p["category"] in value_cats:
            continue
        value_cats.add(p["category"])
        used_ids.add(p["id"])
        reason = p["highlights"][0] if p.get("highlights") else "Strong real-world specs below category median price."
        value_picks.append((p, reason))
        if len(value_picks) == 4:
            break

    # 3. Interesting discoveries: standout engineering or niche strengths
    editorial_picks = []
    for pid, note in INTERESTING_DISCOVERY_IDS:
        p = by_id.get(pid)
        if not p or p["id"] in used_ids:
            continue
        used_ids.add(p["id"])
        editorial_picks.append((p, note))
        if len(editorial_picks) == 4:
            break

    # 4. Worth exploring: products with Price Radar savings or price history in remaining items
    explore_candidates = [
        p for p in all_products
        if p["id"] not in used_ids and p.get("rating") is not None and p["rating"] >= 4.6
    ]
    # Only these cards can appear in the response. Load their price data in batches.
    price_ids = [p["id"] for picks in (popular_picks, value_picks, editorial_picks) for p, _ in picks]
    price_ids.extend(p["id"] for p in explore_candidates)
    offer_entries = repos.offers.get_offers_by_product_ids(price_ids)
    # Injected adapters can still provide the existing history batch interface.
    count_history = getattr(repos.price_history, "count_history_points_by_product_ids", None)
    history_counts = count_history(price_ids) if callable(count_history) else {
        pid: len(points) for pid, points in repos.price_history.get_histories_by_product_ids(price_ids).items()
    }
    disclosure = repos.offers.get_disclosure()
    radar_by_pid = {
        pid: get_price_radar_for_product(
            by_id[pid], preloaded_entry=offer_entries.get(pid), preloaded_quarantined=None, disclosure=disclosure,
        )
        for pid in price_ids
    }

    def enrich(picks, bucket, badge):
        return [
            _enrich_discovery(p, bucket, badge, reason, radar_by_pid[p["id"]], history_counts.get(p["id"], 0))
            for p, reason in picks
        ]

    popular = enrich(popular_picks, "popular", "Popular Pick")
    good_value = enrich(value_picks, "good_value", "Good Value")
    discoveries = enrich(editorial_picks, "discoveries", "Interesting Find")
    worth_exploring: List[Dict[str, Any]] = []
    explore_cats: Set[str] = set()
    for p in sorted(
        explore_candidates,
        key=lambda item: (
            -(radar_by_pid[item["id"]]["potential_savings"]),
            -(1 if history_counts.get(item["id"], 0) >= 6 else 0),
            -item["rating"],
        ),
    ):
        if p["category"] in explore_cats:
            continue
        radar = radar_by_pid[p["id"]]
        history_count = history_counts.get(p["id"], 0)
        if not radar["has_radar_data"] and history_count < 6:
            continue
        explore_cats.add(p["category"])
        used_ids.add(p["id"])
        reason = (
            radar["status_message"]
            if radar["has_radar_data"]
            else "Includes 12-month reference price history for Best Time to Buy."
        )
        worth_exploring.append(
            _enrich_discovery(
                p,
                "worth_exploring",
                "Worth Exploring",
                reason,
                radar,
                history_count,
            )
        )
        if len(worth_exploring) == 4:
            break

    # Interleave 8 balanced items for default "All" view (2 from each lens)
    featured_mix: List[Dict[str, Any]] = []
    for idx in range(2):
        for group in (popular, discoveries, good_value, worth_exploring):
            if idx < len(group):
                featured_mix.append(group[idx])

    payload = {
        "featured_mix": featured_mix,
        "buckets": {
            "popular": popular,
            "good_value": good_value,
            "discoveries": discoveries,
            "worth_exploring": worth_exploring,
        },
        "is_demo_data": bool(prod_meta.get("is_demo_data", True)),
        "data_origin": prod_meta.get("data_origin", "demo"),
    }
    if prod_meta.get("preview_mode"):
        payload["preview_mode"] = True
        payload["preview_label"] = prod_meta.get("preview_label")
    return payload
