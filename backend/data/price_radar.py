"""
Illustrative Multi-Retailer Price Radar Demo Data (INR ₹) for TechWisee.

Architecture & Transparency Rules:
- Kept strictly separate from the main product catalog (catalog.py).
- Compares the EXACT same product, model, and variant configuration across
  retailers (never loose name-only matches).
- All prices, discounts, availability statuses, and URLs are unverified
  illustrative demonstration entries (`is_demo: True`, `data_origin: "demo"`,
  `offer_verification: "unverified"`), NOT live retail scraping or independently
  verified store listings.
- Entries whose variant specification conflicts with catalog.py are held in
  QUARANTINED_PRICE_RADAR and excluded from active Price Radar results.
"""

from typing import Any, Dict, List, Optional, TypedDict


RADAR_DISCLOSURE = (
    "Illustrative demonstration retailer comparison (INR ₹, unverified). "
    "No live store scraping or independently verified retail prices are claimed."
)
RADAR_DEFAULT_TIMESTAMP = "2026-12-02T14:30:00+05:30"
RADAR_DEFAULT_VERIFIED = RADAR_DEFAULT_TIMESTAMP  # Backward-compatible constant alias

VALID_OFFER_VERIFICATIONS = ("unverified", "verified", "stale", "unavailable")


class RetailerOffer(TypedDict):
    retailer: str
    price: int
    original_price: Optional[int]
    discount_verified: bool
    listing_url: str
    availability: str
    last_verified: str
    is_demo: bool
    data_origin: str
    offer_verification: str


class ProductRadarEntry(TypedDict):
    variant_label: str
    offers: List[RetailerOffer]


class QuarantinedRadarEntry(TypedDict):
    product_id: str
    status: str
    conflict_type: str
    conflicting_fields: List[str]
    catalog_configuration: Dict[str, Any]
    radar_configuration: Dict[str, Any]
    conflict_reason: str
    quarantined_at: str
    data_origin: str
    original_entry: ProductRadarEntry


def _offer(
    retailer: str,
    pid: str,
    price: int,
    original_price: Optional[int] = None,
    discount_verified: bool = False,
    availability: str = "In Stock (Demo)",
    last_verified: str = RADAR_DEFAULT_TIMESTAMP,
    *,
    data_origin: str = "demo",
    offer_verification: str = "unverified",
) -> RetailerOffer:
    if offer_verification not in VALID_OFFER_VERIFICATIONS:
        raise ValueError(f"Invalid offer_verification: {offer_verification}")
    is_demo = data_origin == "demo"
    # Demo or unverified offers must never claim verified discounts
    effective_discount_verified = (
        bool(discount_verified) and not is_demo and offer_verification == "verified"
    )
    slug = retailer.lower().replace(" ", "-").replace(".", "")
    return {
        "retailer": retailer,
        "price": price,
        "original_price": original_price,
        "discount_verified": effective_discount_verified,
        "listing_url": f"https://example.com/demo-price-radar/{slug}/{pid}",
        "availability": availability,
        "last_verified": last_verified,
        "is_demo": is_demo,
        "data_origin": data_origin,
        "offer_verification": "unverified" if is_demo else offer_verification,
    }


