from datetime import timedelta
import json
import os
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from app import create_app
from backend.integration.contracts import utc_stamp
from backend.integration.preview import SyntheticPreview
from backend.integration.price_provider import LocalCollector


NOW = utc_stamp("2026-12-12T10:00:00+00:00")
IDENTITIES = Path(__file__).parent / "fixtures/collector_integration/identity.json"
WEB_STATES = Path(__file__).parent / "fixtures/collector_integration/web_states.json"
STATIC_JS = Path(__file__).resolve().parent.parent / "static/js"
COLLECTOR_ROOT = Path(__file__).resolve().parents[2] / "techwisee_collector"


class FakeProvider:
    def __init__(self, responder=None):
        self.calls = []
        self.responder = responder

    def lookup(self, key, context):
        self.calls.append((key, context))
        if self.responder:
            return self.responder(key, context)
        if key.listing_id == "fixture-listing":
            return {
                "schema_version": 1,
                "synthetic": True,
                "configuration_id": key.configuration_id,
                "retailer": key.host,
                "seller": key.seller,
                "listing_id": key.listing_id,
                "market": "IN",
                "currency": "INR",
                "price": "105499.00",
                "availability": "in_stock",
                "verification": "synthetic_preview",
                "last_checked_at": (NOW - timedelta(hours=2)).isoformat(),
                "freshness": "fresh",
                "refresh": "idle",
                "price_movement": "unchanged",
                "purchase_link": "https://never-expose.test/",
            }
        return {
            "schema_version": 1,
            "synthetic": True,
            "configuration_id": key.configuration_id,
            "retailer": key.host,
            "seller": key.seller,
            "listing_id": key.listing_id,
            "market": "IN",
            "currency": "INR",
            "unavailable_reason": "no_cached_price",
        }

    def close(self):
        pass


