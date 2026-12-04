"""
Demonstration Historical Monthly Reference Prices (INR ₹) for TechWisee.

Important transparency notice:
These 12-month series are unverified illustrative demonstration price curves
aligned with the demonstration catalog reference prices (`data_origin: "demo"`)
so the Best Time to Buy engine can model seasonal dips (July Prime/Freedom
sales and Oct–Nov Diwali/festive sales) alongside products with no stored
history ("Not enough price history to predict yet.").
Historical records whose exact variant configuration cannot be established
are quarantined in QUARANTINED_PRICE_HISTORY and excluded from predictions.
"""

from typing import Any, Dict, List, Optional, TypedDict


class PricePoint(TypedDict):
    month: int
    year: int
    price: float


class QuarantinedHistoryEntry(TypedDict):
    product_id: str
    status: str
    conflict_type: str
    conflict_reason: str
    quarantined_at: str
    data_origin: str
    history: List[PricePoint]


DEMO_PRICE_HISTORY: Dict[str, List[PricePoint]] = {
    "lap-air-m3-13": [
        {"year": 2025, "month": 12, "price": 129900},
        {"year": 2026, "month": 1, "price": 139900},
        {"year": 2026, "month": 2, "price": 139900},
        {"year": 2026, "month": 3, "price": 134900},
        {"year": 2026, "month": 4, "price": 139900},
        {"year": 2026, "month": 5, "price": 139900},
        {"year": 2026, "month": 6, "price": 134900},
        {"year": 2026, "month": 7, "price": 124900},
        {"year": 2026, "month": 8, "price": 124900},
        {"year": 2026, "month": 9, "price": 134900},
        {"year": 2026, "month": 10, "price": 119900},
        {"year": 2026, "month": 11, "price": 124900},
    ],
    "lap-zephyrus-g14": [
        {"year": 2025, "month": 12, "price": 169990},
        {"year": 2026, "month": 1, "price": 184990},
        {"year": 2026, "month": 2, "price": 184990},
        {"year": 2026, "month": 3, "price": 179990},
        {"year": 2026, "month": 4, "price": 179990},
        {"year": 2026, "month": 5, "price": 184990},
        {"year": 2026, "month": 6, "price": 174990},
        {"year": 2026, "month": 7, "price": 164990},
        {"year": 2026, "month": 8, "price": 169990},
        {"year": 2026, "month": 9, "price": 179990},
        {"year": 2026, "month": 10, "price": 159990},
        {"year": 2026, "month": 11, "price": 164990},
    ],
    "ph-iphone-16-pro": [
        {"year": 2025, "month": 12, "price": 126900},
        {"year": 2026, "month": 1, "price": 129900},
        {"year": 2026, "month": 2, "price": 129900},
        {"year": 2026, "month": 3, "price": 129900},
        {"year": 2026, "month": 4, "price": 129900},
        {"year": 2026, "month": 5, "price": 127900},
        {"year": 2026, "month": 6, "price": 126900},
        {"year": 2026, "month": 7, "price": 124900},
        {"year": 2026, "month": 8, "price": 124900},
        {"year": 2026, "month": 9, "price": 119900},
        {"year": 2026, "month": 10, "price": 114900},
        {"year": 2026, "month": 11, "price": 119900},
    ],
    "ph-pixel-9-pro": [
        {"year": 2025, "month": 12, "price": 99999},
        {"year": 2026, "month": 1, "price": 109999},
        {"year": 2026, "month": 2, "price": 109999},
        {"year": 2026, "month": 3, "price": 104999},
        {"year": 2026, "month": 4, "price": 104999},
        {"year": 2026, "month": 5, "price": 102999},
        {"year": 2026, "month": 6, "price": 99999},
        {"year": 2026, "month": 7, "price": 94999},
        {"year": 2026, "month": 8, "price": 99999},
        {"year": 2026, "month": 9, "price": 104999},
        {"year": 2026, "month": 10, "price": 89999},
        {"year": 2026, "month": 11, "price": 94999},
    ],
    "ph-s24-ultra": [
        {"year": 2025, "month": 12, "price": 114999},
        {"year": 2026, "month": 1, "price": 129999},
        {"year": 2026, "month": 2, "price": 129999},
        {"year": 2026, "month": 3, "price": 124999},
        {"year": 2026, "month": 4, "price": 121999},
        {"year": 2026, "month": 5, "price": 119999},
        {"year": 2026, "month": 6, "price": 114999},
        {"year": 2026, "month": 7, "price": 104999},
        {"year": 2026, "month": 8, "price": 114999},
        {"year": 2026, "month": 9, "price": 116999},
        {"year": 2026, "month": 10, "price": 99999},
        {"year": 2026, "month": 11, "price": 109999},
    ],
    "tv-lg-c4-55": [
        {"year": 2025, "month": 12, "price": 104990},
        {"year": 2026, "month": 1, "price": 114990},
        {"year": 2026, "month": 2, "price": 109990},
        {"year": 2026, "month": 3, "price": 119990},
        {"year": 2026, "month": 4, "price": 119990},
        {"year": 2026, "month": 5, "price": 114990},
        {"year": 2026, "month": 6, "price": 114990},
        {"year": 2026, "month": 7, "price": 104990},
        {"year": 2026, "month": 8, "price": 109990},
        {"year": 2026, "month": 9, "price": 114990},
        {"year": 2026, "month": 10, "price": 97990},
        {"year": 2026, "month": 11, "price": 99990},
    ],
    "tv-tcl-qm8-65": [
        {"year": 2025, "month": 12, "price": 129990},
        {"year": 2026, "month": 1, "price": 139990},
        {"year": 2026, "month": 2, "price": 134990},
        {"year": 2026, "month": 3, "price": 144990},
        {"year": 2026, "month": 4, "price": 144990},
        {"year": 2026, "month": 5, "price": 139990},
        {"year": 2026, "month": 6, "price": 134990},
        {"year": 2026, "month": 7, "price": 124990},
        {"year": 2026, "month": 8, "price": 134990},
        {"year": 2026, "month": 9, "price": 134990},
        {"year": 2026, "month": 10, "price": 119990},
        {"year": 2026, "month": 11, "price": 124990},
    ],
    "hp-sony-xm5": [
        {"year": 2025, "month": 12, "price": 23990},
        {"year": 2026, "month": 1, "price": 28990},
        {"year": 2026, "month": 2, "price": 28990},
        {"year": 2026, "month": 3, "price": 26990},
        {"year": 2026, "month": 4, "price": 27990},
        {"year": 2026, "month": 5, "price": 26990},
        {"year": 2026, "month": 6, "price": 24990},
        {"year": 2026, "month": 7, "price": 21990},
        {"year": 2026, "month": 8, "price": 25990},
        {"year": 2026, "month": 9, "price": 27990},
        {"year": 2026, "month": 10, "price": 19990},
        {"year": 2026, "month": 11, "price": 21990},
    ],
    "cam-sony-a7iv": [
        {"year": 2025, "month": 12, "price": 179990},
        {"year": 2026, "month": 1, "price": 192990},
        {"year": 2026, "month": 2, "price": 192990},
        {"year": 2026, "month": 3, "price": 189990},
        {"year": 2026, "month": 4, "price": 189990},
        {"year": 2026, "month": 5, "price": 184990},
        {"year": 2026, "month": 6, "price": 189990},
        {"year": 2026, "month": 7, "price": 179990},
        {"year": 2026, "month": 8, "price": 189990},
        {"year": 2026, "month": 9, "price": 189990},
        {"year": 2026, "month": 10, "price": 172990},
        {"year": 2026, "month": 11, "price": 174990},
    ],
    "mon-dell-u2723qe": [
        {"year": 2025, "month": 12, "price": 46990},
        {"year": 2026, "month": 1, "price": 52990},
        {"year": 2026, "month": 2, "price": 52990},
        {"year": 2026, "month": 3, "price": 49990},
        {"year": 2026, "month": 4, "price": 52990},
        {"year": 2026, "month": 5, "price": 50990},
        {"year": 2026, "month": 6, "price": 47990},
        {"year": 2026, "month": 7, "price": 44990},
        {"year": 2026, "month": 8, "price": 48990},
        {"year": 2026, "month": 9, "price": 50990},
        {"year": 2026, "month": 10, "price": 44490},
        {"year": 2026, "month": 11, "price": 45490},
    ],
    "mic-shure-mv7plus": [
        {"year": 2025, "month": 12, "price": 27990},
        {"year": 2026, "month": 1, "price": 32990},
        {"year": 2026, "month": 2, "price": 32990},
        {"year": 2026, "month": 3, "price": 31990},
        {"year": 2026, "month": 4, "price": 31990},
        {"year": 2026, "month": 5, "price": 32990},
        {"year": 2026, "month": 6, "price": 30990},
        {"year": 2026, "month": 7, "price": 27990},
        {"year": 2026, "month": 8, "price": 31990},
        {"year": 2026, "month": 9, "price": 31990},
        {"year": 2026, "month": 10, "price": 26990},
        {"year": 2026, "month": 11, "price": 27490},
    ],
}