DEMO_PRICE_RADAR: Dict[str, ProductRadarEntry] = {
    # ==================== LAPTOPS ====================
    "lap-air-m3-13": {
        "variant_label": "Apple M3 8-Core · 16 GB RAM · 512 GB SSD · 13.6\"",
        "offers": [
            _offer("Amazon India", "lap-air-m3-13", 124900, 134900, True, "In Stock (Demo)", "2026-12-02T14:15:00+05:30"),
            _offer("Flipkart", "lap-air-m3-13", 126990, 134900, True, "In Stock (Demo)", "2026-12-02T14:05:00+05:30"),
            _offer("Croma", "lap-air-m3-13", 129900, 134900, True, "Limited Stock (Demo)", "2026-12-02T13:40:00+05:30"),
            _offer("Reliance Digital", "lap-air-m3-13", 131900, None, False, "In Stock (Demo)", "2026-12-02T13:20:00+05:30"),
        ],
    },

    # ==================== SMARTPHONES ====================
    "ph-iphone-16-pro": {
        "variant_label": "256 GB · A18 Pro · 6.3\" Natural Titanium",
        "offers": [
            _offer("Flipkart", "ph-iphone-16-pro", 122900, 129900, True, "In Stock (Demo)", "2026-12-02T14:25:00+05:30"),
            _offer("Amazon India", "ph-iphone-16-pro", 124900, 129900, True, "In Stock (Demo)", "2026-12-02T14:18:00+05:30"),
            _offer("Croma", "ph-iphone-16-pro", 127900, 129900, False, "In Stock (Demo)", "2026-12-02T13:50:00+05:30"),
            _offer("Reliance Digital", "ph-iphone-16-pro", 129900, 129900, False, "Limited Stock (Demo)", "2026-12-02T13:10:00+05:30"),
        ],
    },
    "ph-s24-ultra": {
        "variant_label": "12 GB RAM · 256 GB · Titanium Gray",
        "offers": [
            _offer("Amazon India", "ph-s24-ultra", 109999, 129999, True, "In Stock (Demo)", "2026-12-02T14:22:00+05:30"),
            _offer("Flipkart", "ph-s24-ultra", 112999, 129999, True, "In Stock (Demo)", "2026-12-02T14:10:00+05:30"),
            _offer("Croma", "ph-s24-ultra", 117999, 129999, True, "In Stock (Demo)", "2026-12-02T13:30:00+05:30"),
            _offer("Reliance Digital", "ph-s24-ultra", 119999, None, False, "In Stock (Demo)", "2026-12-02T12:45:00+05:30"),
        ],
    },
    "ph-pixel-9-pro": {
        "variant_label": "16 GB RAM · 256 GB · Hazel",
        "offers": [
            _offer("Flipkart", "ph-pixel-9-pro", 99999, 109999, True, "In Stock (Demo)", "2026-12-02T14:00:00+05:30"),
            _offer("Croma", "ph-pixel-9-pro", 104999, 109999, True, "Limited Stock (Demo)", "2026-12-02T13:25:00+05:30"),
            _offer("Reliance Digital", "ph-pixel-9-pro", 109999, None, False, "Out of Stock (Demo)", "2026-12-02T11:50:00+05:30"),
        ],
    },
    "ph-oneplus-13": {
        "variant_label": "16 GB RAM · 512 GB · Midnight Ocean",
        "offers": [
            _offer("Amazon India", "ph-oneplus-13", 66999, 69999, True, "In Stock (Demo)", "2026-12-02T14:12:00+05:30"),
            _offer("Croma", "ph-oneplus-13", 68999, 69999, False, "In Stock (Demo)", "2026-12-02T13:15:00+05:30"),
            _offer("Reliance Digital", "ph-oneplus-13", 69999, None, False, "In Stock (Demo)", "2026-12-02T12:30:00+05:30"),
        ],
    },

    # ==================== TELEVISIONS ====================
    "tv-lg-c4-55": {
        "variant_label": "55\" 4K UHD WOLED Evo · 144Hz (India Model)",
        "offers": [
            _offer("Reliance Digital", "tv-lg-c4-55", 102990, 119990, True, "In Stock (Demo)", "2026-12-02T14:05:00+05:30"),
            _offer("Amazon India", "tv-lg-c4-55", 105990, 119990, True, "In Stock (Demo)", "2026-12-02T13:55:00+05:30"),
            _offer("Croma", "tv-lg-c4-55", 107990, 119990, True, "In Stock (Demo)", "2026-12-02T13:30:00+05:30"),
            _offer("Flipkart", "tv-lg-c4-55", 109990, None, False, "Limited Stock (Demo)", "2026-12-02T12:40:00+05:30"),
        ],
    },
    "tv-tcl-q6-55": {
        "variant_label": "55\" 4K UHD QLED · 60Hz Google TV",
        "offers": [
            _offer("Flipkart", "tv-tcl-q6-55", 44990, 54990, True, "In Stock (Demo)", "2026-12-02T14:10:00+05:30"),
            _offer("Amazon India", "tv-tcl-q6-55", 46490, 54990, True, "In Stock (Demo)", "2026-12-02T13:50:00+05:30"),
            _offer("Reliance Digital", "tv-tcl-q6-55", 48990, None, False, "In Stock (Demo)", "2026-12-02T12:15:00+05:30"),
        ],
    },

    # ==================== MONITORS ====================
    "mon-dell-u2723qe": {
        "variant_label": "27\" 4K IPS Black · 90W USB-C Hub",
        "offers": [
            _offer("Amazon India", "mon-dell-u2723qe", 45990, 52990, True, "In Stock (Demo)", "2026-12-02T14:00:00+05:30"),
            _offer("Flipkart", "mon-dell-u2723qe", 47990, 52990, True, "Limited Stock (Demo)", "2026-12-02T13:20:00+05:30"),
            _offer("Croma", "mon-dell-u2723qe", 48990, None, False, "Unknown", "2026-12-02T11:00:00+05:30"),
        ],
    },
    "mon-gigabyte-m27u": {
        "variant_label": "27\" 4K SS IPS · 160Hz HDMI 2.1",
        "offers": [
            _offer("Amazon India", "mon-gigabyte-m27u", 34990, 39990, True, "In Stock (Demo)", "2026-12-02T13:50:00+05:30"),
            _offer("Flipkart", "mon-gigabyte-m27u", 36990, None, False, "In Stock (Demo)", "2026-12-02T13:10:00+05:30"),
        ],
    },

    # ==================== CAMERAS ====================
    "cam-sony-a7iv": {
        "variant_label": "33MP Full-Frame Mirrorless · Body Only",
        "offers": [
            _offer("Amazon India", "cam-sony-a7iv", 176990, 192990, True, "In Stock (Demo)", "2026-12-02T14:15:00+05:30"),
            _offer("Flipkart", "cam-sony-a7iv", 179990, 192990, True, "Limited Stock (Demo)", "2026-12-02T13:45:00+05:30"),
            _offer("Croma", "cam-sony-a7iv", 184990, None, False, "In Stock (Demo)", "2026-12-02T12:20:00+05:30"),
            _offer("Reliance Digital", "cam-sony-a7iv", 184990, None, False, "In Stock (Demo)", "2026-12-02T12:00:00+05:30"),
        ],
    },
    "cam-canon-r50": {
        "variant_label": "APS-C 24.2MP · RF-S 18-45mm Kit",
        "offers": [
            _offer("Flipkart", "cam-canon-r50", 73990, 81990, True, "In Stock (Demo)", "2026-12-02T14:05:00+05:30"),
            _offer("Amazon India", "cam-canon-r50", 75990, 81990, True, "In Stock (Demo)", "2026-12-02T13:40:00+05:30"),
            _offer("Reliance Digital", "cam-canon-r50", 78990, None, False, "In Stock (Demo)", "2026-12-02T12:10:00+05:30"),
        ],
    },

    # ==================== HEADPHONES & EARBUDS ====================
    "hp-sony-xm5": {
        "variant_label": "Over-Ear Wireless ANC · Black (India Warranty)",
        "offers": [
            _offer("Amazon India", "hp-sony-xm5", 21990, 29990, True, "In Stock (Demo)", "2026-12-02T14:25:00+05:30"),
            _offer("Flipkart", "hp-sony-xm5", 22990, 29990, True, "In Stock (Demo)", "2026-12-02T14:12:00+05:30"),
            _offer("Croma", "hp-sony-xm5", 24990, 29990, True, "In Stock (Demo)", "2026-12-02T13:50:00+05:30"),
            _offer("Reliance Digital", "hp-sony-xm5", 24990, None, False, "Limited Stock (Demo)", "2026-12-02T13:00:00+05:30"),
        ],
    },
    "hp-apple-app2": {
        "variant_label": "2nd Gen · USB-C MagSafe Case",
        "offers": [
            _offer("Flipkart", "hp-apple-app2", 19990, 24900, True, "In Stock (Demo)", "2026-12-02T14:20:00+05:30"),
            _offer("Amazon India", "hp-apple-app2", 20490, 24900, True, "In Stock (Demo)", "2026-12-02T14:10:00+05:30"),
            _offer("Croma", "hp-apple-app2", 21900, 24900, False, "In Stock (Demo)", "2026-12-02T13:30:00+05:30"),
            _offer("Reliance Digital", "hp-apple-app2", 21900, None, False, "In Stock (Demo)", "2026-12-02T13:05:00+05:30"),
        ],
    },
    "hp-senn-m4": {
        "variant_label": "Over-Ear Wireless ANC · 60h · Graphite",
        "offers": [
            _offer("Amazon India", "hp-senn-m4", 24490, 34990, True, "In Stock (Demo)", "2026-12-02T13:55:00+05:30"),
            _offer("Flipkart", "hp-senn-m4", 25990, 34990, True, "In Stock (Demo)", "2026-12-02T13:35:00+05:30"),
            _offer("Croma", "hp-senn-m4", 26990, None, False, "Limited Stock (Demo)", "2026-12-02T12:15:00+05:30"),
        ],
    },

    # ==================== MICROPHONES ====================
    "mic-shure-mv7plus": {
        "variant_label": "USB-C + XLR Hybrid Dynamic · Black (No Stand)",
        "offers": [
            _offer("Amazon India", "mic-shure-mv7plus", 27990, 32990, True, "In Stock (Demo)", "2026-12-02T14:00:00+05:30"),
            _offer("Flipkart", "mic-shure-mv7plus", 29490, None, False, "Limited Stock (Demo)", "2026-12-02T12:45:00+05:30"),
            _offer("Croma", "mic-shure-mv7plus", 29990, None, False, "Out of Stock (Demo)", "2026-12-02T11:30:00+05:30"),
        ],
    },
    "mic-elgato-wave3": {
        "variant_label": "USB-C Condenser · Matte Black",
        "offers": [
            _offer("Amazon India", "mic-elgato-wave3", 14490, 16990, True, "In Stock (Demo)", "2026-12-02T13:50:00+05:30"),
            _offer("Flipkart", "mic-elgato-wave3", 15990, None, False, "In Stock (Demo)", "2026-12-02T12:30:00+05:30"),
        ],
    },

    # ==================== KEYBOARDS ====================
    "kb-logitech-mx-keys": {
        "variant_label": "Full-Size Wireless · Logi Bolt · Graphite",
        "offers": [
            _offer("Amazon India", "kb-logitech-mx-keys", 10495, 12995, True, "In Stock (Demo)", "2026-12-02T14:15:00+05:30"),
            _offer("Flipkart", "kb-logitech-mx-keys", 10995, 12995, True, "In Stock (Demo)", "2026-12-02T13:45:00+05:30"),
            _offer("Croma", "kb-logitech-mx-keys", 11495, None, False, "In Stock (Demo)", "2026-12-02T12:50:00+05:30"),
            _offer("Reliance Digital", "kb-logitech-mx-keys", 11495, None, False, "Limited Stock (Demo)", "2026-12-02T12:10:00+05:30"),
        ],
    },
    "kb-keychron-v1-max": {
        "variant_label": "75% Tri-Mode Wireless · Gateron Jupiter Hot-Swap",
        "offers": [
            _offer("Amazon India", "kb-keychron-v1-max", 8499, 9999, True, "In Stock (Demo)", "2026-12-02T13:30:00+05:30"),
            _offer("Flipkart", "kb-keychron-v1-max", 8999, None, False, "In Stock (Demo)", "2026-12-02T12:40:00+05:30"),
        ],
    },

    # ==================== COMPUTER MICE ====================
    "mse-logi-mx3s": {
        "variant_label": "Wireless 8000 DPI · Logi Bolt · Graphite",
        "offers": [
            _offer("Amazon India", "mse-logi-mx3s", 7795, 9995, True, "In Stock (Demo)", "2026-12-02T14:20:00+05:30"),
            _offer("Flipkart", "mse-logi-mx3s", 7995, 9995, True, "In Stock (Demo)", "2026-12-02T14:00:00+05:30"),
            _offer("Croma", "mse-logi-mx3s", 8495, None, False, "In Stock (Demo)", "2026-12-02T13:15:00+05:30"),
            _offer("Reliance Digital", "mse-logi-mx3s", 8495, None, False, "In Stock (Demo)", "2026-12-02T12:45:00+05:30"),
        ],
    },

    # ==================== SPEAKERS ====================
    "spk-jbl-charge5": {
        "variant_label": "40W RMS Portable IP67 · Black",
        "offers": [
            _offer("Flipkart", "spk-jbl-charge5", 13499, 18999, True, "In Stock (Demo)", "2026-12-02T14:10:00+05:30"),
            _offer("Amazon India", "spk-jbl-charge5", 13999, 18999, True, "In Stock (Demo)", "2026-12-02T14:00:00+05:30"),
            _offer("Croma", "spk-jbl-charge5", 14999, 18999, True, "In Stock (Demo)", "2026-12-02T13:20:00+05:30"),
            _offer("Reliance Digital", "spk-jbl-charge5", 14999, None, False, "In Stock (Demo)", "2026-12-02T12:55:00+05:30"),
        ],
    },

    # ==================== TABLETS ====================
    "tab-ipad-air-m2-11": {
        "variant_label": "11\" Apple M2 · 128 GB Wi-Fi · Space Grey",
        "offers": [
            _offer("Flipkart", "tab-ipad-air-m2-11", 56900, 59900, True, "In Stock (Demo)", "2026-12-02T14:15:00+05:30"),
            _offer("Amazon India", "tab-ipad-air-m2-11", 57900, 59900, True, "In Stock (Demo)", "2026-12-02T14:05:00+05:30"),
            _offer("Croma", "tab-ipad-air-m2-11", 59900, None, False, "In Stock (Demo)", "2026-12-02T13:30:00+05:30"),
            _offer("Reliance Digital", "tab-ipad-air-m2-11", 59900, None, False, "In Stock (Demo)", "2026-12-02T13:00:00+05:30"),
        ],
    },

    # ==================== GAMING ACCESSORIES ====================
    "gam-dualsense-edge": {
        "variant_label": "PS5 / PC Wireless · Replaceable Stick Modules · White",
        "offers": [
            _offer("Amazon India", "gam-dualsense-edge", 15990, 18990, True, "In Stock (Demo)", "2026-12-02T14:05:00+05:30"),
            _offer("Flipkart", "gam-dualsense-edge", 16490, 18990, True, "In Stock (Demo)", "2026-12-02T13:45:00+05:30"),
            _offer("Croma", "gam-dualsense-edge", 16990, None, False, "Limited Stock (Demo)", "2026-12-02T12:25:00+05:30"),
            _offer("Reliance Digital", "gam-dualsense-edge", 16990, None, False, "In Stock (Demo)", "2026-12-02T12:00:00+05:30"),
        ],
    },
}


