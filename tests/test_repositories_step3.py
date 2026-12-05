"""
Phase 2.2 Step 3 Repository Contract, Injection, Batch Efficiency & Parity Tests.

Covers:
1. ProductRepository, OfferRepository, and PriceHistoryRepository contracts.
2. Defensive copying / mutation isolation on all returned objects.
3. Quarantine exclusions & chronological / date-range / retailer filtering.
4. Explicit invalid-query vs data-source-unavailable error handling (engine + HTTP).
5. Isolated synthetic dataset execution via injected repositories (zero global catalog bleed).
6. Batch retrieval efficiency (no N+1 query loops across engines).
7. Production code architectural guard (zero direct legacy catalog/radar/history imports).
8. Step 2C parity preservation under repository abstraction.
"""

from copy import deepcopy
from datetime import date
import glob
import os
import re
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import create_app
from step2b_baseline_fixtures import STEP2C_EXPECTED_BASELINES
from step3_parity_fixtures import FROZEN_PARITY_DATE, STEP3_PARITY_FIXTURES
from backend.data.catalog_migration import build_canonical_product
from backend.engine.budget_policy import resolve_effective_price
from backend.engine.comparator import compare_products
from backend.engine.discoveries import get_todays_discoveries
from backend.engine.price_radar import get_price_radar_for_product, list_price_radar_highlights
from backend.engine.price_timing import predict_best_time_to_buy
from backend.engine.recommender import ALGORITHM_VERSION, recommend_products
from backend.engine.search import search_catalog
from backend.repositories import (
    DataSourceUnavailableError,
    InMemoryOfferRepository,
    InMemoryPriceHistoryRepository,
    InMemoryProductRepository,
    InvalidRepositoryQueryError,
    OfferRepository,
    PriceHistoryRepository,
    ProductRepository,
    RepositoryContainer,
    create_default_repositories,
    override_repositories,
)


