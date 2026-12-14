"""Focused regression tests for removing Personalized Buying Verdict from the comparison page."""

import unittest
from pathlib import Path

from app import create_app
from backend.categories.registry import CATEGORIES
from backend.data.catalog import get_products_by_category


ROOT = Path(__file__).resolve().parents[1]


class TestCompareVerdictRemoval(unittest.TestCase):
    def test_compare_js_and_css_omit_verdict_section(self):
        compare_js = (ROOT / "static" / "js" / "pages" / "compare.js").read_text(encoding="utf-8")
        for forbidden in (
            "renderVerdictSection",
            "verdict-box",
            "verdict-headline",
            "verdict-summary",
            "verdict-highlights",
            "verdict-buyers",
            "Personalized Buying Verdict",
            "Buying Verdict",
        ):
            self.assertNotIn(forbidden, compare_js)

        for preserved in (
            "compare-table-wrap",
            "compare-head-img",
            "comp.rows",
            "comp.collector_prices",
            "renderPracticalConsiderations",
            "meaningful_diff",
        ):
            self.assertIn(preserved, compare_js)

        styles_css = (ROOT / "static" / "css" / "styles.css").read_text(encoding="utf-8")
        for forbidden_css in (
            ".verdict-box",
            ".verdict-eyebrow",
            ".verdict-headline",
            ".verdict-summary",
            ".verdict-highlights",
            ".verdict-point-label",
            ".verdict-point-text",
            ".verdict-buyers",
            ".verdict-buyer-item",
        ):
            self.assertNotIn(forbidden_css, styles_css)

        self.assertIn(".pd-verdict-card", styles_css)

    def test_backend_compare_logic_retained_across_all_12_categories(self):
        app = create_app()
        client = app.test_client()

        self.assertEqual(len(CATEGORIES), 12)
        for cat_id in CATEGORIES:
            items = get_products_by_category(cat_id)
            self.assertGreaterEqual(len(items), 2, f"Expected >=2 products in {cat_id}")
            resp = client.post(
                "/api/compare",
                json={"product_a_id": items[0]["id"], "product_b_id": items[1]["id"]},
            )
            self.assertEqual(resp.status_code, 200)
            data = resp.get_json()
            self.assertIn("verdict", data)
            self.assertIn("rows", data)
            self.assertIn("key_differences", data)
            self.assertEqual(data["product_a"]["id"], items[0]["id"])
            self.assertEqual(data["product_b"]["id"], items[1]["id"])


if __name__ == "__main__":
    unittest.main()
