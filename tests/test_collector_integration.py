from copy import deepcopy
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest import TestCase
from unittest.mock import patch
import json
import os
import sys

from app import create_app
from backend.integration.identity_crosswalk import reviewed_rows
from backend.integration.preview import SyntheticPreview
from backend.integration.price_provider import BoundedProvider, LocalCollector, project
from backend.integration.contracts import utc_stamp
from backend.normalization.collector_observations import review_fixture
from backend.normalization.external_ingestion_cli import main as external_cli


NOW = utc_stamp("2026-12-12T10:00:00+00:00")
IDENTITIES = Path(__file__).parent / "fixtures/collector_integration/identity.json"
RECOMMEND = "/api/diagnostic/collector/recommend"
COMPARE = "/api/diagnostic/collector/compare"


class Provider:
    def __init__(self, responder=None):
        self.calls = []
        self.responder = responder

    def lookup(self, key, context):
        self.calls.append((key, context))
        return self.responder(key) if self.responder else quote(key)

    def close(self):
        pass


def quote(key, age=timedelta(), **fields):
    return {"schema_version": 1, "synthetic": True, "configuration_id": key.configuration_id,
            "retailer": key.host, "seller": key.seller, "listing_id": key.listing_id, "market": "IN",
            "currency": "INR", "price": "799.51", "availability": "in_stock", "verification": "synthetic_preview",
            "last_checked_at": (NOW - age).isoformat(), "freshness": "fresh", "refresh": "idle",
            "price_movement": "unchanged", "purchase_link": "https://never-expose.test/", "source_permissions": ["private"],
            **fields}


