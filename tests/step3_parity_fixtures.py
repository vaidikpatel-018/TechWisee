"""
Version-Controlled Pre-Step-3 API & Engine Parity Reference Fixtures.

Captured before Step 3 repository extraction (`step3_pre_baselines`) and sanitized
into compact deterministic assertions so offline tests verify zero behavioural
regression across search, comparison, Price Radar, Best Time to Buy,
Discoveries, and Flask HTTP endpoints without relying on untracked temp files.
"""

from datetime import date

FROZEN_PARITY_DATE = date(2026, 12, 4)

STEP3_PARITY_FIXTURES = {
    "search_iphone": {
        "exact_matches": [
            ("ph-iphone-16-pro", "exact", True, 122900),
            ("ph-iphone-16", "partial", False, None),
            ("ph-pixel-9-pro", "partial", True, 99999),
        ],
        "similar_in_category": ["ph-s24-ultra", "ph-oneplus-13", "ph-xiaomi-14", "ph-s24-base"],
        "cross_brand_alternatives": ["ph-oneplus-12r", "ph-nothing-2", "ph-pixel-8a", "ph-galaxy-a55"],
        "total_matches": 3,
    },
    "search_typo_macbok": {
        "exact_matches": [("lap-mbp-14-pro", "fuzzy"), ("lap-air-m3-13", "fuzzy")],
        "did_you_mean": "macbook",
    },
    "search_empty_laptops_120k": {
        "exact_ids": ["lap-zenbook-14", "lap-pavilion-aero", "lap-aspire-swift", "lap-nitro-v15"],
        "total_matches": 4,
    },
    "compare_air_vs_nitro": {
        "headline": "No single universal winner — MacBook Air 13 (M3 Series) vs Nitro V 15 (RTX 4050)",
        "rows": [
            ("price", "b", "₹1,34,900", "₹84,990"),
            ("cpu_label", "a", "Apple M3 8-Core", "Core i5-13420H"),
            ("gpu_label", "b", "10-Core Integrated", "RTX 4050 75W"),
            ("ram_gb", "tie", "16 GB", "16 GB"),
            ("storage_gb", "tie", "512 GB", "512 GB"),
            ("display_label", "a", "13.6\" Liquid Retina IPS", "15.6\" FHD IPS 144Hz"),
            ("refresh_hz", "b", "60 Hz", "144 Hz"),
            ("battery_hours", "a", "15 hrs", "5 hrs"),
            ("weight_kg", "a", "1.24 kg", "2.11 kg"),
            ("is_upgradeable", "b", "Fixed (non-upgradeable)", "User-upgradeable"),
        ],
    },
    "radar_iphone": {
        "variant_label": "256 GB · A18 Pro · 6.3\" Natural Titanium",
        "lowest_price": 122900,
        "potential_savings": 7000,
        "retailer_count": 4,
    },
    "radar_highlights": {
        "total": 22,
        "top6_ids": ["ph-s24-ultra", "ph-pixel-9-pro", "cam-sony-a7iv", "tv-lg-c4-55", "lap-air-m3-13", "ph-iphone-16-pro"],
        "quarantined_count": 2,
        "total_catalog_size": 126,
    },
    "timing_air_m3": {
        "suggested_action": "MONITOR",
        "confidence": "High",
        "expected_discount_period": "July–August & October–November",
        "history_summary": {"data_points": 12, "recorded_avg": 132400, "recorded_high": 139900, "recorded_low": 119900},
    },
    "discoveries": {
        "buckets": {
            "discoveries": ["lap-framework-13", "mon-dell-aw3423dwf", "mic-rode-nt1-5g", "kb-wooting-60he"],
            "good_value": ["mon-dell-p2425h", "gam-8bitdo-pro2", "mse-logi-g305", "mic-fifine-am8"],
            "popular": ["hp-apple-app2", "mse-logi-mx3s", "gam-steamdeck-oled", "spk-jbl-charge5"],
            "worth_exploring": ["ph-s24-ultra", "cam-sony-a7iv", "tv-lg-c4-55", "lap-air-m3-13"],
        },
        "featured_mix": [
            "hp-apple-app2",
            "lap-framework-13",
            "mon-dell-p2425h",
            "ph-s24-ultra",
            "mse-logi-mx3s",
            "mon-dell-aw3423dwf",
            "gam-8bitdo-pro2",
            "cam-sony-a7iv",
        ],
    },
    "http_recommend_smartphones_photo": [
        ("ph-oneplus-13", 95.22, 69999.0),
        ("ph-pixel-9-pro", 93.15, 109999.0),
        ("ph-xiaomi-14", 93.06, 64999.0),
        ("ph-s24-base", 87.68, 64999.0),
    ],
    "http_products_sony_30k": ["hp-sony-xm5", "hp-sony-wf-xm5", "gam-dualsense-edge", "hp-sony-ch720n"],
}