def _build_synthetic_dataset():
    p1 = build_canonical_product(
        pid="syn-lap-alpha",
        category="laptops",
        brand="TestBrand",
        model="AlphaBook 14",
        price=72000,
        rating=4.8,
        reviews=85,
        description="Synthetic laptop for repository isolation tests",
        objective_specs={
            "processor": "Demo CPU X",
            "ram_gb": 16,
            "storage_gb": 512,
            "gpu": "Demo Integrated",
            "display_label": "14\" OLED",
            "display_size_in": 14.0,
            "refresh_hz": 120,
            "battery_hours": 12.0,
            "weight_kg": 1.25,
            "is_oled_or_wide_gamut": True,
            "is_quiet": True,
            "is_upgradeable": False,
        },
        scores={"cpu_score": 8.8, "gpu_score": 6.2, "display_score": 9.1, "portability_score": 9.0},
        highlights=["Synthetic highlight 1", "Light 1.25 kg chassis"],
        caveats=["Memory soldered at purchase"],
    )
    p2 = build_canonical_product(
        pid="syn-lap-beta",
        category="laptops",
        brand="OtherBrand",
        model="BetaWork 16",
        price=66000,
        rating=4.5,
        reviews=40,
        description="Synthetic budget laptop",
        objective_specs={
            "processor": "Demo CPU Y",
            "ram_gb": 16,
            "storage_gb": 512,
            "gpu": "Demo Integrated",
            "display_label": "16\" IPS",
            "display_size_in": 16.0,
            "refresh_hz": 60,
            "battery_hours": 8.0,
            "weight_kg": 1.9,
            "is_oled_or_wide_gamut": False,
            "is_quiet": False,
            "is_upgradeable": True,
        },
        scores={"cpu_score": 7.6, "gpu_score": 5.0, "display_score": 7.4, "portability_score": 6.8},
        highlights=["User-upgradeable storage"],
        caveats=["Heavier 1.9 kg build"],
    )
    active_offers = {
        "syn-lap-alpha": {
            "variant_label": "16 GB · 512 GB · Alpha",
            "offers": [
                {
                    "retailer": "SynthStore",
                    "price": 68500,
                    "original_price": 72000,
                    "discount_verified": True,
                    "listing_url": "https://example.com/synth",
                    "availability": "In Stock",
                    "last_verified": "2026-12-03",
                    "is_demo": False,
                    "data_origin": "external",
                    "offer_verification": "verified",
                },
                {
                    "retailer": "StaleStore",
                    "price": 64000,
                    "original_price": None,
                    "discount_verified": False,
                    "listing_url": "https://example.com/stale",
                    "availability": "In Stock",
                    "last_verified": "2026-09-01",
                    "is_demo": False,
                    "data_origin": "external",
                    "offer_verification": "stale",
                },
                {
                    "retailer": "EmptyShelf",
                    "price": 65000,
                    "original_price": None,
                    "discount_verified": False,
                    "listing_url": "https://example.com/oos",
                    "availability": "Out of Stock",
                    "last_verified": "2026-12-03",
                    "is_demo": False,
                    "data_origin": "external",
                    "offer_verification": "unavailable",
                },
            ],
        }
    }
    quarantined_offers = {
        "syn-lap-beta": {
            "product_id": "syn-lap-beta",
            "status": "quarantined",
            "conflict_type": "variant_spec_mismatch",
            "conflicting_fields": ["ram_gb"],
            "conflict_reason": "Synthetic 8 GB offer conflicts with 16 GB catalog spec.",
            "quarantined_at": "2026-12-04T00:00:00+05:30",
            "data_origin": "external",
            "original_entry": {
                "variant_label": "8 GB conflict variant",
                "offers": [
                    {
                        "retailer": "ConflictShop",
                        "price": 59990,
                        "original_price": None,
                        "discount_verified": False,
                        "listing_url": "https://example.com/conflict",
                        "availability": "In Stock",
                        "last_verified": "2026-12-03",
                        "is_demo": False,
                        "data_origin": "external",
                        "offer_verification": "verified",
                    }
                ],
            },
        }
    }
    # Deliberately out-of-order raw observations to confirm repository chronological sort
    active_history = {
        "syn-lap-alpha": [
            {"year": 2026, "month": 11, "price": 69990, "retailer": "SynthStore", "data_origin": "external", "verification_status": "verified"},
            {"year": 2025, "month": 12, "price": 72000, "retailer": "SynthStore", "data_origin": "external", "verification_status": "verified"},
            {"year": 2026, "month": 1, "price": 73000, "retailer": "OtherStore", "data_origin": "external", "verification_status": "unverified"},
            {"year": 2026, "month": 4, "price": 71500, "retailer": "SynthStore", "data_origin": "external", "verification_status": "verified"},
            {"year": 2026, "month": 7, "price": 67500, "retailer": "SynthStore", "data_origin": "external", "verification_status": "verified"},
            {"year": 2026, "month": 10, "price": 68500, "retailer": "SynthStore", "data_origin": "external", "verification_status": "verified"},
        ]
    }
    quarantined_history = {
        "syn-lap-beta": {
            "product_id": "syn-lap-beta",
            "status": "quarantined",
            "conflict_type": "ambiguous_variant_history",
            "conflict_reason": "Variant uncertain for historical observations.",
            "quarantined_at": "2026-12-04T00:00:00+05:30",
            "data_origin": "demo",
            "history": [{"year": 2026, "month": 1, "price": 65000}],
        }
    }
    return RepositoryContainer(
        products=InMemoryProductRepository([p1, p2], data_source="Synthetic Store", data_origin="external", is_demo_data=False),
        offers=InMemoryOfferRepository(
            active_offers,
            quarantined_offers,
            product_categories={"syn-lap-alpha": "laptops", "syn-lap-beta": "laptops"},
            disclosure="Synthetic offer feed",
        ),
        price_history=InMemoryPriceHistoryRepository(active_history, quarantined_history, data_origin="external"),
    )


class CountingProductRepo:
    """Thin spy wrapper tracking repository method call counts."""

    def __init__(self, inner: ProductRepository) -> None:
        self._inner = inner
        self.calls: dict[str, int] = {}

    def _hit(self, name: str) -> None:
        self.calls[name] = self.calls.get(name, 0) + 1

    def get_metadata(self):
        self._hit("get_metadata")
        return self._inner.get_metadata()

    def get_by_id(self, product_id: str, *, include_legacy_specs: bool = True):
        self._hit("get_by_id")
        return self._inner.get_by_id(product_id, include_legacy_specs=include_legacy_specs)

    def get_by_ids(self, product_ids, *, include_legacy_specs: bool = True):
        self._hit("get_by_ids")
        return self._inner.get_by_ids(product_ids, include_legacy_specs=include_legacy_specs)

    def list_by_category(self, category_id: str, **kwargs):
        self._hit("list_by_category")
        return self._inner.list_by_category(category_id, **kwargs)

    def list_all(self, **kwargs):
        self._hit("list_all")
        return self._inner.list_all(**kwargs)

    def count(self, **kwargs):
        self._hit("count")
        return self._inner.count(**kwargs)

    def get_category_counts(self):
        self._hit("get_category_counts")
        return self._inner.get_category_counts()

    def get_brands_by_category(self, category_id: str):
        self._hit("get_brands_by_category")
        return self._inner.get_brands_by_category(category_id)


