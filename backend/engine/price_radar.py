"""
TechWisee Price Radar — Cross-Retailer Comparison Engine (Step 3 Repository-Backed).

Architecture notes:
- Retrieves exact-variant retailer offers and quarantine records strictly through
  `OfferRepository` and `ProductRepository` (no hardcoded data-module imports).
- Enforces exact product, model, and variant matching (`variant_label`).
- Excludes quarantined records cleanly by default while preserving honest notices.
- Computes display enrichments, verified discount badges, and lowest available prices
  strictly in the engine layer (storage returns raw exact-variant offers only).
"""

from typing import Any, Dict, List, Optional

from backend.categories.registry import CATEGORIES
from backend.repositories import (
    OfferRepository,
    ProductRepository,
    RepositoryContainer,
    resolve_repositories,
)
from backend.utils import format_inr

_UNSET = object()


def _is_available(availability: str) -> bool:
    low = (availability or "").lower()
    return "out of stock" not in low


def _enrich_offer(
    raw: Dict[str, Any],
    lowest_price: Optional[int],
    *,
    allow_purchase_links: bool = True,
) -> Dict[str, Any]:
    price = int(raw["price"])
    original_price = int(raw["original_price"]) if raw.get("original_price") else None
    is_demo = bool(raw.get("is_demo", True))
    data_origin = raw.get("data_origin", "demo" if is_demo else "external")
    offer_verification = raw.get("offer_verification", "unverified")
    # Demo or unverified offers must never present discounts as verified
    discount_verified = (
        not is_demo
        and offer_verification == "verified"
        and bool(raw.get("discount_verified"))
        and original_price is not None
        and original_price > price
    )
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
        "listing_url": raw["listing_url"] if allow_purchase_links else None,
        "availability": raw.get("availability", "Unknown"),
        "is_available": available,
        "last_verified": raw["last_verified"],
        "is_demo": is_demo,
        "data_origin": data_origin,
        "offer_verification": "unverified" if is_demo else offer_verification,
        "is_lowest": available and lowest_price is not None and price == lowest_price,
    }


def build_price_radar_response(
    product: Dict[str, Any],
    entry: Optional[Dict[str, Any]],
    quarantined: Optional[Dict[str, Any]],
    disclosure: str,
) -> Dict[str, Any]:
    """Assemble exact-variant cross-retailer comparison payload from repository records."""
    pub_caps = (product.get("publication") or {}).get("capabilities") or {}
    allow_links = True
    if product.get("is_demo") is False and not product.get("is_preview_only") and isinstance(product.get("publication"), dict):
        if not pub_caps.get("retailer_offer_matching") or not pub_caps.get("verified_current_prices"):
            entry = None
        allow_links = bool(pub_caps.get("retailer_purchase_links"))
    if not entry or not entry.get("offers"):
        is_quarantined = quarantined is not None
        status_message = (
            "Cross-retailer Price Radar offers for this model are quarantined due to a configuration mismatch (exact variant verification required)."
            if is_quarantined
            else "Cross-retailer Price Radar demo coverage is not yet configured for this model."
        )
        return {
            "product_id": product["id"],
            "has_radar_data": False,
            "is_demo_data": bool(product.get("is_demo", True)),
            "data_origin": product.get("data_origin", "demo" if product.get("is_demo", True) else "external"),
            "exact_variant_matched": False,
            "is_quarantined": is_quarantined,
            "quarantine_reason": quarantined["conflict_reason"] if quarantined else None,
            "conflict_fields": list(quarantined["conflicting_fields"]) if quarantined else [],
            "variant_label": None,
            "retailer_count": 0,
            "lowest_offer": None,
            "highest_price": None,
            "potential_savings": 0,
            "offers": [],
            "status_message": status_message,
            "disclosure": disclosure,
        }

    raw_offers = list(entry["offers"])
    available_offers = [o for o in raw_offers if _is_available(o.get("availability", ""))]
    pool_for_lowest = available_offers if available_offers else raw_offers
    lowest_price = min(int(o["price"]) for o in pool_for_lowest)
    highest_price = max(int(o["price"]) for o in raw_offers)

    sorted_raw = sorted(raw_offers, key=lambda o: (0 if _is_available(o.get("availability", "")) else 1, int(o["price"])))
    enriched = [
        _enrich_offer(o, lowest_price if available_offers else None, allow_purchase_links=allow_links)
        for o in sorted_raw
    ]
    if not available_offers and enriched:
        enriched[0]["is_lowest"] = True

    lowest_offer = next((o for o in enriched if o["is_lowest"]), enriched[0] if enriched else None)
    potential_savings = max(0, highest_price - int(lowest_offer["price"])) if lowest_offer else 0

    reference_mrp = max((int(o["original_price"]) for o in raw_offers if o.get("original_price")), default=None)
    savings_vs_mrp = (
        max(0, reference_mrp - int(lowest_offer["price"]))
        if lowest_offer and reference_mrp and lowest_offer.get("discount_verified")
        else None
    )
    is_demo_data = all(o["is_demo"] for o in enriched) if enriched else True

    return {
        "product_id": product["id"],
        "has_radar_data": True,
        "is_demo_data": is_demo_data,
        "data_origin": "demo" if is_demo_data else "external",
        "exact_variant_matched": True,
        "is_quarantined": False,
        "quarantine_reason": None,
        "conflict_fields": [],
        "variant_label": entry["variant_label"],
        "retailer_count": len(enriched),
        "lowest_offer": lowest_offer,
        "highest_price": highest_price,
        "potential_savings": potential_savings,
        "savings_vs_mrp": savings_vs_mrp,
        "offers": enriched,
        "status_message": (
            f"Lowest demo listing: {format_inr(lowest_offer['price'])} at {lowest_offer['retailer']}"
            + (f" (save {format_inr(potential_savings)} across demo listings)" if potential_savings > 0 else "")
            if lowest_offer
            else "No retailer offers available."
        ),
        "disclosure": disclosure,
    }


