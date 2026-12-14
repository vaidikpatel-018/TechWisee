"""Focused regression tests for removing Explore from the top navigation bar."""

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class TestHeaderNavRemoval(unittest.TestCase):
    def test_render_header_has_only_home_find_my_match_and_compare(self):
        app_js = (ROOT / "static" / "js" / "app.js").read_text(encoding="utf-8")
        match = re.search(r"function renderHeader\(\) \{(.*?)\n\}", app_js, re.DOTALL)
        self.assertIsNotNone(match)
        header_body = match.group(1)

        # Desktop and mobile navs must not contain Explore
        self.assertNotIn(">Explore<", header_body)
        self.assertNotIn('data-action="go-categories"', header_body)

        # Desktop nav has exactly 3 items: Home, Find My Match, Compare (with count)
        nav_match = re.search(r'<nav class="nav-links"[^>]*>(.*?)</nav>', header_body, re.DOTALL)
        self.assertIsNotNone(nav_match)
        nav_html = nav_match.group(1)
        self.assertEqual(nav_html.count("class=\"nav-item"), 3)
        self.assertIn("Home", nav_html)
        self.assertIn("Find My Match", nav_html)
        self.assertIn("Compare", nav_html)
        self.assertIn('class="nav-count"', nav_html)

        # Mobile drawer keeps Home, Find My Match, Compare
        drawer_match = re.search(r'<div class="mobile-drawer">(.*?)</div>', header_body, re.DOTALL)
        self.assertIsNotNone(drawer_match)
        drawer_html = drawer_match.group(1)
        self.assertIn("Home", drawer_html)
        self.assertIn("Find My Match", drawer_html)
        self.assertIn("Compare (${count})", drawer_html)

        # Logo, theme toggle, sign-in button, and synthetic preview bar preserved
        self.assertIn("TechWisee", header_body)
        self.assertIn('data-action="toggle-theme"', header_body)
        self.assertIn('data-action="open-account-modal"', header_body)
        self.assertIn("collectorPreviewEnabled", header_body)

        # Underlying categories page and routes remain intact
        self.assertIn("renderCategories", app_js)
        self.assertTrue((ROOT / "static" / "js" / "pages" / "categories.js").exists())


if __name__ == "__main__":
    unittest.main()