class CountingOfferRepo:
    def __init__(self, inner: OfferRepository) -> None:
        self._inner = inner
        self.calls: dict[str, int] = {}

    def _hit(self, name: str) -> None:
        self.calls[name] = self.calls.get(name, 0) + 1

    def get_disclosure(self):
        self._hit("get_disclosure")
        return self._inner.get_disclosure()

    def get_variant_offers(self, product_id: str, **kwargs):
        self._hit("get_variant_offers")
        return self._inner.get_variant_offers(product_id, **kwargs)

    def get_offers_by_product_ids(self, product_ids, **kwargs):
        self._hit("get_offers_by_product_ids")
        return self._inner.get_offers_by_product_ids(product_ids, **kwargs)

    def list_active_variant_entries(self, **kwargs):
        self._hit("list_active_variant_entries")
        return self._inner.list_active_variant_entries(**kwargs)

    def get_quarantined_entry(self, product_id: str):
        self._hit("get_quarantined_entry")
        return self._inner.get_quarantined_entry(product_id)

    def get_quarantined_by_product_ids(self, product_ids):
        self._hit("get_quarantined_by_product_ids")
        return self._inner.get_quarantined_by_product_ids(product_ids)

    def count_active_variants(self):
        self._hit("count_active_variants")
        return self._inner.count_active_variants()

    def count_quarantined_variants(self):
        self._hit("count_quarantined_variants")
        return self._inner.count_quarantined_variants()


class CountingHistoryRepo:
    def __init__(self, inner: PriceHistoryRepository) -> None:
        self._inner = inner
        self.calls: dict[str, int] = {}

    def _hit(self, name: str) -> None:
        self.calls[name] = self.calls.get(name, 0) + 1

    def get_history(self, product_id: str, **kwargs):
        self._hit("get_history")
        return self._inner.get_history(product_id, **kwargs)

    def get_histories_by_product_ids(self, product_ids, **kwargs):
        self._hit("get_histories_by_product_ids")
        return self._inner.get_histories_by_product_ids(product_ids, **kwargs)

    def get_quarantined_history(self, product_id: str):
        self._hit("get_quarantined_history")
        return self._inner.get_quarantined_history(product_id)

    def get_quarantined_by_product_ids(self, product_ids):
        self._hit("get_quarantined_by_product_ids")
        return self._inner.get_quarantined_by_product_ids(product_ids)

    def count_active_series(self):
        self._hit("count_active_series")
        return self._inner.count_active_series()

    def count_quarantined_series(self):
        self._hit("count_quarantined_series")
        return self._inner.count_quarantined_series()


