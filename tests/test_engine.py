import unittest
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app
from backend.categories.registry import CATEGORIES
from backend.data.catalog import get_products_by_category
from backend.engine.recommender import recommend_products
from backend.engine.comparator import compare_products
from backend.engine.price_timing import predict_best_time_to_buy
from backend.data.catalog import get_product_by_id


class TechWiseEngineTests(unittest.TestCase):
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
        self.assertGreater(len(res["fallback"]["relaxed_alternatives"]), 0)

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
            "/static/js/icons.js",
            "/static/js/pages/landing.js",
            "/static/js/pages/questionnaire.js",
            "/static/js/pages/results.js",
            "/static/js/pages/compare.js",
            "/static/images/hero-showcase.jpg",
            "/static/images/cat-laptops.jpg",
            "/static/images/cat-speakers.svg",
        ]:
            resp = self.client.get(path)
            status = resp.status_code
            resp.close()
            self.assertEqual(status, 200, f"Failed serving {path}")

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


if __name__ == "__main__":
    unittest.main()