# Ambiguous-variant historical price series preserved for auditability; excluded from Best Time to Buy
QUARANTINED_PRICE_HISTORY: Dict[str, QuarantinedHistoryEntry] = {
    "lap-zenbook-14": {
        "product_id": "lap-zenbook-14",
        "status": "quarantined",
        "conflict_type": "ambiguous_variant_history",
        "conflict_reason": (
            "Original 12-month series (₹94,990–₹1,09,990) lacks a variant label and overlaps "
            "both the 1024 GB catalog variant (₹1,04,990) and the quarantined 512 GB Price Radar "
            "variant (original ₹1,09,990; offers ₹98,990–₹1,04,990)."
        ),
        "quarantined_at": "2026-12-04T00:00:00+05:30",
        "data_origin": "demo",
        "history": [
            {"year": 2025, "month": 12, "price": 99990},
            {"year": 2026, "month": 1, "price": 109990},
            {"year": 2026, "month": 2, "price": 109990},
            {"year": 2026, "month": 3, "price": 106990},
            {"year": 2026, "month": 4, "price": 109990},
            {"year": 2026, "month": 5, "price": 109990},
            {"year": 2026, "month": 6, "price": 104990},
            {"year": 2026, "month": 7, "price": 96990},
            {"year": 2026, "month": 8, "price": 99990},
            {"year": 2026, "month": 9, "price": 104990},
            {"year": 2026, "month": 10, "price": 94990},
            {"year": 2026, "month": 11, "price": 97990},
        ],
    },
}


def get_price_history(product_id: str) -> List[PricePoint]:
    return DEMO_PRICE_HISTORY.get(product_id, [])


def get_quarantined_price_history(product_id: str) -> Optional[QuarantinedHistoryEntry]:
    return QUARANTINED_PRICE_HISTORY.get(product_id)
