"""
Step 2C Comprehensive Recommendation Engine Evaluation & Edge-Case Tests.

Covers:
1. Adaptive monotonic budget tolerance across low/mid/high price tiers & strict ceilings.
2. Trade-off justification near budget boundaries & anti-price-inflation guarantees.
3. Verified available Price Radar pricing vs unverified/demo vs missing/None prices.
4. Capability-aware hard constraints (wireless, microphone, battery portability, unknown capabilities).
5. Explicit missing-data vs not_applicable vs known_unsupported vs genuine 0 accounting.
6. Workload-specific diminishing returns (16 GB vs 32 GB RAM, refresh rate, polling rate).
7. Independence from unrelated extreme outlier products (no MinMaxScaler distortion).
8. Empty pool / zero known features stability (no NaN, Infinity, or ZeroDivisionError).
9. Determinism, jargon-free concise explanations, explicit fallback approval, zero UI % match scores.
"""

from copy import deepcopy
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app
from backend.categories.registry import CATEGORIES
from backend.data.catalog import CANONICAL_PRODUCTS, get_product_by_id
from backend.data.compat import serialize_product
from backend.engine.budget_policy import (
    compute_budget_tolerance,
    resolve_effective_price,
)
from backend.engine.recommender import ALGORITHM_VERSION, recommend_products
from backend.engine.utility_model import compute_feature_utility


def _make_laptop(
    pid: str,
    price,
    ram_gb=16,
    storage_gb=512,
    cpu_score=8.5,
    gpu_score=6.0,
    display_score=8.5,
    battery_hours=11.0,
    portability_score=8.5,
    weight_kg=1.35,
    rating=4.5,
    brand="Dell",
    **overrides,
):
    obj = {
        "processor": "Demo CPU",
        "ram_gb": ram_gb,
        "storage_gb": storage_gb,
        "gpu": "Demo GPU",
        "display_label": "14\" FHD+ IPS",
        "display_size_in": 14.0,
        "refresh_hz": 120,
        "battery_hours": battery_hours,
        "weight_kg": weight_kg,
        "is_oled_or_wide_gamut": True,
        "is_quiet": True,
        "is_upgradeable": True,
    }
    eval_scores = {
        "cpu_score": cpu_score,
        "gpu_score": gpu_score,
        "display_score": display_score,
        "portability_score": portability_score,
    }
    states = {}
    for k, v in list(obj.items()) + list(eval_scores.items()):
        states[k] = "missing" if v is None else "present"

    raw = {
        "id": pid,
        "category": "laptops",
        "brand": brand,
        "model": pid,
        "full_name": f"{brand} {pid}",
        "price": price,
        "rating": rating,
        "review_count": 40,
        "image": "/static/images/cat-laptops.jpg",
        "purchase_url": "https://example.com/demo",
        "description": f"Synthetic test model {pid}",
        "highlights": ["Synthetic benchmark specimen"],
        "is_demo": True,
        "data_origin": "demo",
        "lifecycle_status": "unknown",
        "reference_price_type": "demo_reference",
        "reference_price_origin": "demo",
        "reference_price_verification": "unverified",
        "capabilities": {},
        "objective_specs": obj,
        "spec_field_states": states,
        "evaluations": {
            "scoring_version": "legacy_demo_v1",
            "evaluation_origin": "demo_editorial",
            "verification_status": "unverified",
            "is_independent_benchmark": False,
            "evaluated_at": None,
            "scores": eval_scores,
            "metrics": {
                k: {
                    "value": v,
                    "status": "missing" if v is None else "present",
                    "scale": "/10",
                    "scale_max": 10.0,
                    "scoring_version": "legacy_demo_v1",
                    "evaluation_origin": "demo_editorial",
                    "verification_status": "unverified",
                    "evaluated_at": None,
                }
                for k, v in eval_scores.items()
            },
        },
        "trust": {
            "data_origin": "demo",
            "lifecycle_status": "unknown",
            "spec_verification": "unverified",
        },
    }
    for k, v in overrides.items():
        if k in raw:
            raw[k] = v
        elif k in obj:
            obj[k] = v
            states[k] = "missing" if v is None else "present"
        elif k in eval_scores:
            eval_scores[k] = v
            states[k] = "missing" if v is None else "present"
            raw["evaluations"]["metrics"][k]["value"] = v
            raw["evaluations"]["metrics"][k]["status"] = "missing" if v is None else "present"
    return serialize_product(raw)


