"""
TechWisee Price Radar — Cross-Retailer Comparison Engine (MVP).

Architecture notes:
- Decoupled from catalog.py and recommender.py so verified retailer feeds can
  replace the illustrative demonstration store later without changing UI contracts.
- Enforces exact product, model, and variant matching (`variant_label`).
- Never fabricates live prices, verified discounts, or active store URLs.
"""

from typing import Any, Dict, List, Optional

from backend.data.catalog import PRODUCTS, get_product_by_id
from backend.data.price_radar import DEMO_PRICE_RADAR, RADAR_DISCLOSURE, get_radar_entry
from backend.utils import format_inr


def _is_available(availability: str) -> bool:
    low = (availability or "").lower()
    return "out of stock" not in low


def _enrich_offer(raw: Dict[str, Any], lowest_price: Optional[int]) -> Dict[str, Any]:
    price = int(raw["price"])
    original_price = int(raw["original_price"]) if raw.get("original_price") else None
    discount_verified = bool(raw.get("discount_verified")) and original_price is not None and original_price > price
    discount_amount = (original_price - price) if discount_verified else None
    discount_pct = int(round((discount_amount / original_price) * 100)) if discount_verified and original_price else None
    available = _is_available(raw.get("availability", ""))

    return {
        "retailer": raw["retailer"],
        "price": price,
        "original_price": original_price,
        "discount_verified": discount_verified,
        "discount_amount": discount_amount,
        "discount_pct": discount_pct,
        "listing_url": raw["listing_url"],
        "availability": raw.get("availability", "Unknown"),
        "is_available": available,
        "last_verified": raw["last_verified"],
        "is_demo": bool(raw.get("is_demo", True)),
        "is_lowest": available and lowest_price is not None and price == lowest_price,
    }


def get_price_radar_for_product(product: Dict[str, Any]) -> Dict[str, Any]:
    """Build exact-variant cross-retailer comparison data for a catalog product."""
    entry = get_radar_entry(product["id"])
    if not entry or not entry.get("offers"):
        return {
            "product_id": product["id"],
            "has_radar_data": False,
            "is_demo_data": True,
            "exact_variant_matched": False,
            "variant_label": None,
            "retailer_count": 0,
            "lowest_offer": None,
            "highest_price": None,
            "potential_savings": 0,
            "offers": [],
            "status_message": "Cross-retailer Price Radar demo coverage is not yet configured for this model.",
            "disclosure": RADAR_DISCLOSURE,
        }

    raw_offers = list(entry["offers"])
    available_offers = [o for o in raw_offers if _is_available(o.get("availability", ""))]
    pool_for_lowest = available_offers if available_offers else raw_offers
    lowest_price = min(int(o["price"]) for o in pool_for_lowest)
    highest_price = max(int(o["price"]) for o in raw_offers)

    sorted_raw = sorted(raw_offers, key=lambda o: (0 if _is_available(o.get("availability", "")) else 1, int(o["price"])))
    enriched = [_enrich_offer(o, lowest_price if available_offers else None) for o in sorted_raw]
    if not available_offers and enriched:
        enriched[0]["is_lowest"] = True

    lowest_offer = next((o for o in enriched if o["is_lowest"]), enriched[0] if enriched else None)
    potential_savings = max(0, highest_price - int(lowest_offer["price"])) if lowest_offer else 0

    verified_mrp = max((int(o["original_price"]) for o in raw_offers if o.get("original_price")), default=None)
    savings_vs_mrp = (
        max(0, verified_mrp - int(lowest_offer["price"]))
        if lowest_offer and verified_mrp and lowest_offer.get("discount_verified")
        else None
    )

    return {
        "product_id": product["id"],
        "has_radar_data": True,
        "is_demo_data": True,
        "exact_variant_matched": True,
        "variant_label": entry["variant_label"],
        "retailer_count": len(enriched),
        "lowest_offer": lowest_offer,
        "highest_price": highest_price,
        "potential_savings": potential_savings,
        "savings_vs_mrp": savings_vs_mrp,
        "offers": enriched,
        "status_message": (
            f"Lowest demo listing: {format_inr(lowest_offer['price'])} at {lowest_offer['retailer']}"
            + (f" (save {format_inr(potential_savings)} across retailers)" if potential_savings > 0 else "")
            if lowest_offer
            else "No retailer offers available."
        ),
        "disclosure": RADAR_DISCLOSURE,
    }


def list_price_radar_highlights(
    category_id: Optional[str] = None,
    query: Optional[str] = None,
) -> Dict[str, Any]:
    """Return all products with Price Radar data, sorted by potential retailer savings."""
    q = (query or "").strip().lower()
    items: List[Dict[str, Any]] = []

    for pid in DEMO_PRICE_RADAR:
        prod = get_product_by_id(pid)
        if not prod:
            continue
        if category_id and prod["category"] != category_id:
            continue
        radar = get_price_radar_for_product(prod)
        if not radar["has_radar_data"]:
            continue
        if q:
            haystack = " ".join([
                prod["full_name"],
                prod["brand"],
                prod["category"],
                radar["variant_label"] or "",
                " ".join(o["retailer"] for o in radar["offers"]),
            ]).lower()
            if q not in haystack:
                continue
        items.append({
            "product": prod,
            "radar": radar,
        })

    items.sort(key=lambda x: (-x["radar"]["potential_savings"], -x["product"]["rating"]))
    return {
        "items": items,
        "total": len(items),
        "total_catalog_covered": len(DEMO_PRICE_RADAR),
        "total_catalog_size": len(PRODUCTS),
        "is_demo_data": True,
        "disclosure": RADAR_DISCLOSURE,
    }