class CollectorPreviewTests(TestCase):
    def setUp(self):
        self.manifest = json.loads(IDENTITIES.read_text(encoding="utf-8"))
        self.provider = Provider()
        self.preview = SyntheticPreview(provider=self.provider, crosswalk=lambda: self.manifest, clock=lambda: NOW)
        self.addCleanup(self.preview.close)

    def app(self, mode="synthetic_preview", **config):
        with patch.dict(os.environ, {"TECHWISEE_COLLECTOR_PRICING": mode, "TECHWISEE_STORAGE_BACKEND": "memory",
                                     "TECHWISEE_CATALOGUE_MODE": "default", "TECHWISEE_CATALOGUE_PREVIEW": "",
                                     **config}, clear=False):
            return create_app(collector_preview=self.preview if mode == "synthetic_preview" else None)

    def rows(self):
        return reviewed_rows(self.manifest, NOW)

    def test_flag_off_parity_and_missing_dependency(self):
        with patch("backend.integration.price_provider.import_module", side_effect=ImportError):
            ordinary = self.app("off").test_client()
            self.assertEqual(ordinary.get("/api/health").status_code, 200)
            self.assertEqual(ordinary.post(RECOMMEND, json={}).status_code, 404)
            enabled = self.app().test_client()
            for path in ("/api/categories", "/api/products?limit=5", "/api/search?q=ThinkPad", "/api/price-radar"):
                self.assertEqual(ordinary.get(path).json, enabled.get(path).json)
            payload = {"category_id": "laptops", "answers": {"usage": "programming"}}
            self.assertEqual(ordinary.post("/api/recommend", json=payload).json,
                             enabled.post("/api/recommend", json=payload).json)
            self.assertEqual(enabled.get("/api/products/fixture-laptop-a").status_code, 404)
            self.assertEqual(self.provider.calls, [])

    def test_contradictory_flags_and_nonloopback_fail_closed(self):
        with self.assertRaises(ValueError):
            self.app("real")
        with self.assertRaises(ValueError):
            self.app(TECHWISEE_STORAGE_BACKEND="postgres")
        with self.assertRaises(ValueError):
            self.app(TECHWISEE_CATALOGUE_MODE="real_only")
        with self.assertRaises(ValueError):
            self.app(TECHWISEE_CATALOGUE_PREVIEW="research")
        client = self.app().test_client()
        for config in ({"REMOTE_ADDR": "192.0.2.1"}, {"HTTP_HOST": "test.example"}):
            response = client.post(RECOMMEND, json={"category_id": "laptops"}, environ_overrides=config)
            self.assertEqual(response.status_code, 403)
        self.assertEqual(self.provider.calls, [])

    def test_exact_identity_duplicate_suffix_region_seller_and_market(self):
        self.assertEqual(len(self.rows()), 2)
        row = self.manifest["entries"][0]
        original = deepcopy(row)
        for name, value in (("mpn", "FIX-LAPTOP-IN-SHORT"), ("market", "US"), ("gtin", "00000000000000")):
            row["observed"][name] = value
            with self.assertRaises(ValueError):
                self.rows()
            row.update(deepcopy(original))
        row["listing"]["seller_id"] = ""
        with self.assertRaises(ValueError):
            self.rows()
        row.update(deepcopy(original))
        self.manifest["entries"].append(deepcopy(row))
        self.assertNotIn(row["product_id"], self.rows())

    def test_freshness_boundaries_and_price_redaction(self):
        key = self.rows()["fixture-laptop-a"]["listing"]
        for age, state in ((timedelta(hours=12, microseconds=-1), "fresh"), (timedelta(hours=12), "stale_usable"),
                           (timedelta(hours=48), "stale_usable"), (timedelta(hours=48, microseconds=1), "expired")):
            result = project(quote(key, age), key, NOW)
            self.assertEqual(result["freshness"], state)
            self.assertEqual(result["price"], None if state == "expired" else "799.51")
            self.assertIsNone(result["purchase_link"])
            self.assertFalse(result["strict_budget_eligible"])
            self.assertNotIn("source_permissions", result)

    def test_wrong_price_proof_missing_provisional_and_earlier_expiry(self):
        key = self.rows()["fixture-laptop-a"]["listing"]
        for fields in ({"currency": "USD"}, {"seller": "unmatched"}, {"synthetic": False}, {"price": 1.23},
                       {"price": "19.123"}, {"verification": "verified_current"}, {"freshness": []},
                       {"unavailable_reason": "permission_denied"}, {"freshness": "expired"}):
            self.assertIsNone(project(quote(key, **fields), key, NOW)["price"])
        self.assertEqual(project(quote(key, timedelta(seconds=-1)), key, NOW)["unavailable_reason"], "future_observation")
        self.assertEqual(project(quote(key), key, NOW, allow_history=True)["price_movement"], "unchanged")

    def test_revocation_and_expiry_rechecked_after_provider(self):
        def change(key):
            row = next(item for item in self.manifest["entries"] if item["listing"]["configuration_id"] == key.configuration_id)
            row["review"]["expires_at"] = NOW.isoformat()
            return quote(key)
        self.provider.responder = change
        prices = self.preview.prices(list(self.rows().values()), "comparison")
        self.assertTrue(all(p["unavailable_reason"] == "permission_denied" and p["price"] is None for p in prices.values()))
        self.assertEqual(self.rows(), {})

    def test_comparison_uses_existing_engine_and_private_quotes(self):
        response = self.app().test_client().post(COMPARE, json={"product_ids": ["fixture-laptop-a", "fixture-laptop-b"]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertIn("rows", response.json["comparison"])
        self.assertEqual(response.json["prices"]["fixture-laptop-a"]["price"], "799.51")
        self.assertNotIn("source_permissions", response.get_data(as_text=True))

    def test_recommendations_bound_lookup_and_exclude_strict_budgets(self):
        for index in range(2, 8):
            row = deepcopy(self.manifest["entries"][0])
            row["product_id"] += str(index)
            for field in ("catalogue", "observed"):
                row[field]["mpn"] += str(index)
            row["listing"]["configuration_id"] = sha256(str(index).encode()).hexdigest()
            row["listing"]["listing_id"] += str(index)
            self.manifest["entries"].append(row)
        response = self.app().test_client().post(RECOMMEND, json={
            "category_id": "laptops", "answers": {"budget": 1000, "usage": "programming"}, "mandatory_flags": {"budget": True}})
        self.assertEqual(response.status_code, 200)
        result = response.json
        self.assertEqual(len(result["prices"]), 5)
        self.assertEqual(len(self.provider.calls), 5)
        self.assertTrue(result["strict_budget_requested"])
        self.assertEqual(result["budget_eligible_ids"], [])
        self.assertFalse(result["priced_catalogue"])
        self.assertTrue(all(not item["strict_budget_eligible"] for item in result["prices"].values()))

    def test_unavailable_provider_isolated(self):
        def fail(_):
            raise OSError("private path should not be exposed")
        self.provider.responder = fail
        response = self.app().test_client().post(COMPARE, json={"product_ids": ["fixture-laptop-a", "fixture-laptop-b"]})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(all(p["unavailable_reason"] == "provider_unavailable" for p in response.json["prices"].values()))
        self.assertNotIn("private path", response.get_data(as_text=True))

    def test_saturation_and_bounded_wait_are_explicit(self):
        active, release = Event(), Event()
        def hold(key):
            active.set()
            release.wait(2)
            return quote(key)
        batch = BoundedProvider(Provider(hold), seconds=0.2)
        key = self.rows()["fixture-laptop-a"]["listing"]
        outcomes = []
        thread = Thread(target=lambda: outcomes.append(batch.lookup([key], "comparison")))
        thread.start()
        try:
            self.assertTrue(active.wait(1))
            self.assertEqual(batch.lookup([key], "comparison"), ({}, "queue_full"))
            thread.join(1)
            self.assertEqual(outcomes, [({}, "timeout")])
        finally:
            release.set()
            thread.join(1)
            batch.close()

    def test_end_to_end_existing_collector_cache(self):
        root = os.environ.get("TECHWISEE_STAGE6B_TEST_COLLECTOR_ROOT")
        if not root:
            self.skipTest("No local collector fixture workspace configured")
        root = Path(root)
        with patch.object(sys, "path", [*sys.path, str(root / ".venv/Lib/site-packages")]):
            provider = LocalCollector(root, lambda: NOW)
            try:
                key = self.rows()["fixture-laptop-a"]["listing"]
                raw = provider.lookup(key, "comparison")
                self.assertEqual(project(raw, key, NOW)["price"], "105499.00")
            finally:
                provider.close()


class ExchangeTests(TestCase):
    def setUp(self):
        root = os.environ.get("TECHWISEE_STAGE6B_TEST_COLLECTOR_ROOT")
        if root:
            path = Path(root) / "tests/fixtures/stage6b/catalogue.json"
        else:
            path = IDENTITIES.parent / "catalogue.json"
        self.fixture = json.loads(path.read_text(encoding="utf-8"))
        self.work = TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.path = Path(self.work.name) / "envelope.json"

    def write(self, **overrides):
        data = json.dumps(self.fixture, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        envelope = {"schema_version": 1, "payload_sha256": sha256(data).hexdigest(), "payload": self.fixture, **overrides}
        self.path.write_text(json.dumps(envelope), encoding="utf-8")

    def test_raw_qualifiers_and_fractional_specs_preserved(self):
        self.write()
        result = review_fixture(self.path)
        self.assertEqual((result["can_stage"], result["can_activate"], result["techwisee_dry_run_records"]), (0, 0, 1))
        monitor, camera, laptop = result["records"]
        self.assertEqual(monitor["fields"]["size_in"]["normalized"], 23.8)
        self.assertEqual(monitor["fields"]["size_in"]["review_status"], "private_schema_match")
        self.assertEqual(camera["fields"]["video_modes"]["raw"][0]["crop"], "APS-C")
        self.assertIsNone(camera["fields"]["video_label"]["normalized"])
        self.assertEqual(laptop["fields"]["ram_gb"]["review_status"], "measurement_scope_held")
        self.assertEqual(laptop["fields"]["storage_gb"]["state"], "multiple_options")
        self.assertFalse(laptop["fields"]["is_upgradeable"]["normalized"])
        self.assertTrue(all(not row["exact_configuration_promoted"] for row in result["records"]))

    def test_bad_hash_and_flags_rejected(self):
        self.write(payload_sha256="0"*64)
        with self.assertRaisesRegex(ValueError, "Digest"):
            review_fixture(self.path)
        with self.assertRaises(SystemExit):
            external_cli(["--collector-observations", str(self.path), "--synthetic-review", "--stage", "--target-db", "test"])

    def test_bad_scope_and_malformed_rows_rejected(self):
        self.fixture["records"][0]["fields"][0]["identity_scope"] = "exact_variant"
        self.write()
        with self.assertRaisesRegex(ValueError, "scope"):
            review_fixture(self.path)
        self.path.write_bytes(b" " * (512 * 1024 + 1))
        with self.assertRaisesRegex(ValueError, "size"):
            review_fixture(self.path)
