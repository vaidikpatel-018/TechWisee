"""Focused regression tests for centralized product title formatting."""

import re
import unittest
from pathlib import Path

from app import create_app
from backend.categories.registry import CATEGORIES
from backend.data.catalog import CANONICAL_PRODUCTS, PRODUCTS
from backend.data.compat import format_product_title
from backend.integration.preview import SyntheticPreview
from backend.normalization.public_beta_adapter import _product_full_name


ROOT = Path(__file__).resolve().parents[1]


class TestFormatProductTitle(unittest.TestCase):
    def test_prepends_brand_only_when_missing(self):
        self.assertEqual(format_product_title("Samsung", "Galaxy S24"), "Samsung Galaxy S24")
        self.assertEqual(format_product_title("Lenovo", "LOQ 15"), "Lenovo LOQ 15")
        self.assertEqual(format_product_title("ASUS", "Zenbook 14"), "ASUS Zenbook 14")

        self.assertEqual(format_product_title("OnePlus", "OnePlus 13"), "OnePlus 13")
        self.assertEqual(format_product_title("Xiaomi", "Xiaomi 14"), "Xiaomi 14")
        self.assertEqual(format_product_title("Samsung", "Samsung Galaxy S24"), "Samsung Galaxy S24")
        self.assertEqual(format_product_title("Lenovo", "Lenovo LOQ"), "Lenovo LOQ")
        self.assertEqual(format_product_title("ASUS", "ASUS Zenbook"), "ASUS Zenbook")

    def test_collapses_already_duplicated_leading_brand(self):
        self.assertEqual(format_product_title("OnePlus", "OnePlus OnePlus 13"), "OnePlus 13")
        self.assertEqual(format_product_title("Samsung", "Samsung Samsung Galaxy S24"), "Samsung Galaxy S24")
        self.assertEqual(format_product_title("ASUS", "ASUS asus Zenbook"), "asus Zenbook")

    def test_case_differences_and_extra_whitespace(self):
        self.assertEqual(format_product_title("ASUS", "  asus   zenbook 14  "), "asus zenbook 14")
        self.assertEqual(format_product_title("  oneplus ", "OnePlus   13"), "OnePlus 13")
        self.assertEqual(
            format_product_title("  Western   Digital  ", "  Western   Digital   WD_BLACK SN850X "),
            "Western Digital WD_BLACK SN850X",
        )

    def test_word_boundaries_and_multi_word_brands(self):
        self.assertEqual(format_product_title("One", "OnePlus 13"), "One OnePlus 13")
        self.assertEqual(format_product_title("HP", "HPE ProLiant"), "HP HPE ProLiant")
        self.assertEqual(format_product_title("Sony", "Sony"), "Sony")
        self.assertEqual(format_product_title("Audio-Technica", "Audio-Technica ATH-M50x"), "Audio-Technica ATH-M50x")
        self.assertEqual(format_product_title("Bowers & Wilkins", "Px7 S2e"), "Bowers & Wilkins Px7 S2e")
        self.assertEqual(format_product_title("OM System", "OM System OM-1 Mark II"), "OM System OM-1 Mark II")

    def test_preserves_suffixes_and_handles_empty_inputs(self):
        self.assertEqual(format_product_title("Nothing", "Nothing Phone (2a) Plus"), "Nothing Phone (2a) Plus")
        self.assertEqual(format_product_title("OnePlus", 'OnePlus Pad 2 (12.1")'), 'OnePlus Pad 2 (12.1")')
        self.assertEqual(format_product_title("Xiaomi", "Xiaomi 14 (Leica Optics)"), "Xiaomi 14 (Leica Optics)")
        self.assertEqual(format_product_title("Dell", ""), "Dell")
        self.assertEqual(format_product_title("", "XPS 13"), "XPS 13")
        self.assertEqual(format_product_title(None, None), "")