def get_price_radar_for_product(
    product: Dict[str, Any],
    *,
    offer_repo: Optional[OfferRepository] = None,
    repositories: Optional[RepositoryContainer] = None,
    preloaded_entry: Any = _UNSET,
    preloaded_quarantined: Any = _UNSET,
    disclosure: Optional[str] = None,
) -> Dict[str, Any]:
    """Build exact-variant cross-retailer comparison data via `OfferRepository`."""
    repos: Optional[RepositoryContainer] = None
    if preloaded_entry is _UNSET or disclosure is None:
        repos = resolve_repositories(repositories, offer_repo=offer_repo)

    entry = (
        repos.offers.get_variant_offers(product["id"])
        if preloaded_entry is _UNSET and repos is not None
        else preloaded_entry
    )
    if entry is None:
        if preloaded_quarantined is _UNSET:
            if repos is None:
                repos = resolve_repositories(repositories, offer_repo=offer_repo)
            quarantined = repos.offers.get_quarantined_entry(product["id"])
        else:
            quarantined = preloaded_quarantined
    else:
        quarantined = None

    resolved_disclosure = disclosure if disclosure is not None else repos.offers.get_disclosure()  # type: ignore[union-attr]
    return build_price_radar_response(product, entry, quarantined, resolved_disclosure)


def list_price_radar_highlights(
    category_id: Optional[str] = None,
    query: Optional[str] = None,
    *,
    product_repo: Optional[ProductRepository] = None,
    offer_repo: Optional[OfferRepository] = None,
    repositories: Optional[RepositoryContainer] = None,
) -> Dict[str, Any]:
    """Return all active (non-quarantined) products with Price Radar data using batch repo reads."""
    repos = resolve_repositories(repositories, product_repo=product_repo, offer_repo=offer_repo)
    total_covered = None
    if category_id in CATEGORIES:
        active_entries = repos.offers.list_active_variant_entries(category_ids=[category_id])
        total_covered = repos.offers.count_active_variants()
    else:
        active_entries = repos.offers.list_active_variant_entries()
    disclosure = repos.offers.get_disclosure()

    pids = [entry["product_id"] for entry in active_entries]
    products_by_id = repos.products.get_by_ids(pids) if pids else {}

    q = (query or "").strip().lower()
    items: List[Dict[str, Any]] = []

    for entry in active_entries:
        pid = entry["product_id"]
        prod = products_by_id.get(pid)
        if not prod:
            continue
        if category_id and prod["category"] != category_id:
            continue
        radar = build_price_radar_response(prod, entry, None, disclosure)
        if not radar["has_radar_data"] or radar.get("is_quarantined"):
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
    prod_meta = repos.products.get_metadata()
    if total_covered is None:
        total_covered = repos.offers.count_active_variants() if active_entries else 0
    return {
        "items": items,
        "total": len(items),
        "total_catalog_covered": total_covered,
        "quarantined_count": repos.offers.count_quarantined_variants(),
        "total_catalog_size": repos.products.count(),
        "is_demo_data": bool(prod_meta.get("is_demo_data", True)),
        "data_origin": prod_meta.get("data_origin", "demo"),
        "disclosure": disclosure,
    }