class Step3RepositoryTests(unittest.TestCase):
    def test_product_repository_contract_filtering_pagination_and_isolation(self):
        repos = create_default_repositories()
        p_repo = repos.products
        self.assertIsInstance(p_repo, ProductRepository)
        self.assertEqual(p_repo.count(), 126)

        # Deterministic ordering & pagination
        all_laptops = p_repo.list_by_category("laptops")
        self.assertEqual(len(all_laptops), 12)
        page1 = p_repo.list_by_category("laptops", offset=0, limit=5)
        page2 = p_repo.list_by_category("laptops", offset=5, limit=5)
        self.assertEqual([p["id"] for p in page1 + page2], [p["id"] for p in all_laptops[:10]])

        # Brand & max_price filters, empty category returns []
        apple_laps = p_repo.list_by_category("laptops", brand="apple")
        self.assertTrue(len(apple_laps) >= 2 and all(p["brand"] == "Apple" for p in apple_laps))
        self.assertEqual(p_repo.list_by_category("nonexistent_category"), [])
        self.assertIsNone(p_repo.get_by_id("unknown-product-id"))

        # Batch lookup omits unknown keys cleanly
        batch = p_repo.get_by_ids(["lap-air-m3-13", "missing-id", "hp-ath-m50x"])
        self.assertEqual(set(batch.keys()), {"lap-air-m3-13", "hp-ath-m50x"})

        # Canonical-only mode omits derived legacy specs dict while keeping canonical objects
        canon_only = p_repo.get_by_id("hp-ath-m50x", include_legacy_specs=False)
        assert canon_only
        self.assertNotIn("specs", canon_only)
        self.assertFalse(canon_only["capabilities"]["is_battery_powered"])
        self.assertEqual(canon_only["spec_field_states"]["battery_hours"], "not_applicable")

        # Mutation isolation: mutating returned product MUST NOT affect repository state
        mutated = p_repo.get_by_id("lap-zenbook-14")
        assert mutated
        mutated["specs"]["ram_gb"] = 999
        mutated["objective_specs"]["storage_gb"] = 128
        mutated["evaluations"]["scores"]["cpu_score"] = 0.0
        mutated["highlights"].append("CORRUPTED")

        fresh = p_repo.get_by_id("lap-zenbook-14")
        assert fresh
        self.assertEqual(fresh["specs"]["ram_gb"], 16)
        self.assertEqual(fresh["objective_specs"]["storage_gb"], 1024)
        self.assertGreater(fresh["evaluations"]["scores"]["cpu_score"], 5.0)
        self.assertNotIn("CORRUPTED", fresh["highlights"])

    def test_offer_and_price_history_repository_contracts_and_quarantines(self):
        repos = create_default_repositories()
        o_repo = repos.offers
        h_repo = repos.price_history
        self.assertIsInstance(o_repo, OfferRepository)
        self.assertIsInstance(h_repo, PriceHistoryRepository)

        # Quarantined offer entries excluded by default, inspectable explicitly
        self.assertIsNone(o_repo.get_variant_offers("lap-zenbook-14"))
        self.assertIsNone(o_repo.get_variant_offers("lap-pavilion-aero"))
        self.assertIsNotNone(o_repo.get_quarantined_entry("lap-zenbook-14"))
        q_bundle = o_repo.get_variant_offers("lap-zenbook-14", include_quarantined=True)
        assert q_bundle
        self.assertTrue(q_bundle["is_quarantined"])
        self.assertEqual(len(q_bundle["offers"]), 4)
        self.assertEqual(o_repo.count_active_variants(), 22)
        self.assertEqual(o_repo.count_quarantined_variants(), 2)

        # Unavailable filtering inside OfferRepository
        mic_all = o_repo.get_variant_offers("mic-shure-mv7plus")
        mic_avail_only = o_repo.get_variant_offers("mic-shure-mv7plus", include_unavailable=False)
        assert mic_all and mic_avail_only
        self.assertGreater(len(mic_all["offers"]), len(mic_avail_only["offers"]))

        # Mutation isolation on OfferRepository
        mic_all["offers"][0]["price"] = 1
        self.assertNotEqual(o_repo.get_variant_offers("mic-shure-mv7plus")["offers"][0]["price"], 1)  # type: ignore[index]

        # PriceHistoryRepository chronological order, empty unknown, honest missing retailer, quarantine exclusion
        self.assertEqual(h_repo.get_history("lap-zenbook-14"), [])
        self.assertIsNotNone(h_repo.get_quarantined_history("lap-zenbook-14"))
        self.assertEqual(h_repo.get_history("kb-keychron-q1-max"), [])

        air_hist = h_repo.get_history("lap-air-m3-13")
        self.assertEqual(len(air_hist), 12)
        ym = [(p["year"], p["month"]) for p in air_hist]
        self.assertEqual(ym, sorted(ym))
        # Existing demo monthly series has no retailer identity; must preserve None rather than invent
        self.assertIsNone(air_hist[0]["retailer"])
        self.assertEqual(air_hist[0]["currency"], "INR")
        self.assertEqual(h_repo.get_history("lap-air-m3-13", retailer="Amazon India"), [])

        # Date range filtering
        q3_hist = h_repo.get_history("lap-air-m3-13", start_date="2026-07-01", end_date="2026-09-30")
        self.assertEqual([(p["year"], p["month"]) for p in q3_hist], [(2026, 7), (2026, 8), (2026, 9)])

    def test_synthetic_repository_isolation_filtering_and_dependency_injection(self):
        syn = _build_synthetic_dataset()

        # Verify offer verification/stale/unavailable filter flags directly
        only_verified = syn.offers.get_variant_offers(
            "syn-lap-alpha", include_unavailable=False, include_stale=False, include_unverified=False
        )
        assert only_verified
        self.assertEqual([o["retailer"] for o in only_verified["offers"]], ["SynthStore"])

        # Verify history retailer, chronological sort, & date range on synthetic repo
        alpha_hist = syn.price_history.get_history("syn-lap-alpha")
        self.assertEqual([(h["year"], h["month"]) for h in alpha_hist], sorted((h["year"], h["month"]) for h in alpha_hist))
        synth_retailer_hist = syn.price_history.get_history("syn-lap-alpha", retailer="SynthStore")
        self.assertEqual(len(synth_retailer_hist), 5)

        # Entire stack runs strictly on synthetic dataset with zero leak from global 126 catalog.
        # Patch legacy catalog/radar/history globals to raise immediately if any engine falls back to globals.
        def _forbid_global(*_args, **_kwargs):
            raise AssertionError("Global legacy data store accessed during isolated repository run!")

        with (
            patch("backend.data.catalog.get_product_by_id", side_effect=_forbid_global),
            patch("backend.data.catalog.get_products_by_category", side_effect=_forbid_global),
            patch("backend.data.price_radar.get_radar_entry", side_effect=_forbid_global),
            patch("backend.data.price_history.get_price_history", side_effect=_forbid_global),
            override_repositories(syn),
        ):
            self.assertIsNone(syn.products.get_by_id("lap-air-m3-13"))
            rec = recommend_products("laptops", {"usage": "programming", "budget": 70000}, {"budget": True}, as_of_date="2026-12-04")
            self.assertEqual(rec["total_catalog_count"], 2)
            # syn-lap-alpha reference is 72k, BUT fresh verified external SynthStore offer is 68.5k <= 70k strict!
            self.assertEqual([r["id"] for r in rec["recommendations"]], ["syn-lap-alpha", "syn-lap-beta"])
            self.assertEqual(rec["recommendations"][0]["effective_price"], 68500.0)

            s_res = search_catalog("AlphaBook")
            self.assertEqual([p["id"] for p in s_res["exact_matches"]], ["syn-lap-alpha"])
            self.assertFalse(s_res["is_demo_data"])
            s_cat = search_catalog("MacBook")
            self.assertTrue(s_cat["exact_matches"] and all(p["id"].startswith("syn-") for p in s_cat["exact_matches"]))
            self.assertEqual(search_catalog("iPhone 16 Pro")["exact_matches"], [])

            comp = compare_products("syn-lap-alpha", "syn-lap-beta")
            self.assertEqual(comp["product_a"]["id"], "syn-lap-alpha")
            with self.assertRaises(ValueError):
                compare_products("lap-air-m3-13", "lap-zenbook-14")

            disc = get_todays_discoveries()
            self.assertGreater(len(disc["featured_mix"]), 0)
            self.assertFalse(disc["is_demo_data"])
            for entry in disc["featured_mix"]:
                self.assertTrue(entry["product"]["id"].startswith("syn-"))

            # Beta is quarantined -> Price Radar and price history remain safely excluded
            beta_prod = syn.products.get_by_id("syn-lap-beta")
            assert beta_prod
            self.assertTrue(get_price_radar_for_product(beta_prod)["is_quarantined"])
            self.assertTrue(predict_best_time_to_buy(beta_prod)["is_history_quarantined"])

        # Also test create_app(synthetic) Flask app factory completely isolated
        with (
            patch("backend.data.catalog.get_product_by_id", side_effect=_forbid_global),
            patch("backend.data.catalog.get_products_by_category", side_effect=_forbid_global),
        ):
            syn_app = create_app(syn)
            client = syn_app.test_client()
            health = client.get("/api/health").get_json()
            self.assertEqual(health["total_products"], 2)
            self.assertEqual(health["data_source"], "Synthetic Store")
            self.assertEqual(health["data_origin"], "external")
            self.assertEqual(client.get("/api/products").get_json()["total"], 2)
            self.assertEqual(client.get("/api/products/lap-air-m3-13").status_code, 404)
            r_global_comp = client.post("/api/compare", json={"product_a_id": "lap-air-m3-13", "product_b_id": "lap-zenbook-14"})
            self.assertEqual(r_global_comp.status_code, 400)

    def test_product_repository_max_price_never_substitutes_effective_price_policy(self):
        # Verify ProductRepository.max_price filters strictly on stored catalog `price`,
        # whereas recommend_products loads unscoped category candidates and enforces
        # budget_policy.resolve_effective_price() (fresh verified offer at 68,500 <= 70,000).
        syn = _build_synthetic_dataset()
        ref_only = syn.products.list_by_category("laptops", max_price=70000)
        self.assertEqual([p["id"] for p in ref_only], ["syn-lap-beta"])  # Alpha reference is 72,000

        rec = recommend_products(
            "laptops",
            {"usage": "programming", "budget": 70000},
            {"budget": True},
            as_of_date="2026-12-04",
            repositories=syn,
        )
        self.assertEqual([r["id"] for r in rec["recommendations"]], ["syn-lap-alpha", "syn-lap-beta"])
        self.assertEqual(rec["recommendations"][0]["effective_price"], 68500.0)
        self.assertTrue(rec["recommendations"][0]["price_resolution"]["is_verified_offer"])

    def test_repository_error_handling_vs_missing_records(self):
        repos = create_default_repositories()

        # Invalid identifiers and parameters must raise InvalidRepositoryQueryError cleanly
        for bad_id in ("", "   ", None, 123):
            with self.assertRaises(InvalidRepositoryQueryError):
                repos.products.get_by_id(bad_id)  # type: ignore[arg-type]
            with self.assertRaises(InvalidRepositoryQueryError):
                repos.offers.get_variant_offers(bad_id)  # type: ignore[arg-type]
            with self.assertRaises(InvalidRepositoryQueryError):
                repos.price_history.get_history(bad_id)  # type: ignore[arg-type]

        with self.assertRaises(InvalidRepositoryQueryError):
            repos.products.list_by_category("laptops", offset=-1)
        with self.assertRaises(InvalidRepositoryQueryError):
            repos.products.list_by_category("laptops", limit=0)
        with self.assertRaises(InvalidRepositoryQueryError):
            repos.products.list_all(max_price=-100)
        with self.assertRaises(InvalidRepositoryQueryError):
            repos.price_history.get_history("lap-air-m3-13", start_date="2026-10-01", end_date="2026-05-01")
        with self.assertRaises(InvalidRepositoryQueryError):
            repos.price_history.get_history("lap-air-m3-13", start_date="not-a-date")

        # Unavailable data source fails cleanly without converting failures into empty results
        down_repos = RepositoryContainer(
            products=InMemoryProductRepository([], available=False),
            offers=InMemoryOfferRepository({}, {}, available=False),
            price_history=InMemoryPriceHistoryRepository({}, {}, available=False),
        )
        with self.assertRaises(DataSourceUnavailableError):
            down_repos.products.get_by_id("lap-air-m3-13")
        with self.assertRaises(DataSourceUnavailableError):
            down_repos.offers.list_active_variant_entries()
        with self.assertRaises(DataSourceUnavailableError):
            down_repos.price_history.get_history("lap-air-m3-13")

        down_app = create_app(down_repos)
        down_client = down_app.test_client()
        r_down = down_client.get("/api/products")
        self.assertEqual(r_down.status_code, 503)
        self.assertIn("error", r_down.get_json())
        self.assertNotIn("Traceback", r_down.get_data(as_text=True))

        # Normal app returns 400 cleanly for invalid pagination parameters on /api/products
        ok_client = create_app().test_client()
        r_bad_page = ok_client.get("/api/products?offset=-1")
        self.assertEqual(r_bad_page.status_code, 400)
        self.assertIn("error", r_bad_page.get_json())

    def test_batch_operations_avoid_n_plus_1_repository_calls(self):
        base = create_default_repositories()
        spied = RepositoryContainer(
            products=CountingProductRepo(base.products),
            offers=CountingOfferRepo(base.offers),
            price_history=CountingHistoryRepo(base.price_history),
        )

        recommend_products("laptops", {"usage": "programming", "budget": "under_150k"}, {"budget": True}, repositories=spied)
        self.assertEqual(spied.products.calls.get("list_by_category"), 1)
        self.assertEqual(spied.offers.calls.get("get_offers_by_product_ids"), 1)
        self.assertEqual(spied.offers.calls.get("get_variant_offers", 0), 0)

        spied.products.calls.clear()
        compare_products("lap-air-m3-13", "lap-zenbook-14", repositories=spied)
        self.assertEqual(spied.products.calls.get("get_by_ids"), 1)
        self.assertEqual(spied.products.calls.get("get_by_id", 0), 0)

        spied.products.calls.clear()
        spied.offers.calls.clear()
        search_catalog("iPhone 16 Pro", repositories=spied)
        self.assertEqual(spied.products.calls.get("list_all"), 1)
        self.assertEqual(spied.products.calls.get("list_by_category", 0), 0)
        self.assertLessEqual(spied.offers.calls.get("get_offers_by_product_ids", 0), 1)
        self.assertEqual(spied.offers.calls.get("get_variant_offers", 0), 0)

        spied.products.calls.clear()
        spied.offers.calls.clear()
        all_radar = list_price_radar_highlights(repositories=spied)
        self.assertEqual(spied.offers.calls.get("list_active_variant_entries"), 1)
        self.assertEqual(spied.products.calls.get("get_by_ids"), 1)
        self.assertEqual(spied.products.calls.get("get_by_id", 0), 0)
        self.assertEqual(spied.offers.calls.get("get_variant_offers", 0), 0)
        self.assertEqual(spied.offers.calls.get("count_active_variants"), 1)
        with patch.object(
            spied.offers, "list_active_variant_entries", wraps=spied.offers.list_active_variant_entries,
        ) as active_entries:
            scoped = list_price_radar_highlights("laptops", repositories=spied)
        active_entries.assert_called_once_with(category_ids=["laptops"])
        self.assertEqual(scoped["total_catalog_covered"], all_radar["total_catalog_covered"])
        self.assertEqual(scoped["items"], [item for item in all_radar["items"] if item["product"]["category"] == "laptops"])

        spied.products.calls.clear()
        spied.offers.calls.clear()
        spied.price_history.calls.clear()
        with (
            patch.object(spied.offers, "get_offers_by_product_ids", wraps=spied.offers.get_offers_by_product_ids) as offers,
            patch.object(spied.price_history, "get_histories_by_product_ids", wraps=spied.price_history.get_histories_by_product_ids) as histories,
        ):
            discoveries = get_todays_discoveries(repositories=spied)
            candidates = offers.call_args.args[0]
            self.assertEqual(candidates, histories.call_args.args[0])
            self.assertLess(len(candidates), base.products.count())
            self.assertEqual(len(candidates), len(set(candidates)))
            self.assertTrue({
                item["product"]["id"] for picks in discoveries["buckets"].values() for item in picks
            }.issubset(candidates))
        self.assertEqual(spied.products.calls.get("list_all"), 1)
        self.assertEqual(spied.offers.calls.get("get_offers_by_product_ids"), 1)
        self.assertEqual(spied.price_history.calls.get("get_histories_by_product_ids"), 1)
        self.assertEqual(spied.offers.calls.get("get_variant_offers", 0), 0)
        self.assertEqual(spied.price_history.calls.get("get_history", 0), 0)

    def test_no_direct_legacy_data_imports_in_production_engines_or_app(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        targets = [os.path.join(root, "app.py")] + glob.glob(os.path.join(root, "backend", "engine", "*.py"))
        forbidden = re.compile(r"^\s*(?:from|import)\s+backend\.data\.(catalog|price_radar|price_history)\b", re.MULTILINE)
        for path in targets:
            with open(path, encoding="utf-8") as fh:
                content = fh.read()
            self.assertIsNone(
                forbidden.search(content),
                f"Production consumer {os.path.basename(path)} directly imports legacy data store!",
            )

    def test_step2c_parity_preserved_through_repository_abstraction(self):
        repos = create_default_repositories()
        client = create_app(repos).test_client()

        health = client.get("/api/health").get_json()
        self.assertEqual(health["recommender_version"], ALGORITHM_VERSION)
        self.assertEqual(health["total_products"], 126)

        # 1. All 16 Step 2C baseline recommendation scenarios
        for cat_id, answers, flags, exp_matched, exp_top_ids, exp_top1_score in STEP2C_EXPECTED_BASELINES:
            res = recommend_products(cat_id, answers, flags, limit=10, repositories=repos)
            self.assertEqual(res["matched_count"], exp_matched)
            self.assertEqual([r["id"] for r in res["recommendations"][:len(exp_top_ids)]], exp_top_ids)
            if exp_top1_score is not None:
                self.assertEqual(res["recommendations"][0]["internal_rank_score"], exp_top1_score)

        # 2. Search parity (exact, fuzzy typo, empty+budget filter)
        s_ip = search_catalog("iPhone 16 Pro", repositories=repos)
        ip_fix = STEP3_PARITY_FIXTURES["search_iphone"]
        self.assertEqual(
            [(p["id"], p["match_tier"], p["has_price_radar"], p["radar_lowest_price"]) for p in s_ip["exact_matches"]],
            ip_fix["exact_matches"],
        )
        self.assertEqual([p["id"] for p in s_ip["similar_in_category"]], ip_fix["similar_in_category"])
        self.assertEqual([p["id"] for p in s_ip["cross_brand_alternatives"]], ip_fix["cross_brand_alternatives"])
        self.assertEqual(s_ip["total_matches"], ip_fix["total_matches"])

        s_typo = search_catalog("macbok", repositories=repos)
        self.assertEqual(
            [(p["id"], p["match_tier"]) for p in s_typo["exact_matches"]],
            STEP3_PARITY_FIXTURES["search_typo_macbok"]["exact_matches"],
        )
        self.assertEqual(s_typo["did_you_mean"], STEP3_PARITY_FIXTURES["search_typo_macbok"]["did_you_mean"])

        s_emp = search_catalog("", category_id="laptops", max_price=120000, repositories=repos)
        self.assertEqual([p["id"] for p in s_emp["exact_matches"]], STEP3_PARITY_FIXTURES["search_empty_laptops_120k"]["exact_ids"])

        # 3. Comparison parity
        comp = compare_products("lap-air-m3-13", "lap-nitro-v15", {"priority": "portability"}, repositories=repos)
        self.assertEqual(comp["verdict"]["headline"], STEP3_PARITY_FIXTURES["compare_air_vs_nitro"]["headline"])
        self.assertEqual(
            [(r["key"], r["winner"], r["value_a"], r["value_b"]) for r in comp["rows"]],
            STEP3_PARITY_FIXTURES["compare_air_vs_nitro"]["rows"],
        )

        # 4. Price Radar & Highlights parity
        iphone_prod = repos.products.get_by_id("ph-iphone-16-pro")
        assert iphone_prod
        radar_ip = get_price_radar_for_product(iphone_prod, repositories=repos)
        self.assertEqual(radar_ip["variant_label"], STEP3_PARITY_FIXTURES["radar_iphone"]["variant_label"])
        self.assertEqual(radar_ip["lowest_offer"]["price"], STEP3_PARITY_FIXTURES["radar_iphone"]["lowest_price"])
        self.assertEqual(radar_ip["potential_savings"], STEP3_PARITY_FIXTURES["radar_iphone"]["potential_savings"])
        self.assertEqual(radar_ip["retailer_count"], STEP3_PARITY_FIXTURES["radar_iphone"]["retailer_count"])

        hl = list_price_radar_highlights(repositories=repos)
        hl_fix = STEP3_PARITY_FIXTURES["radar_highlights"]
        self.assertEqual(hl["total"], hl_fix["total"])
        self.assertEqual([x["product"]["id"] for x in hl["items"][:6]], hl_fix["top6_ids"])
        self.assertEqual(hl["quarantined_count"], hl_fix["quarantined_count"])
        self.assertEqual(hl["total_catalog_size"], hl_fix["total_catalog_size"])

        # 5. Best Time to Buy (frozen reference date) & quarantined history parity
        air_prod = repos.products.get_by_id("lap-air-m3-13")
        zen_prod = repos.products.get_by_id("lap-zenbook-14")
        assert air_prod and zen_prod
        t_air = predict_best_time_to_buy(air_prod, current_date=FROZEN_PARITY_DATE, repositories=repos)
        t_fix = STEP3_PARITY_FIXTURES["timing_air_m3"]
        self.assertEqual(t_air["suggested_action"], t_fix["suggested_action"])
        self.assertEqual(t_air["confidence"], t_fix["confidence"])
        self.assertEqual(t_air["expected_discount_period"], t_fix["expected_discount_period"])
        self.assertEqual(t_air["history_summary"], t_fix["history_summary"])
        t_zen = predict_best_time_to_buy(zen_prod, current_date=FROZEN_PARITY_DATE, repositories=repos)
        self.assertTrue(t_zen["is_history_quarantined"])
        self.assertEqual(t_zen["prediction_scope"], "seasonal_only")

        # 6. Today's Tech Discoveries parity
        disc = get_todays_discoveries(repositories=repos)
        self.assertEqual(
            {k: [x["product"]["id"] for x in v] for k, v in disc["buckets"].items()},
            STEP3_PARITY_FIXTURES["discoveries"]["buckets"],
        )
        self.assertEqual([x["product"]["id"] for x in disc["featured_mix"]], STEP3_PARITY_FIXTURES["discoveries"]["featured_mix"])

        # 7. HTTP endpoint contracts parity
        r_rec = client.post(
            "/api/recommend",
            json={"category_id": "smartphones", "answers": {"usage": "photography", "budget": "70k_115k"}, "mandatory_flags": {"budget": True}},
        ).get_json()
        self.assertEqual(
            [(r["id"], r["internal_rank_score"], r["effective_price"]) for r in r_rec["recommendations"][:4]],
            STEP3_PARITY_FIXTURES["http_recommend_smartphones_photo"],
        )
        r_pq = client.get("/api/products?q=Sony&max_price=30000").get_json()
        self.assertEqual([p["id"] for p in r_pq["products"]], STEP3_PARITY_FIXTURES["http_products_sony_30k"])
        self.assertEqual(len(client.get("/api/categories").get_json()["categories"]), 12)
        self.assertEqual(client.get("/api/products/ph-iphone-16-pro").status_code, 200)
        self.assertEqual(client.get("/api/discoveries").status_code, 200)
        self.assertEqual(client.get("/api/price-radar").get_json()["total"], 22)
        self.assertEqual(
            client.post("/api/compare", json={"product_a_id": "lap-air-m3-13", "product_b_id": "lap-zenbook-14", "answers": {"priority": "portability"}}).status_code,
            200,
        )


if __name__ == "__main__":
    unittest.main()