# Conflicting demo entries preserved for auditability; excluded from active Price Radar lookups
QUARANTINED_PRICE_RADAR: Dict[str, QuarantinedRadarEntry] = {
    "lap-zenbook-14": {
        "product_id": "lap-zenbook-14",
        "status": "quarantined",
        "conflict_type": "variant_spec_mismatch",
        "conflicting_fields": ["storage_gb"],
        "catalog_configuration": {
            "cpu_label": "Ryzen AI 7 Series",
            "ram_gb": 16,
            "storage_gb": 1024,
            "reference_price_inr": 104990,
        },
        "radar_configuration": {
            "variant_label": "Ryzen AI · 16 GB RAM · 512 GB SSD · 14\" OLED",
        },
        "conflict_reason": (
            "Catalogue record lap-zenbook-14 specifies 1024 GB (1 TB) SSD, whereas "
            "the original Price Radar record specifies 512 GB SSD."
        ),
        "quarantined_at": "2026-12-04T00:00:00+05:30",
        "data_origin": "demo",
        "original_entry": {
            "variant_label": "Ryzen AI · 16 GB RAM · 512 GB SSD · 14\" OLED",
            "offers": [
                _offer("Flipkart", "lap-zenbook-14", 98990, 109990, False, "In Stock (Demo)", "2026-12-02T14:20:00+05:30"),
                _offer("Amazon India", "lap-zenbook-14", 101990, 109990, False, "In Stock (Demo)", "2026-12-02T14:10:00+05:30"),
                _offer("Croma", "lap-zenbook-14", 104990, None, False, "In Stock (Demo)", "2026-12-02T12:50:00+05:30"),
                _offer("Reliance Digital", "lap-zenbook-14", 104990, None, False, "Limited Stock (Demo)", "2026-12-02T11:30:00+05:30"),
            ],
        },
    },
    "lap-pavilion-aero": {
        "product_id": "lap-pavilion-aero",
        "status": "quarantined",
        "conflict_type": "variant_spec_mismatch",
        "conflicting_fields": ["cpu_label"],
        "catalog_configuration": {
            "cpu_label": "Ryzen 5 8640U",
            "gpu_label": "Radeon 760M",
            "ram_gb": 16,
            "storage_gb": 512,
            "reference_price_inr": 73990,
        },
        "radar_configuration": {
            "variant_label": "Ryzen 7 · 16 GB RAM · 512 GB SSD · 13.3\"",
        },
        "conflict_reason": (
            "Catalogue record lap-pavilion-aero specifies Ryzen 5 8640U (Radeon 760M), whereas "
            "the original Price Radar record specifies Ryzen 7."
        ),
        "quarantined_at": "2026-12-04T00:00:00+05:30",
        "data_origin": "demo",
        "original_entry": {
            "variant_label": "Ryzen 7 · 16 GB RAM · 512 GB SSD · 13.3\"",
            "offers": [
                _offer("Amazon India", "lap-pavilion-aero", 69990, 79990, False, "In Stock (Demo)", "2026-12-02T13:55:00+05:30"),
                _offer("Flipkart", "lap-pavilion-aero", 71490, 79990, False, "In Stock (Demo)", "2026-12-02T13:45:00+05:30"),
                _offer("Reliance Digital", "lap-pavilion-aero", 73990, None, False, "In Stock (Demo)", "2026-12-02T12:00:00+05:30"),
            ],
        },
    },
}


def get_radar_entry(product_id: str) -> Optional[ProductRadarEntry]:
    return DEMO_PRICE_RADAR.get(product_id)


def get_quarantined_radar_entry(product_id: str) -> Optional[QuarantinedRadarEntry]:
    return QUARANTINED_PRICE_RADAR.get(product_id)
