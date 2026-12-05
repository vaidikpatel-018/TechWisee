import unittest
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app
from backend.categories.registry import CATEGORIES
from backend.data.catalog import DATA_SOURCE, PRODUCTS, get_product_by_id, get_products_by_category
from backend.data.price_history import DEMO_PRICE_HISTORY, QUARANTINED_PRICE_HISTORY
from backend.data.price_radar import DEMO_PRICE_RADAR, QUARANTINED_PRICE_RADAR
from backend.engine.recommender import recommend_products
from backend.engine.comparator import compare_products
from backend.engine.price_timing import predict_best_time_to_buy
from backend.engine.price_radar import get_price_radar_for_product, list_price_radar_highlights
from backend.engine.search import search_catalog
from backend.engine.discoveries import get_todays_discoveries


class TechWiseeEngineTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_all_12_categories_have_at_least_10_products(self):
        self.assertEqual(len(CATEGORIES), 12)
        for cat_id in CATEGORIES:
            items = get_products_by_category(cat_id)
            self.assertGreaterEqual(len(items), 10, f"{cat_id} has fewer than 10 items")

    def test_strict_budget_never_violated(self):
        res = recommend_products(
            "laptops",
            {"usage": "gaming", "budget": "under_80k", "priority": "performance"},
            {"budget": True},
        )
        self.assertFalse(res["fallback"]["triggered"])
        self.assertGreater(len(res["recommendations"]), 0)
        for item in res["recommendations"]:
            self.assertLessEqual(item["price"], 80000)

    def test_zero_match_triggers_structured_fallback(self):
        # Impossible combo: under ₹80,000 AND mandatory 32GB RAM
        res = recommend_products(
            "laptops",
            {"usage": "programming", "budget": "under_80k", "ram": "32"},
            {"budget": True, "ram": True},
        )
        self.assertTrue(res["fallback"]["triggered"])
        self.assertEqual(len(res["recommendations"]), 0)
        self.assertGreater(len(res["fallback"]["diagnostics"]), 0)
        # Step 2C: Strict constraints never auto-relax without explicit user approval
        self.assertTrue(res["fallback"]["requires_explicit_approval"])
        self.assertEqual(res["fallback"]["relaxed_alternatives"], [])
        self.assertGreater(res["fallback"]["near_match_count"], 0)

        res_approved = recommend_products(
            "laptops",
            {"usage": "programming", "budget": "under_80k", "ram": "32"},
            {"budget": True, "ram": True},
            include_relaxed_alternatives=True,
        )
        self.assertGreater(len(res_approved["fallback"]["relaxed_alternatives"]), 0)

    def test_recommendation_all_categories(self):
        for cat_id, cat in CATEGORIES.items():
            usage_opt = cat["questionnaire"][0]["options"][0]["id"]
            res = recommend_products(cat_id, {"usage": usage_opt}, {"budget": True})
            self.assertFalse(res["fallback"]["triggered"], f"Fallback unexpected for {cat_id}")
            self.assertGreaterEqual(len(res["recommendations"]), 5, f"Too few recs for {cat_id}")

    def test_comparison_same_category(self):
        comp = compare_products("lap-air-m3-13", "lap-zenbook-14", {"priority": "portability"})
        self.assertIn("rows", comp)
        self.assertIn("verdict", comp)
        self.assertGreaterEqual(len(comp["rows"]), 7)

    def test_api_endpoints(self):
        r1 = self.client.get("/api/categories")
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.get_json()["total"], 12)

        r2 = self.client.post("/api/recommend", json={
            "category_id": "smartphones",
            "answers": {"usage": "photography", "budget": "70k_115k"},
            "mandatory_flags": {"budget": True},
        })
        self.assertEqual(r2.status_code, 200)
        self.assertGreater(len(r2.get_json()["recommendations"]), 0)
        self.assertIn("₹", r2.get_json()["recommendations"][0]["reasons"][0])

        r3 = self.client.post("/api/compare", json={
            "product_a_id": "ph-iphone-16-pro",
            "product_b_id": "ph-pixel-9-pro",
            "answers": {"usage": "photography"},
        })
        self.assertEqual(r3.status_code, 200)
        self.assertIn("headline", r3.get_json()["verdict"])

    def test_frontend_and_static_assets_served(self):
        for path in [
            "/",
            "/static/css/styles.css",
            "/static/js/app.js",
            "/static/js/api.js",
            "/static/js/state.js",
            "/static/js/icons.js",
            "/static/js/pages/landing.js",
            "/static/js/pages/categories.js",
            "/static/js/pages/find_match.js",
            "/static/js/pages/questionnaire.js",
            "/static/js/pages/profile.js",
            "/static/js/pages/results.js",
            "/static/js/pages/compare.js",
            "/static/js/pages/search.js",
            "/static/js/pages/setup.js",
            "/static/js/components/product_modal.js",
            "/static/images/hero-showcase.jpg",
            "/static/images/cat-laptops.jpg",
            "/static/images/cat-smartphones.jpg",
            "/static/images/cat-televisions.jpg",
            "/static/images/cat-monitors.jpg",
            "/static/images/cat-cameras.jpg",
            "/static/images/cat-headphones.jpg",
            "/static/images/cat-microphones.jpg",
            "/static/images/cat-keyboards.jpg",
            "/static/images/cat-mice.jpg",
            "/static/images/cat-speakers.svg",
            "/static/images/cat-tablets.svg",
            "/static/images/cat-gaming.svg",
            "/static/images/placeholder-product.svg",
        ]:
            resp = self.client.get(path)
            status = resp.status_code
            resp.close()
            self.assertEqual(status, 200, f"Failed serving {path}")

        r_home = self.client.get("/")
        html = r_home.get_data(as_text=True)
        self.assertIn("TechWisee", html)
        self.assertNotIn("Price Radar", html)
        self.assertEqual(self.client.get("/static/js/pages/price_radar.js").status_code, 404)

        r_health = self.client.get("/api/health")
        self.assertEqual(r_health.status_code, 200)
        self.assertEqual(r_health.get_json()["platform"], "TechWisee")

    def test_best_time_to_buy_with_and_without_history(self):
        # Product WITH demo history
        lap = get_product_by_id("lap-air-m3-13")
        pred_hist = predict_best_time_to_buy(lap)
        self.assertTrue(pred_hist["has_sufficient_history"])
        self.assertEqual(pred_hist["prediction_scope"], "product_history")
        self.assertIn(pred_hist["suggested_action"], ("BUY NOW", "WAIT", "MONITOR"))
        self.assertIn(pred_hist["confidence"], ("High", "Medium"))

        # Product WITHOUT demo history -> honest insufficient history message
        kb = get_product_by_id("kb-keychron-q1-max")
        pred_none = predict_best_time_to_buy(kb)
        self.assertFalse(pred_none["has_sufficient_history"])
        self.assertEqual(pred_none["prediction_scope"], "seasonal_only")
        self.assertEqual(pred_none["status_message"], "Not enough price history to predict yet.")
        self.assertEqual(pred_none["confidence"], "Low")

        # Dedicated endpoint and product detail payload
        r_detail = self.client.get("/api/products/lap-zenbook-14")
        self.assertEqual(r_detail.status_code, 200)
        self.assertIn("best_time_to_buy", r_detail.get_json())

        r_timing = self.client.get("/api/products/kb-keychron-q1-max/best-time-to-buy")
        self.assertEqual(r_timing.status_code, 200)
        self.assertEqual(
            r_timing.get_json()["best_time_to_buy"]["status_message"],
            "Not enough price history to predict yet.",
        )

    def test_product_search_query_and_specs(self):
        r_brand = self.client.get("/api/products?q=Sony")
        self.assertEqual(r_brand.status_code, 200)
        self.assertGreater(r_brand.get_json()["total"], 0)

        r_spec = self.client.get("/api/products?q=RTX%204070")
        self.assertEqual(r_spec.status_code, 200)
        names = [p["full_name"] for p in r_spec.get_json()["products"]]
        self.assertTrue(any("Zephyrus" in n or "Legion" in n or "XPS" in n for n in names))

    def test_personas_and_soft_preferences_across_categories(self):
        from backend.engine.profiler import build_tech_profile

        for cid, cat in CATEGORIES.items():
            usage = cat["questionnaire"][0]["options"][0]["id"]
            prof = build_tech_profile(cid, {"usage": usage})
            self.assertNotEqual(
                prof["persona"]["title"],
                "The Informed Buyer",
                f"Expected bespoke persona for {cid}",
            )

        # Monitors USB-C preference surfaces USB-C hub monitors near top
        mon_res = recommend_products(
            "monitors",
            {"usage": "coding", "budget": "35k_60k", "usbc_need": "yes"},
            {"budget": True, "usbc_need": False},
        )
        self.assertGreaterEqual(mon_res["recommendations"][0]["specs"]["usbc_pd_watts"], 65)

    def test_price_radar_exact_variant_and_missing_coverage(self):
        # Product WITH Price Radar data
        iphone = get_product_by_id("ph-iphone-16-pro")
        radar = get_price_radar_for_product(iphone)
        self.assertTrue(radar["has_radar_data"])
        self.assertTrue(radar["is_demo_data"])
        self.assertTrue(radar["exact_variant_matched"])
        self.assertGreaterEqual(radar["retailer_count"], 3)
        self.assertIsNotNone(radar["lowest_offer"])
        self.assertTrue(radar["lowest_offer"]["is_lowest"])
        self.assertGreater(radar["potential_savings"], 0)
        for offer in radar["offers"]:
            self.assertTrue(offer["is_demo"])
            self.assertIn("example.com/demo-price-radar/", offer["listing_url"])

        # Product WITHOUT Price Radar data -> honest disclosure, no fabricated offers
        diy_laptop = get_product_by_id("lap-framework-13")
        radar_none = get_price_radar_for_product(diy_laptop)
        self.assertFalse(radar_none["has_radar_data"])
        self.assertEqual(radar_none["offers"], [])

        # API endpoints
        r_radar_list = self.client.get("/api/price-radar")
        self.assertEqual(r_radar_list.status_code, 200)
        self.assertTrue(r_radar_list.get_json()["is_demo_data"])
        self.assertGreaterEqual(r_radar_list.get_json()["total"], 12)

        r_prod_radar = self.client.get("/api/products/ph-iphone-16-pro/price-radar")
        self.assertEqual(r_prod_radar.status_code, 200)
        self.assertTrue(r_prod_radar.get_json()["price_radar"]["has_radar_data"])

        r_detail = self.client.get("/api/products/ph-iphone-16-pro")
        self.assertEqual(r_detail.status_code, 200)
        self.assertIn("price_radar", r_detail.get_json())

    def test_enhanced_search_exact_typo_and_alternatives(self):
        # Exact match first
        res_exact = search_catalog("iPhone 16 Pro")
        self.assertGreater(len(res_exact["exact_matches"]), 0)
        self.assertEqual(res_exact["exact_matches"][0]["id"], "ph-iphone-16-pro")
        self.assertEqual(res_exact["exact_matches"][0]["match_tier"], "exact")
        self.assertTrue(all(p["category"] == "smartphones" for p in res_exact["exact_matches"]))
        self.assertGreater(len(res_exact["similar_in_category"]), 0)
        self.assertGreater(len(res_exact["cross_brand_alternatives"]), 0)
        self.assertTrue(
            all(p["brand"] != "Apple" for p in res_exact["cross_brand_alternatives"])
        )

        # Compact model number & typo tolerance
        r_model = self.client.get("/api/search?q=rtx4070")
        self.assertEqual(r_model.status_code, 200)
        self.assertGreater(len(r_model.get_json()["exact_matches"]), 0)

        r_typo = self.client.get("/api/search?q=macbok")
        self.assertEqual(r_typo.status_code, 200)
        self.assertTrue(
            any("MacBook" in p["full_name"] for p in r_typo.get_json()["exact_matches"])
        )

        # Empty query / non-match returns helpful structure
        r_none = self.client.get("/api/search?q=zzzzqqqq999")
        self.assertEqual(r_none.status_code, 200)
        self.assertEqual(r_none.get_json()["exact_matches"], [])
        self.assertGreater(len(r_none.get_json()["suggested_queries"]), 0)

    def test_todays_discoveries_deterministic_buckets(self):
        r_disc = self.client.get("/api/discoveries")
        self.assertEqual(r_disc.status_code, 200)
        data = r_disc.get_json()
        self.assertGreaterEqual(len(data["featured_mix"]), 6)
        for bucket in ("popular", "good_value", "discoveries", "worth_exploring"):
            self.assertGreater(len(data["buckets"][bucket]), 0)

    def test_api_error_handling_and_landing_module_exports(self):
        # Regression: invalid limit or payload types return JSON 400 rather than HTML 500
        r_bad_limit = self.client.post("/api/recommend", json={
            "category_id": "laptops",
            "answers": {"usage": "programming"},
            "limit": "not-an-int",
        })
        self.assertEqual(r_bad_limit.status_code, 400)
        self.assertIn("error", r_bad_limit.get_json())

        r_bad_answers = self.client.post("/api/profile", json={
            "category_id": "laptops",
            "answers": ["not-a-dict"],
        })
        self.assertEqual(r_bad_answers.status_code, 400)
        self.assertIn("error", r_bad_answers.get_json())

        # Regression: unknown API endpoint returns JSON 404
        r_missing_api = self.client.get("/api/nonexistent-endpoint")
        self.assertEqual(r_missing_api.status_code, 404)
        self.assertIn("error", r_missing_api.get_json())

        # Regression: landing.js explicitly exports renderDiscoveryCards and renderLanding
        landing_resp = self.client.get("/static/js/pages/landing.js")
        landing_src = landing_resp.get_data(as_text=True)
        landing_resp.close()
        self.assertIn("export function renderDiscoveryCards()", landing_src)
        self.assertIn("export function renderLanding()", landing_src)

        # Regression: Find My Match has a dedicated selector module separate from Explore browsing
        app_resp = self.client.get("/static/js/app.js")
        app_src = app_resp.get_data(as_text=True)
        app_resp.close()
        self.assertIn("import { renderFindMyMatch } from './pages/find_match.js'", app_src)
        self.assertIn("store.route = 'match'", app_src)

        find_match_resp = self.client.get("/static/js/pages/find_match.js")
        find_match_src = find_match_resp.get_data(as_text=True)
        find_match_resp.close()
        self.assertIn("export function renderFindMyMatch()", find_match_src)
        self.assertIn("data-action=\"start-category\"", find_match_src)

        q_resp = self.client.get("/static/js/pages/questionnaire.js")
        q_src = q_resp.get_data(as_text=True)
        q_resp.close()
        self.assertIn('data-action="go-match"', q_src)

    def test_comparison_refinements_multi_category_sentinels_and_edge_cases(self):
        from copy import deepcopy
        from backend.data.catalog import get_product_by_id
        from backend.repositories import InMemoryProductRepository

        # 1. Laptop comparison includes prioritized specs, storage TB formatting, upgradeability, verdict pillars, and plain drawbacks
        lap_comp = compare_products("lap-air-m3-13", "lap-nitro-v15")
        lap_labels = [r["label"] for r in lap_comp["rows"]]
        for expected in ("Processor", "Graphics Card", "RAM", "Storage", "Display Size & Resolution", "Refresh Rate", "Estimated Battery Life", "Weight", "Upgradeability"):
            self.assertIn(expected, lap_labels)
        self.assertNotIn("Battery Capacity", lap_labels)  # Not in laptop catalog specs -> omitted rather than empty

        ram_row = next(r for r in lap_comp["rows"] if r["key"] == "ram_gb")
        self.assertFalse(ram_row["meaningful_diff"])  # Identical 16 GB RAM -> no diff or winner
        self.assertEqual(ram_row["winner"], "tie")

        verdict = lap_comp["verdict"]
        self.assertIn("highlights", verdict)
        self.assertIn("performance", verdict["highlights"])
        self.assertIn("value", verdict["highlights"])
        self.assertIn("portability", verdict["highlights"])
        self.assertIn("Nitro V 15", verdict["choose_b"])
        self.assertIn("MacBook Air 13", verdict["choose_a"])

        nitro_drawbacks = " ".join(lap_comp["practical_considerations"]["b"]).lower()
        self.assertIn("accurate", nitro_drawbacks)  # Translates ~65% sRGB into plain-English photo/color impact
        self.assertIn("fan", nitro_drawbacks)

        # Legit 1 TB storage formatting + modest battery life translation
        legion_comp = compare_products("lap-legion-5i", "lap-air-m3-13")
        legion_storage = next(r for r in legion_comp["rows"] if r["key"] == "storage_gb")
        self.assertEqual(legion_storage["value_a"], "1 TB")
        legion_drawbacks = " ".join(legion_comp["practical_considerations"]["a"]).lower()
        self.assertIn("plug in more often", legion_drawbacks)

        # 2. Other categories use category-specific specs (never laptop-only rows) and handle domain sentinels cleanly
        hp_comp = compare_products("hp-ath-m50x", "hp-sony-xm5")
        hp_keys = {r["key"] for r in hp_comp["rows"]}
        self.assertNotIn("gpu_label", hp_keys)
        self.assertNotIn("is_upgradeable", hp_keys)
        hp_bat = next(r for r in hp_comp["rows"] if r["key"] == "battery_hours")
        self.assertEqual(hp_bat["value_a"], "Wired — no battery required")
        self.assertEqual(hp_bat["winner"], "tie")
        hp_mic = next(r for r in hp_comp["rows"] if r["key"] == "mic_score")
        self.assertEqual(hp_mic["value_a"], "None (wired audio only)")
        self.assertEqual(hp_mic["winner"], "b")

        spk_comp = compare_products("spk-edifier-mr4", "spk-jbl-charge5")
        spk_bat = next(r for r in spk_comp["rows"] if r["key"] == "battery_hours")
        self.assertEqual(spk_bat["value_a"], "AC powered — no internal battery")
        self.assertEqual(spk_bat["winner"], "tie")
        # Speaker sub-bass "60Hz" must NOT trigger a 60 Hz display refresh caveat
        spk_drawbacks = " ".join(spk_comp["practical_considerations"]["a"]).lower()
        self.assertNotIn("scrolling", spk_drawbacks)

        mon_comp = compare_products("mon-dell-u2723qe", "mon-lg-27gp850")
        mon_pd = next(r for r in mon_comp["rows"] if r["key"] == "usbc_pd_watts")
        self.assertEqual(mon_pd["value_b"], "Not supported")
        self.assertEqual(mon_pd["winner"], "a")

        cam_comp = compare_products("cam-canon-r8", "cam-sony-a7iv")
        cam_ibis = next(r for r in cam_comp["rows"] if r["key"] == "ibis_stops")
        self.assertEqual(cam_ibis["value_a"], "Not equipped")
        self.assertEqual(cam_ibis["winner"], "b")

        # 3. Missing specifications & insufficient data handling via injected repository
        sparse_a = deepcopy(get_product_by_id("lap-air-m3-13"))
        sparse_b = deepcopy(get_product_by_id("lap-zenbook-14"))
        sparse_b["objective_specs"]["ram_gb"] = None
        sparse_b["spec_field_states"]["ram_gb"] = "missing"
        sparse_b["specs"]["ram_gb"] = None
        for k in ("gpu", "storage_gb", "display_label", "refresh_hz", "battery_hours", "weight_kg", "is_upgradeable"):
            for rec in (sparse_a, sparse_b):
                rec["objective_specs"][k] = None
                rec["spec_field_states"][k] = "missing"
        for k in ("gpu_score", "display_score"):
            for rec in (sparse_a, sparse_b):
                rec["evaluations"]["scores"][k] = None
                if k in rec["evaluations"]["metrics"]:
                    rec["evaluations"]["metrics"][k]["value"] = None
                    rec["evaluations"]["metrics"][k]["status"] = "missing"

        sparse_repo = InMemoryProductRepository([sparse_a, sparse_b])
        sparse_comp = compare_products("lap-air-m3-13", "lap-zenbook-14", product_repo=sparse_repo)
        sparse_keys = [r["key"] for r in sparse_comp["rows"]]
        self.assertNotIn("storage_gb", sparse_keys)  # Missing on both -> omitted cleanly
        ram_sparse = next(r for r in sparse_comp["rows"] if r["key"] == "ram_gb")
        self.assertEqual(ram_sparse["value_b"], "Not specified")
        self.assertEqual(ram_sparse["winner"], "tie")
        self.assertIsNotNone(sparse_comp["verdict"]["insufficient_info"])

    def test_step1_catalog_trust_metadata_and_126_ids_preserved(self):
        self.assertEqual(len(PRODUCTS), 126)
        self.assertEqual(len({p["id"] for p in PRODUCTS}), 126)
        self.assertEqual(DATA_SOURCE, "TechWisee Demo Reference Catalog")

        regional_imports = {"lap-framework-13", "kb-hhkb-hybrid", "gam-steamdeck-oled"}
        for p in PRODUCTS:
            self.assertTrue(p["is_demo"])
            self.assertEqual(p["data_origin"], "demo")
            self.assertEqual(p["spec_verification"], "unverified")
            self.assertEqual(p["reference_price_inr"], p["price"])
            self.assertEqual(p["reference_price_origin"], "demo")
            self.assertEqual(p["reference_price_verification"], "unverified")
            self.assertIn("example.com/demo-retailer/", p["purchase_url"])
            self.assertEqual(p["trust"]["spec_verification"], "unverified")
            self.assertEqual(p["trust"]["rating_verification"], "unverified")
            if p["id"] in regional_imports:
                self.assertEqual(p["lifecycle_status"], "regional_import")
                self.assertEqual(p["reference_price_type"], "importer_estimate")
            else:
                self.assertEqual(p["lifecycle_status"], "unknown")
                self.assertEqual(p["reference_price_type"], "demo_reference")

        # Catalogue specs were not rewritten to force a match; battery_wh stays omitted
        zenbook = get_product_by_id("lap-zenbook-14")
        aero = get_product_by_id("lap-pavilion-aero")
        self.assertIsNotNone(zenbook)
        self.assertIsNotNone(aero)
        self.assertEqual(zenbook["specs"]["storage_gb"], 1024)
        self.assertEqual(aero["specs"]["cpu_label"], "Ryzen 5 8640U")
        for lap in get_products_by_category("laptops"):
            self.assertNotIn("battery_wh", lap["specs"])

    def test_step1_quarantined_price_radar_offers_excluded_and_preserved(self):
        self.assertEqual(len(DEMO_PRICE_RADAR), 22)
        self.assertEqual(len(QUARANTINED_PRICE_RADAR), 2)
        self.assertNotIn("lap-zenbook-14", DEMO_PRICE_RADAR)
        self.assertNotIn("lap-pavilion-aero", DEMO_PRICE_RADAR)

        # Original quarantined records are preserved with structured conflict reasons
        q_zen = QUARANTINED_PRICE_RADAR["lap-zenbook-14"]
        q_aero = QUARANTINED_PRICE_RADAR["lap-pavilion-aero"]
        self.assertEqual(q_zen["conflicting_fields"], ["storage_gb"])
        self.assertIn("512 GB SSD", q_zen["original_entry"]["variant_label"])
        self.assertEqual(len(q_zen["original_entry"]["offers"]), 4)
        self.assertEqual(q_aero["conflicting_fields"], ["cpu_label"])
        self.assertIn("Ryzen 7", q_aero["original_entry"]["variant_label"])
        self.assertEqual(len(q_aero["original_entry"]["offers"]), 3)

        # Quarantined entries are excluded from product lookup, highlights, search, and discoveries
        for pid in ("lap-zenbook-14", "lap-pavilion-aero"):
            radar = get_price_radar_for_product(get_product_by_id(pid))
            self.assertFalse(radar["has_radar_data"])
            self.assertTrue(radar["is_quarantined"])
            self.assertEqual(radar["offers"], [])
            self.assertIsNone(radar["lowest_offer"])
            self.assertEqual(radar["potential_savings"], 0)
            self.assertTrue(bool(radar["quarantine_reason"]))

            r_api = self.client.get(f"/api/products/{pid}/price-radar")
            self.assertEqual(r_api.status_code, 200)
            r_json = r_api.get_json()["price_radar"]
            self.assertFalse(r_json["has_radar_data"])
            self.assertTrue(r_json["is_quarantined"])

        highlights = list_price_radar_highlights()
        highlight_ids = {item["product"]["id"] for item in highlights["items"]}
        self.assertEqual(highlights["total"], 22)
        self.assertEqual(highlights["quarantined_count"], 2)
        self.assertNotIn("lap-zenbook-14", highlight_ids)
        self.assertNotIn("lap-pavilion-aero", highlight_ids)

        # No demo Price Radar offer ever claims verified status
        for item in highlights["items"]:
            for offer in item["radar"]["offers"]:
                self.assertTrue(offer["is_demo"])
                self.assertEqual(offer["data_origin"], "demo")
                self.assertEqual(offer["offer_verification"], "unverified")
                self.assertFalse(offer["discount_verified"])

        # Search metadata must not surface quarantined cheapest prices
        search_res = search_catalog("Zenbook 14")
        zen_match = next(p for p in search_res["exact_matches"] if p["id"] == "lap-zenbook-14")
        self.assertFalse(zen_match["has_price_radar"])
        self.assertIsNone(zen_match["radar_lowest_price"])

    def test_step1_quarantined_price_history_handled_safely(self):
        self.assertEqual(len(DEMO_PRICE_HISTORY), 11)
        self.assertEqual(len(QUARANTINED_PRICE_HISTORY), 1)
        self.assertNotIn("lap-zenbook-14", DEMO_PRICE_HISTORY)
        self.assertEqual(len(QUARANTINED_PRICE_HISTORY["lap-zenbook-14"]["history"]), 12)

        zenbook = get_product_by_id("lap-zenbook-14")
        timing = predict_best_time_to_buy(zenbook)
        self.assertFalse(timing["has_sufficient_history"])
        self.assertEqual(timing["prediction_scope"], "seasonal_only")
        self.assertEqual(timing["status_message"], "Not enough price history to predict yet.")
        self.assertEqual(timing["confidence"], "Low")
        self.assertIsNone(timing["history_summary"])
        self.assertTrue(timing["is_history_quarantined"])
        self.assertIn("quarantined", timing["explanation"].lower())

        r_timing = self.client.get("/api/products/lap-zenbook-14/best-time-to-buy")
        self.assertEqual(r_timing.status_code, 200)
        payload = r_timing.get_json()["best_time_to_buy"]
        self.assertFalse(payload["has_sufficient_history"])
        self.assertTrue(payload["is_history_quarantined"])

    def test_step1_demo_budget_wording_and_api_compatibility(self):
        # Demo budget reasons clarify demo/estimated reference pricing rather than verified retail affordability
        rec = recommend_products("laptops", {"usage": "programming", "budget": "125k_185k"}, {"budget": True})
        self.assertGreater(len(rec["recommendations"]), 0)
        for item in rec["recommendations"]:
            self.assertIn("demo", item["reasons"][0].lower())

        for endpoint in ("/api/health", "/api/products", "/api/discoveries", "/api/price-radar", "/api/search?q=laptop"):
            resp = self.client.get(endpoint)
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.get_json().get("data_origin"), "demo")


if __name__ == "__main__":
    unittest.main()
