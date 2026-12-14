"""Focused regression tests for the compact Find My Match category selection grid."""

import unittest
from pathlib import Path

from app import create_app


ROOT = Path(__file__).resolve().parents[1]


class TestFindMatchCategoryGrid(unittest.TestCase):
    def test_find_match_js_renders_text_only_tiles_and_preserves_navigation(self):
        fm_js = (ROOT / "static" / "js" / "pages" / "find_match.js").read_text(encoding="utf-8")

        for required in (
            "What are you looking to buy?",
            "Choose a category to find your perfect match.",
            'data-action="go-home"',
            'class="match-steps-bar"',
            'data-action="go-categories"',
            'class="match-categories-grid"',
            'class="match-category-tile"',
            'data-action="start-category"',
            'data-category="${escapeHtml(cat.id)}"',
            "${escapeHtml(cat.name)}",
        ):
            self.assertIn(required, fm_js)

        for removed in (
            "<img",
            "cat.image",
            "cat.tagline",
            "cat.description",
            "cat.question_count",
            "icon(cat.icon",
            "Start Guide",
            "cat-tile-media",
        ):
            self.assertNotIn(removed, fm_js)

    def test_styles_css_defines_responsive_compact_grid_and_focus_hover(self):
        css = (ROOT / "static" / "css" / "styles.css").read_text(encoding="utf-8")
        self.assertIn(".match-categories-grid", css)
        self.assertIn("grid-template-columns: repeat(4, minmax(0, 1fr));", css)
        self.assertIn("grid-template-columns: repeat(3, minmax(0, 1fr));", css)
        self.assertIn("grid-template-columns: repeat(2, minmax(0, 1fr));", css)
        self.assertIn("min-height: 72px;", css)
        self.assertIn(".match-category-tile:hover", css)
        self.assertIn(".match-category-tile:focus-visible", css)

    def test_api_categories_returns_all_12_categories(self):
        app = create_app()
        client = app.test_client()
        resp = client.get("/api/categories")
        self.assertEqual(resp.status_code, 200)
        cats = resp.get_json()["categories"]
        self.assertEqual(len(cats), 12)


if __name__ == "__main__":
    unittest.main()