class CollectorWebContractTests(TestCase):
    def setUp(self):
        self.manifest = json.loads(IDENTITIES.read_text(encoding="utf-8"))
        self.provider = FakeProvider()
        self.preview = SyntheticPreview(provider=self.provider, crosswalk=lambda: self.manifest, clock=lambda: NOW)
        self.addCleanup(self.preview.close)

    def make_client(self, mode="synthetic_preview"):
        with patch.dict(
            os.environ,
            {
                "TECHWISEE_COLLECTOR_PRICING": mode,
                "TECHWISEE_STORAGE_BACKEND": "memory",
                "TECHWISEE_CATALOGUE_MODE": "default",
                "TECHWISEE_CATALOGUE_PREVIEW": "",
            },
            clear=False,
        ):
            app = create_app(collector_preview=self.preview if mode == "synthetic_preview" else None)
            return app.test_client()

    def test_journey_a_and_i_disabled_mode_parity(self):
        client = self.make_client("off")
        home = client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertNotIn("data-collector-preview", home.get_data(as_text=True))
        self.assertEqual(client.get("/api/diagnostic/collector/preview").status_code, 404)
        self.assertEqual(client.post("/api/diagnostic/collector/recommend", json={}).status_code, 404)
        self.assertEqual(client.post("/api/diagnostic/collector/compare", json={}).status_code, 404)

    def test_journey_b_preview_catalog_isolation_and_no_secret_leaks(self):
        client = self.make_client("synthetic_preview")
        home = client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn('data-collector-preview="1"', home.get_data(as_text=True))

        res = client.get("/api/diagnostic/collector/preview")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers["Cache-Control"], "no-store")
        body = res.get_json()
        self.assertTrue(body["synthetic"])
        self.assertTrue(body["enabled"])
        self.assertEqual([p["id"] for p in body["products"]], ["fixture-laptop-a", "fixture-laptop-b"])

        raw_text = res.get_data(as_text=True)
        for forbidden in ("source_permissions", "expires_at", "never-expose.test", "reviewed-byte-fixture"):
            self.assertNotIn(forbidden, raw_text)

        self.assertEqual(
            client.get("/api/diagnostic/collector/preview", environ_overrides={"REMOTE_ADDR": "192.0.2.10"}).status_code,
            403,
        )
        self.assertEqual(
            client.get("/api/diagnostic/collector/preview", environ_overrides={"HTTP_HOST": "evil.example"}).status_code,
            403,
        )

    def test_journey_c_d_e_fresh_stale_expired_and_unavailable_states(self):
        def multi_state(key, _ctx):
            if key.listing_id == "fixture-listing":
                return {
                    "schema_version": 1,
                    "synthetic": True,
                    "configuration_id": key.configuration_id,
                    "retailer": key.host,
                    "seller": key.seller,
                    "listing_id": key.listing_id,
                    "market": "IN",
                    "currency": "INR",
                    "price": "799.51",
                    "availability": "in_stock",
                    "verification": "synthetic_preview",
                    "last_checked_at": (NOW - timedelta(hours=24)).isoformat(),
                    "freshness": "stale_usable",
                    "refresh": "queued",
                    "price_movement": "decreased",
                    "purchase_link": None,
                }
            return {
                "schema_version": 1,
                "synthetic": True,
                "configuration_id": key.configuration_id,
                "retailer": key.host,
                "seller": key.seller,
                "listing_id": key.listing_id,
                "market": "IN",
                "currency": "INR",
                "price": "99999.00",
                "availability": "in_stock",
                "verification": "synthetic_preview",
                "last_checked_at": (NOW - timedelta(hours=49)).isoformat(),
                "freshness": "fresh",
                "refresh": "timeout",
                "price_movement": "unchanged",
                "purchase_link": None,
            }

        self.provider.responder = multi_state
        client = self.make_client("synthetic_preview")
        products = {p["id"]: p for p in client.get("/api/diagnostic/collector/preview").get_json()["products"]}
        stale_price = products["fixture-laptop-a"]["collector_price"]
        self.assertEqual(stale_price["price"], "799.51")
        self.assertTrue(stale_price["provisional"])
        self.assertEqual(stale_price["freshness"], "stale_usable")
        self.assertEqual(stale_price["refresh"], "queued")
        self.assertEqual(stale_price["price_movement"], "decreased")
        self.assertFalse(stale_price["strict_budget_eligible"])
        self.assertIsNone(stale_price["purchase_link"])

        expired_price = products["fixture-laptop-b"]["collector_price"]
        self.assertIsNone(expired_price["price"])
        self.assertEqual(expired_price["freshness"], "expired")
        self.assertEqual(expired_price["unavailable_reason"], "expired_evidence")

    def test_journey_f_and_g_recommend_and_compare_with_real_local_collector(self):
        if not (COLLECTOR_ROOT / "collector/__init__.py").is_file():
            self.skipTest("Collector workspace not present")
        local = LocalCollector(str(COLLECTOR_ROOT), lambda: NOW)
        preview = SyntheticPreview(provider=local, crosswalk=lambda: self.manifest, clock=lambda: NOW)
        self.addCleanup(preview.close)
        with patch.dict(
            os.environ,
            {
                "TECHWISEE_COLLECTOR_PRICING": "synthetic_preview",
                "TECHWISEE_STORAGE_BACKEND": "memory",
                "TECHWISEE_CATALOGUE_MODE": "default",
                "TECHWISEE_CATALOGUE_PREVIEW": "",
            },
            clear=False,
        ):
            client = create_app(collector_preview=preview).test_client()

        rec = client.post(
            "/api/diagnostic/collector/recommend",
            json={"category_id": "laptops", "answers": {"budget": 80000, "usage": "programming"}, "mandatory_flags": {"budget": True}},
        )
        self.assertEqual(rec.status_code, 200)
        rec_json = rec.get_json()
        self.assertEqual(rec_json["shortlist_limit"], 5)
        self.assertEqual(rec_json["budget_eligible_ids"], [])
        self.assertTrue(rec_json["strict_budget_requested"])
        self.assertEqual(rec_json["prices"]["fixture-laptop-a"]["price"], "105499.00")
        self.assertIsNone(rec_json["prices"]["fixture-laptop-b"]["price"])

        comp = client.post(
            "/api/diagnostic/collector/compare",
            json={"product_ids": ["fixture-laptop-a", "fixture-laptop-b"]},
        )
        self.assertEqual(comp.status_code, 200)
        comp_json = comp.get_json()
        self.assertIn("product_a", comp_json["comparison"])
        self.assertIn("product_b", comp_json["comparison"])
        self.assertEqual(comp_json["prices"]["fixture-laptop-a"]["price"], "105499.00")
        self.assertIsNone(comp_json["prices"]["fixture-laptop-b"]["price"])

    def test_journey_h_collector_failure_returns_503_gracefully(self):
        broken_preview = SyntheticPreview(
            provider=self.provider,
            crosswalk=lambda: (_ for _ in ()).throw(OSError("unreadable")),
            clock=lambda: NOW,
        )
        self.addCleanup(broken_preview.close)
        with patch.dict(
            os.environ,
            {
                "TECHWISEE_COLLECTOR_PRICING": "synthetic_preview",
                "TECHWISEE_STORAGE_BACKEND": "memory",
                "TECHWISEE_CATALOGUE_MODE": "default",
                "TECHWISEE_CATALOGUE_PREVIEW": "",
            },
            clear=False,
        ):
            client = create_app(collector_preview=broken_preview).test_client()
        res = client.get("/api/diagnostic/collector/preview")
        self.assertEqual(res.status_code, 503)
        self.assertTrue(res.get_json()["synthetic"])

    def test_frontend_contract_symbols_and_web_states_fixture(self):
        states = json.loads(WEB_STATES.read_text(encoding="utf-8"))
        self.assertEqual(len(states["states"]), 5)
        state_js = (STATIC_JS / "state.js").read_text(encoding="utf-8")
        app_js = (STATIC_JS / "app.js").read_text(encoding="utf-8")
        compare_js = (STATIC_JS / "pages/compare.js").read_text(encoding="utf-8")
        results_js = (STATIC_JS / "pages/results.js").read_text(encoding="utf-8")
        for symbol in ("formatCollectorPriceState", "formatINRDecimalString"):
            self.assertIn(symbol, state_js)
        for symbol in ("activeModalRequestToken", "activeCompareToken", "loadCollectorPreviewData"):
            self.assertIn(symbol, app_js)
        self.assertIn("formatCollectorPriceState", compare_js)
        self.assertIn("formatCollectorPriceState", results_js)