class Step2CRecSysTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_adaptive_budget_tolerance_tier_points_and_monotonicity(self):
        # Proposed low-budget piecewise anchors + ~5% proportional tiers above Rs. 2,000
        self.assertEqual(compute_budget_tolerance(400), 100)
        self.assertEqual(compute_budget_tolerance(500), 100)
        self.assertEqual(compute_budget_tolerance(750), 175)
        self.assertEqual(compute_budget_tolerance(1000), 250)
        self.assertEqual(compute_budget_tolerance(1500), 175)
        self.assertEqual(compute_budget_tolerance(2000), 100)
        self.assertEqual(compute_budget_tolerance(10000), 500)
        self.assertEqual(compute_budget_tolerance(30000), 1500)
        self.assertEqual(compute_budget_tolerance(70000), 3500)
        self.assertEqual(compute_budget_tolerance(150000), 7500)

        # Strict mode always yields exact 0 tolerance
        for tier in (400, 500, 750, 1000, 1500, 2000, 10000, 30000, 70000, 150000):
            self.assertEqual(compute_budget_tolerance(tier, strict=True), 0)

        # Smooth interpolation check: total permitted price strictly/monotonically non-decreasing everywhere
        prev_ceiling = 0
        for budget in range(1, 5001):
            tol = compute_budget_tolerance(budget, strict=False)
            ceiling = budget + tol
            self.assertGreaterEqual(
                ceiling,
                prev_ceiling,
                f"Permitted purchase price inverted at budget={budget} (ceiling={ceiling} < prev={prev_ceiling})",
            )
            prev_ceiling = ceiling

        high_grid = [5000, 10000, 15000, 30000, 50000, 70000, 100000, 185000, 250000]
        for cat in ("laptops", "smartphones", "mice", "microphones"):
            prev_hi = 0
            for budget in high_grid:
                ceiling = budget + compute_budget_tolerance(budget, category_id=cat, strict=False)
                self.assertGreater(ceiling, prev_hi)
                prev_hi = ceiling

    def test_70k_laptop_flexible_vs_strict_and_tradeoff_discipline(self):
        lap_within = _make_laptop(
            "lap-68k-solid", price=68000, cpu_score=7.6, gpu_score=4.5,
            display_score=7.8, battery_hours=8.0, portability_score=7.8, ram_gb=16,
        )
        lap_73k_much_better = _make_laptop(
            "lap-73k-pro", price=73000, cpu_score=9.5, gpu_score=8.8,
            display_score=9.5, battery_hours=14.0, portability_score=9.2, ram_gb=32,
        )
        lap_73k_same = _make_laptop(
            "lap-73k-similar", price=73000, cpu_score=7.7, gpu_score=4.6,
            display_score=7.9, battery_hours=8.2, portability_score=7.9, ram_gb=16,
        )
        lap_75k_too_high = _make_laptop(
            "lap-75k-over", price=75000, cpu_score=9.8, gpu_score=9.5,
            display_score=9.8, battery_hours=15.0, ram_gb=32,
        )

        # 1. Flexible mode (default): permitted up to 73,500; vastly better 73k justifies stretch
        res_flex_pro = recommend_products(
            "laptops",
            {"usage": "programming", "budget": "70000"},
            {"budget": False},
            candidate_products=[lap_within, lap_73k_much_better, lap_75k_too_high],
        )
        ids = [r["id"] for r in res_flex_pro["recommendations"]]
        self.assertEqual(ids, ["lap-73k-pro", "lap-68k-solid"])
        self.assertNotIn("lap-75k-over", ids)
        # No alarmist rupee over-budget warning badges in reasons or compromise notes
        for rec in res_flex_pro["recommendations"]:
            combined_copy = " ".join(rec["reasons"] + ([rec["compromise_note"]] if rec["compromise_note"] else []))
            self.assertNotIn("above your budget", combined_copy.lower())
            self.assertNotIn("over budget", combined_copy.lower())

        # 2. Flexible mode with NO real benefit: within-budget 68k strictly beats 73k similar item
        res_flex_similar = recommend_products(
            "laptops",
            {"usage": "programming", "budget": "70000"},
            {"budget": False},
            candidate_products=[lap_within, lap_73k_same],
        )
        self.assertEqual(
            [r["id"] for r in res_flex_similar["recommendations"]],
            ["lap-68k-solid", "lap-73k-similar"],
        )

        # 3. Strict ceiling: zero tolerance excludes both 73k models completely
        res_strict = recommend_products(
            "laptops",
            {"usage": "programming", "budget": "70000"},
            {"budget": True},
            candidate_products=[lap_within, lap_73k_much_better],
        )
        self.assertEqual([r["id"] for r in res_strict["recommendations"]], ["lap-68k-solid"])

    def test_500_accessory_budget_flexibility_and_no_higher_price_reward(self):
        # Rs. 500 flexible budget allows Rs. 580 item (<= 600), strict rejects it
        mic_490 = serialize_product({
            "id": "mic-490", "category": "microphones", "brand": "TestBrand", "model": "490",
            "full_name": "Test Mic 490", "price": 490, "rating": 4.4, "review_count": 20,
            "image": "", "purchase_url": "", "description": "Budget mic", "highlights": ["Clear voice"],
            "is_demo": True, "capabilities": {"supports_usb": True, "supports_xlr": False},
            "objective_specs": {"supports_usb": True, "supports_xlr": False, "capsule_type": "Dynamic", "connection_type": "USB"},
            "spec_field_states": {"supports_usb": "present", "supports_xlr": "present"},
            "evaluations": {"scores": {"voice_clarity_score": 8.4, "noise_rejection_score": 8.4, "build_score": 8.2, "ease_of_use_score": 8.8}, "metrics": {}},
        })
        mic_580_equal = deepcopy(mic_490)
        mic_580_equal["id"] = "mic-580-eq"
        mic_580_equal["price"] = 580

        mic_420_equal = deepcopy(mic_490)
        mic_420_equal["id"] = "mic-420-eq"
        mic_420_equal["price"] = 420

        res_500_flex = recommend_products(
            "microphones",
            {"usage": "podcast", "budget": 500, "connection": "usb"},
            {"budget": False, "connection": True},
            candidate_products=[mic_580_equal, mic_490, mic_420_equal],
        )
        # Cheaper within-budget beats pricier within-budget AND beats stretched 580
        self.assertEqual(
            [r["id"] for r in res_500_flex["recommendations"]],
            ["mic-420-eq", "mic-490", "mic-580-eq"],
        )

        res_500_strict = recommend_products(
            "microphones",
            {"usage": "podcast", "budget": 500, "connection": "usb"},
            {"budget": True, "connection": True},
            candidate_products=[mic_580_equal, mic_490],
        )
        self.assertEqual([r["id"] for r in res_500_strict["recommendations"]], ["mic-490"])

    def test_verified_retailer_price_radar_vs_unverified_and_missing_price(self):
        # Product with high demo reference price (74,990) and FRESH VERIFIED available listing at 68,500
        lap_verified = _make_laptop("lap-verified-deal", price=74990, cpu_score=8.8)
        lap_verified["price_radar"] = {
            "exact_variant_matched": True,
            "is_quarantined": False,
            "offers": [
                {
                    "retailer": "Croma",
                    "price": 68500,
                    "is_demo": False,
                    "data_origin": "external",
                    "offer_verification": "verified",
                    "is_available": True,
                    "availability": "In Stock",
                    "last_verified": "2026-12-03",
                }
            ],
        }
        resolved = resolve_effective_price(lap_verified, as_of_date="2026-12-04")
        self.assertTrue(resolved["is_verified_offer"])
        self.assertEqual(resolved["effective_price"], 68500.0)
        self.assertEqual(resolved["last_verified"], "2026-12-03")

        # Previously verified but STALE or timestamp-expired offers must NOT count as current verified pricing
        lap_stale_flag = _make_laptop("lap-stale-flag", price=74990, cpu_score=8.8)
        lap_stale_flag["price_radar"] = {
            "exact_variant_matched": True,
            "is_quarantined": False,
            "offers": [
                {
                    "retailer": "Amazon India",
                    "price": 66000,
                    "is_demo": False,
                    "data_origin": "external",
                    "offer_verification": "stale",
                    "is_available": True,
                    "last_verified": "2026-10-12",
                }
            ],
        }
        resolved_stale = resolve_effective_price(lap_stale_flag, as_of_date="2026-12-04")
        self.assertFalse(resolved_stale["is_verified_offer"])
        self.assertTrue(resolved_stale["is_stale_fallback"])
        self.assertEqual(resolved_stale["effective_price"], 74990.0)
        self.assertEqual(resolved_stale["last_verified"], "2026-10-12")
        self.assertEqual(resolved_stale["stale_offer_summary"]["retailer"], "Amazon India")
        self.assertIn("stale", resolved_stale["disclosure"].lower())

        lap_expired_ts = _make_laptop("lap-expired-ts", price=74990, cpu_score=8.8)
        lap_expired_ts["price_radar"] = {
            "exact_variant_matched": True,
            "is_quarantined": False,
            "offers": [
                {
                    "retailer": "Reliance Digital",
                    "price": 65000,
                    "is_demo": False,
                    "data_origin": "external",
                    "offer_verification": "verified",
                    "is_available": True,
                    "last_verified": "2026-11-01",  # > 7 days old relative to 2026-12-04
                }
            ],
        }
        resolved_expired = resolve_effective_price(lap_expired_ts, as_of_date="2026-12-04")
        self.assertFalse(resolved_expired["is_verified_offer"])
        self.assertTrue(resolved_expired["is_stale_fallback"])
        self.assertEqual(resolved_expired["stale_offer_summary"]["offer_verification"], "stale_expired")
        self.assertEqual(resolved_expired["effective_price"], 74990.0)

        # Unverified or unavailable offers MUST NOT override reference price
        lap_unverified = _make_laptop("lap-unverified-deal", price=74990, cpu_score=8.8)
        lap_unverified["price_radar"] = {
            "exact_variant_matched": True,
            "is_quarantined": False,
            "offers": [
                {"retailer": "DemoStore", "price": 62000, "is_demo": True, "offer_verification": "unverified", "is_available": True, "last_verified": "2026-12-03"},
                {"retailer": "OOSStore", "price": 64000, "is_demo": False, "offer_verification": "verified", "is_available": False, "last_verified": "2026-12-03"},
            ],
        }
        resolved_unv = resolve_effective_price(lap_unverified, as_of_date="2026-12-04")
        self.assertFalse(resolved_unv["is_verified_offer"])
        self.assertEqual(resolved_unv["effective_price"], 74990.0)

        # Missing/unknown price never coerces to 0 and cannot pass strict budget filter
        lap_no_price = _make_laptop("lap-missing-price", price=None, cpu_score=9.5)
        self.assertFalse(resolve_effective_price(lap_no_price)["has_price"])
        self.assertIsNone(resolve_effective_price(lap_no_price)["effective_price"])

        res = recommend_products(
            "laptops",
            {"usage": "programming", "budget": "70000"},
            {"budget": True},
            as_of_date="2026-12-04",
            candidate_products=[lap_verified, lap_stale_flag, lap_expired_ts, lap_unverified, lap_no_price],
        )
        self.assertEqual([r["id"] for r in res["recommendations"]], ["lap-verified-deal"])
        self.assertIn("2026-12-03", res["recommendations"][0]["reasons"][0])

    def test_missing_prior_policy_blocks_low_utility_omission_manipulation(self):
        from backend.engine.utility_model import compute_dynamic_weights, score_candidate, UtilityScoringConfig

        # Candidate with legitimate 0.0 IBIS and candidate with open-back 1.0 ANC (0.10 utility)
        cam_zero_ibis = next(c for c in CANONICAL_PRODUCTS if (c["objective_specs"].get("ibis_stops") or 0) == 0 and c["category"] == "cameras")
        cam_honest = serialize_product(cam_zero_ibis)
        cam_omitted = deepcopy(cam_honest)
        cam_omitted["objective_specs"]["ibis_stops"] = None
        cam_omitted["specs"]["ibis_stops"] = None
        cam_omitted["spec_field_states"]["ibis_stops"] = "missing"
        w_cam = compute_dynamic_weights("cameras", {"usage": "stills"})

        hp_low_anc = serialize_product(get_product_by_id("hp-senn-hd600"))
        hp_omitted = deepcopy(hp_low_anc)
        hp_omitted["evaluations"]["scores"]["anc_score"] = None
        hp_omitted["specs"]["anc_score"] = None
        hp_omitted["spec_field_states"]["anc_score"] = "missing"
        w_hp = compute_dynamic_weights("headphones", {"usage": "music", "anc_need": "moderate"})

        no_tr = {"value_bonus_pts": 0.0, "stretch_penalty_pts": 0.0}
        # Confirm prior=0.20 WOULD allow score inflation by omitting weak known specs
        cfg_old = UtilityScoringConfig(missing_prior_utility=0.20, missing_uncertainty_penalty=0.0)
        self.assertGreater(
            score_candidate(cam_omitted, "cameras", {"usage": "stills"}, w_cam, set(), no_tr, cfg_old)["internal_rank_score"],
            score_candidate(cam_honest, "cameras", {"usage": "stills"}, w_cam, set(), no_tr, cfg_old)["internal_rank_score"],
        )

        # Conservative Step 2C v2 policy (prior=0.0, uncertainty_penalty=0.05) guarantees omitting ANY low feature strictly hurts or cannot gain
        cam_score_honest = score_candidate(cam_honest, "cameras", {"usage": "stills"}, w_cam, set(), no_tr)["internal_rank_score"]
        cam_score_omit = score_candidate(cam_omitted, "cameras", {"usage": "stills"}, w_cam, set(), no_tr)["internal_rank_score"]
        hp_score_honest = score_candidate(hp_low_anc, "headphones", {"usage": "music", "anc_need": "moderate"}, w_hp, set(), no_tr)["internal_rank_score"]
        hp_score_omit = score_candidate(hp_omitted, "headphones", {"usage": "music", "anc_need": "moderate"}, w_hp, set(), no_tr)["internal_rank_score"]
        self.assertLess(cam_score_omit, cam_score_honest)
        self.assertLess(hp_score_omit, hp_score_honest)

    def test_preview_cannot_silently_override_strict_budget_or_mutate_constraints(self):
        # 1. Impossible strict combo with valid <= 80k alternatives:
        # Preview respects strict 80k cap cleanly while blocking over-budget models
        r_preview = self.client.post("/api/recommend", json={
            "category_id": "laptops",
            "answers": {"usage": "programming", "budget": "under_80k", "ram": "32"},
            "mandatory_flags": {"budget": True, "ram": True},
            "include_relaxed_alternatives": True,
        })
        self.assertEqual(r_preview.status_code, 200)
        d_prev = r_preview.get_json()
        self.assertTrue(d_prev["fallback"]["triggered"])
        self.assertEqual(d_prev["matched_count"], 0)
        self.assertEqual(d_prev["recommendations"], [])
        self.assertTrue(d_prev["fallback"]["preview_only"])
        self.assertEqual(d_prev["fallback"]["relaxed_constraints"], [])
        self.assertTrue(d_prev["fallback"]["strict_budget_enforced_in_preview"])
        self.assertTrue(d_prev["profile"]["budget_strict"])
        self.assertGreater(d_prev["fallback"]["budget_excluded_near_match_count"], 0)
        for nm in d_prev["fallback"]["relaxed_alternatives"]:
            self.assertLessEqual(nm["price"], 80000)

        # 2. Strict impossible budget with zero within-budget items: preview stays empty
        res_zero_budget = recommend_products(
            "laptops",
            {"usage": "programming", "budget": 10000},
            {"budget": True},
            include_relaxed_alternatives=True,
        )
        self.assertTrue(res_zero_budget["fallback"]["triggered"])
        self.assertEqual(res_zero_budget["fallback"]["relaxed_alternatives"], [])
        self.assertEqual(res_zero_budget["fallback"]["near_match_count"], 0)
        self.assertEqual(res_zero_budget["fallback"]["budget_excluded_near_match_count"], 12)

    def test_headphones_wireless_microphone_and_speaker_capabilities(self):
        # 1. Commute wireless vs wired: zero artificial battery_hours=99; wireless dominates; strict wireless rejects wired
        res_commute = recommend_products(
            "headphones",
            {"usage": "commute", "budget": "no_limit", "anc_need": "strong"},
            {"budget": False},
        )
        top4_commute = [r["id"] for r in res_commute["recommendations"][:4]]
        for wired_id in ("hp-ath-m50x", "hp-beyer-dt770", "hp-senn-hd600"):
            self.assertNotIn(wired_id, top4_commute)

        res_strict_wireless = recommend_products(
            "headphones",
            {"usage": "commute", "connectivity": "wireless"},
            {"budget": False, "connectivity": True},
        )
        for rec in res_strict_wireless["recommendations"]:
            self.assertTrue(rec["capabilities"]["is_wireless"])

        # 2. Microphone required excludes passive no-mic AND synthetic unknown has_microphone=None headphones
        hp_unknown_mic = serialize_product({
            "id": "hp-unknown-mic", "category": "headphones", "brand": "TestAudio", "model": "UnknownMic",
            "full_name": "TestAudio UnknownMic", "price": 15000, "rating": 4.9, "review_count": 10,
            "image": "", "purchase_url": "", "description": "Unconfirmed mic", "highlights": ["Test"],
            "is_demo": True,
            "capabilities": {"is_wireless": True, "is_wired": False, "is_battery_powered": True, "has_microphone": None},
            "objective_specs": {"is_wireless": True, "is_wired": False, "battery_hours": 40, "form_factor": "Over-Ear", "sound_profile": "Balanced"},
            "spec_field_states": {"has_microphone": "missing", "mic_score": "missing", "battery_hours": "present"},
            "evaluations": {"scores": {"sound_score": 9.8, "anc_score": 9.8, "comfort_score": 9.8, "mic_score": None}, "metrics": {}},
        })
        pool_hp = list(CANONICAL_PRODUCTS)
        hp_pool = [serialize_product(p) for p in pool_hp if p["category"] == "headphones"] + [hp_unknown_mic]
        res_calls = recommend_products(
            "headphones",
            {"usage": "calls", "budget": "no_limit"},
            {"budget": False},
            candidate_products=hp_pool,
        )
        call_ids = {r["id"] for r in res_calls["recommendations"]}
        self.assertNotIn("hp-unknown-mic", call_ids)
        self.assertNotIn("hp-ath-m50x", call_ids)
        self.assertNotIn("hp-beyer-dt770", call_ids)
        self.assertNotIn("hp-senn-hd600", call_ids)

        # 3. Portable speakers exclude AC-powered stationary models AND unknown battery status
        spk_unknown_bat = serialize_product({
            "id": "spk-unknown-bat", "category": "speakers", "brand": "TestAudio", "model": "UnknownBat",
            "full_name": "TestAudio UnknownBat", "price": 14000, "rating": 4.8, "review_count": 5,
            "image": "", "purchase_url": "", "description": "Unconfirmed battery", "highlights": ["Test"],
            "is_demo": True,
            "capabilities": {"is_battery_powered": None, "power_source": "unknown"},
            "objective_specs": {"watts_rms": 100, "battery_hours": None, "speaker_type": "Unknown"},
            "spec_field_states": {"is_battery_powered": "missing", "battery_hours": "missing"},
            "evaluations": {"scores": {"clarity_score": 9.9, "bass_score": 9.9, "portability_score": 9.9}, "metrics": {}},
        })
        spk_pool = [serialize_product(p) for p in pool_hp if p["category"] == "speakers"] + [spk_unknown_bat]
        res_port = recommend_products(
            "speakers",
            {"usage": "portable", "budget": "no_limit"},
            {"budget": False},
            candidate_products=spk_pool,
        )
        port_ids = [r["id"] for r in res_port["recommendations"]]
        self.assertEqual(set(port_ids), {"spk-jbl-charge5", "spk-bose-soundlink-flex", "spk-jbl-flip6"})
        self.assertNotIn("spk-unknown-bat", port_ids)
        self.assertNotIn("spk-sonos-era300", port_ids)

    def test_sparse_missing_data_never_outscores_complete_records_and_genuine_zeros(self):
        # Product with almost all specs missing except one 9.9 score must rank below balanced complete product
        lap_complete = _make_laptop(
            "lap-complete-mid", price=80000, cpu_score=8.3, gpu_score=7.0,
            display_score=8.4, battery_hours=11.0, portability_score=8.4, ram_gb=16, storage_gb=512,
        )
        lap_sparse = _make_laptop(
            "lap-sparse-gaming", price=80000, cpu_score=9.9, gpu_score=None,
            display_score=None, battery_hours=None, portability_score=None, ram_gb=None, storage_gb=None,
        )
        res = recommend_products(
            "laptops",
            {"usage": "programming", "budget": "100000"},
            {"budget": False},
            candidate_products=[lap_sparse, lap_complete],
        )
        self.assertEqual([r["id"] for r in res["recommendations"]], ["lap-complete-mid", "lap-sparse-gaming"])
        complete_rec, sparse_rec = res["recommendations"]
        self.assertEqual(complete_rec["evidence_coverage"], 1.0)
        self.assertLess(sparse_rec["evidence_coverage"], 0.4)

        # Genuine 0 stays valid known_unsupported / 0.0 utility rather than missing
        mon_zero_pd = serialize_product({
            "id": "mon-no-pd", "category": "monitors", "brand": "Dell", "model": "NoPD",
            "full_name": "Dell NoPD", "price": 30000, "rating": 4.4, "review_count": 10,
            "image": "", "purchase_url": "", "description": "Monitor without USB-C PD", "highlights": ["Sharp 4K"],
            "is_demo": True,
            "capabilities": {"supports_usbc_power_delivery": False},
            "objective_specs": {"size_in": 27, "panel_type": "IPS", "resolution_label": "4K", "refresh_hz": 60, "color_gamut_pct": 95, "brightness_nits": 400, "usbc_pd_watts": 0},
            "spec_field_states": {"usbc_pd_watts": "present", "refresh_hz": "present", "color_gamut_pct": "present", "brightness_nits": "present"},
            "evaluations": {"scores": {"sharpness_score": 8.8, "ergonomics_score": 8.5}, "metrics": {}},
        })
        st_pd, util_pd = compute_feature_utility("usbc_pd_watts", mon_zero_pd, "monitors", {"usage": "coding", "usbc_need": "yes"})
        self.assertEqual(st_pd, "known_unsupported")
        self.assertEqual(util_pd, 0.0)

        res_mon = recommend_products(
            "monitors",
            {"usage": "coding", "usbc_need": "yes"},
            {"budget": False, "usbc_need": False},
            candidate_products=[mon_zero_pd],
        )
        # Confirmed unsupported counts in known denominator (coverage stays 1.0, utility for usbc_pd_watts is 0.0)
        self.assertEqual(res_mon["recommendations"][0]["evidence_coverage"], 1.0)

    def test_diminishing_returns_ram_basic_vs_engineering_and_outlier_invariance(self):
        # Basic college usage: light 16 GB laptop beats heavier expensive 32 GB laptop cleanly
        lap_16_light = _make_laptop(
            "lap-college-16", price=75000, ram_gb=16, cpu_score=8.3, gpu_score=4.5,
            display_score=8.5, battery_hours=13.5, portability_score=9.4, weight_kg=1.15,
        )
        lap_32_heavy = _make_laptop(
            "lap-workstation-32", price=84000, ram_gb=32, cpu_score=8.5, gpu_score=6.0,
            display_score=8.4, battery_hours=6.5, portability_score=6.0, weight_kg=2.3,
        )
        res_college = recommend_products(
            "laptops",
            {"usage": "college", "budget": "90000"},
            {"budget": False},
            candidate_products=[lap_32_heavy, lap_16_light],
        )
        self.assertEqual(res_college["recommendations"][0]["id"], "lap-college-16")

        # Verify marginal gain of 32 vs 16 RAM is small for college vs large for programming
        _, u16_basic = compute_feature_utility("ram_gb", lap_16_light, "laptops", {"usage": "college"})
        _, u32_basic = compute_feature_utility("ram_gb", lap_32_heavy, "laptops", {"usage": "college"})
        _, u16_eng = compute_feature_utility("ram_gb", lap_16_light, "laptops", {"usage": "programming"})
        _, u32_eng = compute_feature_utility("ram_gb", lap_32_heavy, "laptops", {"usage": "programming"})
        self.assertGreater((u32_eng - u16_eng), (u32_basic - u16_basic) * 2.5)

        # Unrelated extreme outlier must NOT alter scores of qualified candidates
        lap_outlier = _make_laptop(
            "lap-extreme-outlier", price=499990, ram_gb=128, storage_gb=8192,
            battery_hours=60.0, refresh_hz=360, cpu_score=10.0, gpu_score=10.0,
        )
        res_clean = recommend_products(
            "laptops",
            {"usage": "college", "budget": "90000"},
            {"budget": False},
            candidate_products=[lap_16_light, lap_32_heavy],
        )
        res_with_outlier = recommend_products(
            "laptops",
            {"usage": "college", "budget": "90000"},
            {"budget": False},
            candidate_products=[lap_16_light, lap_32_heavy, lap_outlier],
        )
        self.assertEqual(
            [(r["id"], r["internal_rank_score"], r["evidence_coverage"]) for r in res_clean["recommendations"]],
            [(r["id"], r["internal_rank_score"], r["evidence_coverage"]) for r in res_with_outlier["recommendations"]],
        )

    def test_empty_pool_all_missing_zero_division_safety_and_determinism(self):
        # Empty candidate pool
        res_empty = recommend_products("laptops", {"usage": "programming"}, candidate_products=[])
        self.assertTrue(res_empty["fallback"]["triggered"])
        self.assertEqual(res_empty["recommendations"], [])

        # All-missing feature candidate (0 known features -> finite 0.0 scores, no NaN/Inf/ZeroDivError)
        lap_blank = _make_laptop(
            "lap-all-missing", price=55000, ram_gb=None, storage_gb=None,
            cpu_score=None, gpu_score=None, display_score=None, battery_hours=None, portability_score=None,
        )
        res_blank = recommend_products(
            "laptops",
            {"usage": "programming", "budget": "60000"},
            {"budget": False},
            candidate_products=[lap_blank],
        )
        rec = res_blank["recommendations"][0]
        self.assertEqual(rec["known_suitability"], 0.0)
        self.assertEqual(rec["evidence_coverage"], 0.0)
        self.assertEqual(rec["suitability_score"], 0.0)
        self.assertTrue(math.isfinite(rec["internal_rank_score"]))

        # Determinism & explanation guard across all 12 categories (no ungrounded claims or jargon)
        forbidden_explanation_claims = (
            "cosine",
            "vector",
            "min-max",
            "scikit",
            "for heavy daily use",
            "sustained cooling",
            "relies on lens ois",
            "high peak brightness handles sunny rooms well",
        )
        for cid, cat in CATEGORIES.items():
            usage = cat["questionnaire"][0]["options"][0]["id"]
            r1 = recommend_products(cid, {"usage": usage}, {"budget": False})
            r2 = recommend_products(cid, {"usage": usage}, {"budget": False})
            self.assertEqual(r1["methodology"]["algorithm_version"], ALGORITHM_VERSION)
            self.assertEqual([x["id"] for x in r1["recommendations"]], [x["id"] for x in r2["recommendations"]])
            for item in r1["recommendations"]:
                self.assertGreaterEqual(len(item["reasons"]), 1)
                self.assertLessEqual(len(item["reasons"]), 3)
                joined = " ".join(item["reasons"] + ([item["compromise_note"]] if item["compromise_note"] else [])).lower()
                for forbidden in forbidden_explanation_claims:
                    self.assertNotIn(forbidden, joined)

    def test_ui_removes_percentage_match_indicators_and_gates_relaxed_preview(self):
        for asset in ("/static/js/pages/results.js", "/static/css/styles.css", "/static/js/pages/profile.js"):
            resp = self.client.get(asset)
            body = resp.get_data(as_text=True)
            resp.close()
            self.assertNotIn("score-pill", body)
            self.assertNotIn("Match Score", body)
            self.assertNotIn("Match percentages", body)
            self.assertNotIn("match_score", body)

        # HTTP /api/recommend keeps fallback unrelaxed unless explicitly requested
        r_strict = self.client.post("/api/recommend", json={
            "category_id": "laptops",
            "answers": {"usage": "programming", "budget": "under_80k", "ram": "32"},
            "mandatory_flags": {"budget": True, "ram": True},
        })
        self.assertEqual(r_strict.status_code, 200)
        data_strict = r_strict.get_json()
        self.assertTrue(data_strict["fallback"]["triggered"])
        self.assertEqual(data_strict["fallback"]["relaxed_alternatives"], [])
        self.assertTrue(data_strict["fallback"]["requires_explicit_approval"])

        r_approved = self.client.post("/api/recommend", json={
            "category_id": "laptops",
            "answers": {"usage": "programming", "budget": "under_80k", "ram": "32"},
            "mandatory_flags": {"budget": True, "ram": True},
            "include_relaxed_alternatives": True,
        })
        self.assertEqual(r_approved.status_code, 200)
        self.assertGreater(len(r_approved.get_json()["fallback"]["relaxed_alternatives"]), 0)


if __name__ == "__main__":
    unittest.main()