class TestCatalogAndSurfaceTitleFormatting(unittest.TestCase):
    def test_all_126_demo_products_across_12_categories_have_no_duplicate_brand(self):
        self.assertEqual(len(CANONICAL_PRODUCTS), 126)
        self.assertEqual(len(PRODUCTS), 126)
        categories = {p["category"] for p in PRODUCTS}
        self.assertEqual(categories, set(CATEGORIES.keys()))
        self.assertEqual(len(categories), 12)

        for product in PRODUCTS:
            brand = product["brand"].strip()
            full_name = product["full_name"]
            dup_re = re.compile(rf"^{re.escape(brand)}\s+{re.escape(brand)}(?:$|\W)", re.IGNORECASE)
            self.assertIsNone(dup_re.match(full_name), f"Duplicated brand in {product['id']}: {full_name!r}")

        by_id = {p["id"]: p for p in PRODUCTS}
        self.assertEqual(by_id["ph-oneplus-13"]["full_name"], "OnePlus 13")
        self.assertEqual(by_id["ph-oneplus-12r"]["full_name"], "OnePlus 12R")
        self.assertEqual(by_id["ph-nothing-2a"]["full_name"], "Nothing Phone (2a) Plus")
        self.assertEqual(by_id["ph-nothing-2"]["full_name"], "Nothing Phone (2)")
        self.assertEqual(by_id["ph-xiaomi-14"]["full_name"], "Xiaomi 14 (Leica Optics)")
        self.assertEqual(by_id["hp-nothing-ear"]["full_name"], "Nothing Ear (2024)")
        self.assertEqual(by_id["tab-oneplus-pad2"]["full_name"], 'OnePlus Pad 2 (12.1")')
        self.assertEqual(by_id["tab-xiaomi-pad6"]["full_name"], "Xiaomi Pad 6")
        self.assertEqual(by_id["ph-s24-base"]["full_name"], "Samsung Galaxy S24")
        self.assertEqual(by_id["lap-zenbook-14"]["full_name"], "ASUS Zenbook 14 OLED (Ryzen AI)")

    def test_api_endpoints_return_formatted_titles(self):
        app = create_app()
        client = app.test_client()

        products_resp = client.get("/api/products?limit=200").get_json()
        by_id = {p["id"]: p for p in products_resp["products"]}
        self.assertEqual(by_id["ph-oneplus-13"]["full_name"], "OnePlus 13")
        self.assertEqual(by_id["tab-xiaomi-pad6"]["full_name"], "Xiaomi Pad 6")

        detail_resp = client.get("/api/products/ph-oneplus-13").get_json()
        self.assertEqual(detail_resp["product"]["full_name"], "OnePlus 13")

        search_resp = client.get("/api/search?q=OnePlus+13").get_json()
        self.assertTrue(
            any(p["id"] == "ph-oneplus-13" and p["full_name"] == "OnePlus 13" for p in search_resp["exact_matches"])
        )

        rec_resp = client.post(
            "/api/recommend",
            json={"category_id": "smartphones", "answers": {}, "mandatory_flags": {}},
        ).get_json()
        for p in rec_resp.get("recommendations", []):
            if p.get("id") == "ph-oneplus-13":
                self.assertEqual(p["full_name"], "OnePlus 13")

        discoveries_resp = client.get("/api/discoveries").get_json()
        for item in discoveries_resp.get("discoveries", []):
            p = item.get("product", {})
            if p.get("id") == "ph-oneplus-13":
                self.assertEqual(p["full_name"], "OnePlus 13")

        compare_resp = client.post("/api/compare", json={"product_a_id": "ph-oneplus-13", "product_b_id": "ph-xiaomi-14"}).get_json()
        self.assertEqual(compare_resp["product_a"]["full_name"], "OnePlus 13")
        self.assertEqual(compare_resp["product_b"]["full_name"], "Xiaomi 14 (Leica Optics)")

    def test_public_beta_and_synthetic_collector_preview_format_titles(self):
        self.assertEqual(_product_full_name("One", "OnePlus 13"), "One OnePlus 13")
        self.assertEqual(_product_full_name("OnePlus", "OnePlus 13"), "OnePlus 13")

        class _StubProvider:
            pass

        preview = SyntheticPreview(provider=_StubProvider(), crosswalk=lambda: {}, clock=lambda: None)
        preview.prices = lambda rows, cap: {}
        rows = {
            "fx-1": {
                "id": "fx-1",
                "name": "OnePlus 13",
                "brand": "OnePlus",
                "category": "smartphones",
                "objective_specs": {},
                "grants": {"private_preview": True, "comparison": True, "recommendations": True},
            },
            "fx-2": {
                "id": "fx-2",
                "name": "LOQ 15",
                "brand": "Lenovo",
                "category": "laptops",
                "objective_specs": {},
                "grants": {"private_preview": True, "comparison": True, "recommendations": True},
            },
        }
        catalog = preview.preview_catalog(rows)
        self.assertEqual(catalog[0]["full_name"], "OnePlus 13")
        self.assertEqual(catalog[1]["full_name"], "Lenovo LOQ 15")

    def test_frontend_js_uses_centralized_title_helper(self):
        state_js = (ROOT / "static" / "js" / "state.js").read_text(encoding="utf-8")
        self.assertIn("export function formatProductTitle(", state_js)
        self.assertIn("export function getProductTitle(", state_js)

        for rel in (
            "static/js/components/product_card.js",
            "static/js/components/product_modal.js",
            "static/js/pages/compare.js",
            "static/js/pages/results.js",
            "static/js/app.js",
        ):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("getProductTitle", text, f"{rel} should use getProductTitle")


if __name__ == "__main__":
    unittest.main()
