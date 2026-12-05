"""Seeded memory/PostgreSQL parity on the guarded disposable database."""

from contextlib import contextmanager
from datetime import date, datetime, timezone
from functools import partial
import os
from statistics import median
from time import perf_counter
import unittest
from unittest.mock import patch

from sqlalchemy import event, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app import create_app
from backend.categories.registry import CATEGORIES
from backend.db.models import Brand, PriceObservation, ProductEvaluation, ProductVariant
from backend.demo_migration import apply_demo_migration, build_demo_source_manifest, map_and_validate_manifest
from backend.engine.budget_policy import resolve_effective_price
from backend.engine.price_timing import predict_best_time_to_buy
from backend.engine.recommender import recommend_products
from backend.repositories import RepositoryContainer, create_default_repositories
from backend.repositories.exceptions import DataSourceUnavailableError, InvalidRepositoryQueryError
from backend.repositories.in_memory import InMemoryPriceHistoryRepository, InMemoryProductRepository
from backend.repositories.postgres import PostgreSQLPriceHistoryRepository, PostgreSQLProductRepository
from backend.repositories import postgres as postgres_module
from step2b_baseline_fixtures import STEP2C_EXPECTED_BASELINES
from test_postgres_integration_step4c import PostgresDemoFixture


FROZEN_DATE = date(2026, 12, 4)


class _FixtureSession:
    """Expose an uncommitted synthetic fixture through the normal repository queries."""
    def __init__(self, session):
        self.session = session

    @contextmanager
    def read_session(self):
        yield self.session


class PostgresParityStep5ATests(PostgresDemoFixture, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.reset_test_catalogue()
        cls.manifest = build_demo_source_manifest()
        cls.mapped = map_and_validate_manifest(cls.manifest)
        apply_demo_migration(target_db=cls.test_db_name, confirm_apply=True, database_url=cls.admin_url)
        cls.product_specs = {p["id"]: p for p in cls.mapped.product_variants}
        cls.offer_specs = {o["retailer_listing_id"]: o for o in cls.mapped.retailer_offers}
        cls.history_specs = {(o["variant_id"], o["observed_date"]): o for o in cls.mapped.price_observations}
        cls.ids = list(cls.product_specs)

    def setUp(self):
        self.open_read_repositories()
        self.memory = create_default_repositories()
        self.memory_client = create_app(self.memory).test_client()
        self.postgres_client = create_app(self.repos).test_client()
        patcher = patch("app.predict_best_time_to_buy", side_effect=partial(
            predict_best_time_to_buy, current_date=FROZEN_DATE,
        ))
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch("app.recommend_products", side_effect=partial(
            recommend_products, as_of_date=FROZEN_DATE,
        ))
        patcher.start()
        self.addCleanup(patcher.stop)

    def _instant(self, stamp):
        if stamp is None:
            return None
        parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        self.assertIsNotNone(parsed.utcoffset())
        return parsed.astimezone(timezone.utc)

    def _api_payload(self, value, postgres=False):
        if isinstance(value, list):
            return [self._api_payload(item, postgres) for item in value]
        if not isinstance(value, dict):
            return value
        result = dict(value)
        if postgres and "objective_specs" in result and result.get("id") in self.product_specs:
            spec = self.product_specs[result["id"]]
            for key in (
                "family_id", "manufacturer_model_number", "mpn", "gtin_14", "region_code", "variant_label",
                "variant_identity_status", "signature_completeness", "reference_price_currency",
            ):
                self.assertEqual(result.pop(key), spec[key], (spec["id"], key))
            trust = dict(result["trust"])
            self.assertEqual(trust.pop("variant_identity_status"), spec["variant_identity_status"])
            result["trust"] = trust
        if {"retailer", "listing_url", "last_verified"} <= result.keys():
            result["last_verified"] = self._instant(result["last_verified"])
        return {k: self._api_payload(v, postgres) for k, v in result.items()}

    def _request_pair(self, path, *, query=None, payload=None, status=200):
        outputs = []
        for client in (self.memory_client, self.postgres_client):
            response = client.get(path, query_string=query) if payload is None else client.post(path, json=payload)
            self.assertEqual(response.status_code, status, (path, query, payload))
            self.assertTrue(response.is_json, path)
            outputs.append(response.get_json())
        memory, postgres = outputs
        self.assertEqual(self._api_payload(memory), self._api_payload(postgres, postgres=True))
        return memory

    def test_catalogue_order_and_every_product_detail(self):
        catalogue = self._request_pair("/api/products")
        self.assertEqual([p["id"] for p in catalogue["products"]], self.ids)
        self.assertEqual(catalogue["total"], 126)
        self.assertEqual(self._request_pair("/api/health")["total_categories"], 12)
        self.assertEqual(self._request_pair("/api/categories")["total"], 12)
        for pid in self.ids:
            with self.subTest(pid=pid):
                self.assertEqual(self._request_pair(f"/api/products/{pid}")["product"]["id"], pid)
        # Canonical-only and compatibility-inclusive batches retain caller order.
        requested = [self.ids[-1], "missing-test-variant", *self.ids[:-1], self.ids[-1]]
        for legacy in (False, True):
            m = self.memory.products.get_by_ids(requested, include_legacy_specs=legacy)
            p = self.repos.products.get_by_ids(requested, include_legacy_specs=legacy)
            self.assertEqual(list(p), [self.ids[-1], *self.ids[:-1]])
            self.assertEqual(m, self._api_payload(p, postgres=True))
            self.assertTrue(all(("specs" in product) == legacy for product in p.values()))

    def test_category_brand_price_and_pagination(self):
        counts = self.memory.products.get_category_counts()
        self.assertEqual(self.repos.products.get_category_counts(), counts)
        for category in CATEGORIES:
            with self.subTest(category=category):
                meta = self._request_pair(f"/api/categories/{category}")
                self.assertEqual(meta["product_count"], counts[category])
                self.assertEqual(meta["available_brands"], sorted(meta["available_brands"]))
                products = self._request_pair("/api/products", query={"category": category})["products"]
                for brand in meta["available_brands"]:
                    query = {"category": category, "brand": f"  {brand.swapcase()}  "}
                    filtered = self._request_pair("/api/products", query=query)["products"]
                    self.assertEqual([p["id"] for p in filtered], [p["id"] for p in products if p["brand"] == brand])
                ceiling = sorted(p["price"] for p in products)[len(products) // 2]
                filtered = [p for p in products if p["price"] <= ceiling]
                for offset in range(0, len(filtered) + 3, 3):
                    page = self._request_pair("/api/products", query={
                        "category": category, "max_price": ceiling, "offset": offset, "limit": 3,
                    })
                    self.assertEqual(page["products"], filtered[offset:offset + 3])
        for offset in (0, 31, 124, 126):
            page = self._request_pair("/api/products", query={"offset": offset, "limit": 7})
            self.assertEqual([p["id"] for p in page["products"]], self.ids[offset:offset + 7])
        for query in ({"category": "unknown"}, {"brand": "unknown"}, {"max_price": 0}, {"offset": 999}):
            self.assertEqual(self._request_pair("/api/products", query=query)["products"], [])

    def test_unicode_brand_order_and_null_catalogue_positions(self):
        originals = self.memory.products.list_by_category("laptops")
        renames = dict(zip(sorted({p["brand"] for p in originals}), ("Zeta", "ALPHA", "béta", "Éclair")))
        unpositioned = sorted((originals[0]["id"], originals[1]["id"]))
        with Session(self.admin_engine) as session:
            for brand in session.scalars(select(Brand).where(Brand.canonical_name.in_(renames))):
                brand.canonical_name = renames[brand.canonical_name]
            for pid in unpositioned:
                session.get(ProductVariant, pid).catalog_position = None
            session.flush()
            records = sorted(originals, key=lambda p: (
                p["id"] in unpositioned,
                unpositioned.index(p["id"]) if p["id"] in unpositioned else self.ids.index(p["id"]),
            ))
            mem = InMemoryProductRepository([dict(p, brand=renames.get(p["brand"], p["brand"])) for p in records])
            pg = PostgreSQLProductRepository(_FixtureSession(session))
            names = pg.get_brands_by_category("laptops")
            self.assertEqual(names, mem.get_brands_by_category("laptops"))
            self.assertEqual([name for name in names if name in renames.values()], sorted(renames.values()))
            self.assertEqual(pg.count(category_id="laptops", brand=" éCLAIR "), mem.count(category_id="laptops", brand=" éCLAIR "))
            self.assertGreater(pg.count(category_id="laptops", brand=" éCLAIR "), 0)
            for offset in range(0, len(records), 2):
                a = mem.list_by_category("laptops", offset=offset, limit=2)
                b = pg.list_by_category("laptops", offset=offset, limit=2)
                self.assertEqual([p["id"] for p in a], [p["id"] for p in b])
            self.assertEqual([p["id"] for p in pg.list_by_category("laptops", offset=len(records) - 2)], unpositioned)
            # Session close rolls back the synthetic changes.

    def test_mixed_history_order_instant_ties_and_exact_date_filters(self):
        pid = self.ids[0]
        month = date(2025, 1, 1)
        day = date(2025, 1, 2)
        rows = [
            (day, "timestamp", "2025-01-02T14:00:00+05:30", 200),
            (day, "date", None, 300),
            (month, "month", None, 400),
            (day, "timestamp", "2025-01-02T09:00:00+01:00", 100),
            (day, "timestamp", "2025-01-02T08:00:00Z", 500),
        ]
        with Session(self.admin_engine) as session:
            source_id = session.get(ProductVariant, pid).primary_source_id
            for index, (observed, granularity, stamp, price) in enumerate(rows):
                # Distinct retailers would also resolve the unique timestamp key. Use
                # a distinct price type for the second listing at the same instant.
                session.add(PriceObservation(
                    variant_id=pid, source_id=source_id, observed_date=observed, observation_granularity=granularity,
                    observed_at=self._instant(stamp), observed_price_amount=price, is_demo=True, data_origin="demo",
                    verification_status="unverified", price_type="importer_estimate" if index == 4 else "demo_reference",
                ))
            session.flush()
            pg = PostgreSQLPriceHistoryRepository(_FixtureSession(session))
            mem = InMemoryPriceHistoryRepository(active_series={pid: [
                dict(year=observed.year, month=observed.month, observed_date=observed.isoformat(),
                     observation_granularity=granularity, observed_at=stamp, price=price)
                for observed, granularity, stamp, price in rows
            ]})
            for start, end, expected in (
                (month, day, [400, 300, 100, 500, 200]),
                (day, day, [400, 300, 100, 500, 200]),
                (month, month, [400]),
            ):
                self.assertEqual([p["price"] for p in mem.get_history(pid, start_date=start, end_date=end)], expected)
                self.assertEqual([p["price"] for p in pg.get_history(pid, start_date=start, end_date=end)], expected)

    def test_recommendation_fixture_matrix_and_relaxation(self):
        self.assertEqual({fixture[0] for fixture in STEP2C_EXPECTED_BASELINES}, set(CATEGORIES))
        for category, answers, flags, matched, top_ids, top_score in STEP2C_EXPECTED_BASELINES:
            with self.subTest(category=category, answers=answers):
                result = self._request_pair("/api/recommend", payload={
                    "category_id": category, "answers": answers, "mandatory_flags": flags, "limit": 10,
                })
                self.assertEqual(result["matched_count"], matched)
                self.assertEqual([p["id"] for p in result["recommendations"][:len(top_ids)]], top_ids)
                if top_score is not None:
                    self.assertEqual(result["recommendations"][0]["internal_rank_score"], top_score)
        wireless = self._request_pair("/api/recommend", payload={
            "category_id": "headphones", "answers": {"usage": "commute", "connectivity": "wireless"},
            "mandatory_flags": {"connectivity": True},
        })["recommendations"]
        self.assertTrue(wireless)
        self.assertTrue(all(rec["capabilities"]["is_wireless"] for rec in wireless))
        for strict, allow_preview in ((True, False), (True, True), (False, False)):
            with self.subTest(strict=strict, allow_preview=allow_preview):
                result = self._request_pair("/api/recommend", payload={
                    "category_id": "laptops", "answers": {"usage": "gaming", "budget": 1},
                    "mandatory_flags": {"budget": strict}, "include_relaxed_alternatives": True,
                    "allow_budget_violation_preview": allow_preview,
                })
                self.assertEqual(result["recommendations"], [])
                self.assertTrue(result["fallback"]["requires_explicit_approval"])
                self.assertEqual(bool(result["fallback"]["relaxed_alternatives"]), not strict or allow_preview)

    def test_equal_score_and_price_recommendation_tie(self):
        pid = "lap-air-m3-13"
        tie_ids = ["parity-tie-a", "parity-tie-z"]
        spec = {k: v for k, v in self.product_specs[pid].items() if k != "brand_name"}
        product = self.memory.products.get_by_id(pid, include_legacy_specs=False)
        mem = InMemoryProductRepository(self.memory.products.list_all(include_legacy_specs=False)
                                        + [dict(product, id=tie_id) for tie_id in tie_ids])
        with Session(self.admin_engine) as session:
            original = session.get(ProductVariant, pid)
            for tie_id in tie_ids:
                values = dict(spec, id=tie_id, internal_dedup_key=tie_id, catalog_position=None)
                session.add(ProductVariant(
                    **values, brand_id=original.brand_id, primary_source_id=original.primary_source_id,
                ))
            session.flush()
            for tie_id in tie_ids:
                session.add_all([
                    ProductEvaluation(**dict(metric, variant_id=tie_id), source_id=original.primary_source_id)
                    for metric in self.mapped.product_evaluations if metric["variant_id"] == pid
                ])
            session.flush()
            pg = PostgreSQLProductRepository(_FixtureSession(session))
            ties = []
            for products, repos in ((mem, self.memory), (pg, self.repos)):
                result = recommend_products(
                    "laptops", {"usage": "programming"}, {}, limit=20, as_of_date=FROZEN_DATE,
                    repositories=RepositoryContainer(products, repos.offers, repos.price_history),
                )
                tied = [(p["id"], p["internal_rank_score"], p["effective_price"])
                        for p in result["recommendations"] if p["id"] in tie_ids]
                self.assertEqual([p[0] for p in tied], tie_ids[::-1])
                self.assertEqual(tied[0][1:], tied[1][1:])
                ties.append(tied)
            self.assertEqual(*ties)

    def test_search_and_comparison(self):
        queries = [
            self.product_specs["ph-iphone-16-pro"]["full_name"], "iphone", "macbok", "ASUS",
            "televisions", "AW3423DWF", "", "qxzvzzzz", "16 GB RAM",
        ]
        for query in queries:
            with self.subTest(query=query):
                self._request_pair("/api/search", query={"q": query})
        self.assertEqual(self._request_pair("/api/search", query={"q": "qxzvzzzz"})["total_matches"], 0)
        self._request_pair("/api/search", query={"category": "laptops", "max_price": 120000})
        self._request_pair("/api/products", query={"q": "Sony", "max_price": 30000, "limit": 2, "offset": 1})
        pairs = {"headphones": ("hp-ath-m50x", "hp-sony-xm5"), "laptops": ("lap-air-m3-13", "lap-nitro-v15")}
        for category in CATEGORIES:
            products = self.memory.products.list_by_category(category)
            a, b = pairs.get(category, (products[0]["id"], products[1]["id"]))
            with self.subTest(category=category):
                self.assertTrue(self._request_pair("/api/compare", payload={"product_a_id": a, "product_b_id": b})["rows"])

    def _offer(self, offer, *, postgres=False):
        result = dict(offer)
        if postgres:
            spec = self.offer_specs[result.pop("retailer_listing_id")]
            self.assertEqual(result["listing_url"], spec["listing_url"])
            self.assertEqual(result["retailer"], spec["retailer_name"])
            for key in (
                "availability_status", "last_checked_at", "last_verified_at", "offer_scope",
                "seller_id_external", "seller_name", "item_condition", "variant_match_confidence",
                "variant_config_fingerprint", "match_evidence",
            ):
                self.assertEqual(result.pop(key), spec[key])
            self.assertEqual(result.pop("is_available"), spec["availability_status"] in ("in_stock", "limited_stock"))
            self.assertEqual(self._instant(result.pop("source_reported_at")), spec["source_reported_at"])
        result["last_verified"] = self._instant(result["last_verified"])
        return result

    def _history_point(self, pid, point, *, postgres=False):
        result = dict(point)
        if postgres:
            observed = date.fromisoformat(result.pop("observed_date"))
            self.assertEqual(observed, date(result["year"], result["month"], 1))
            spec = self.history_specs[(pid, observed)]
            for field, column in {
                "original_price": "original_price_amount", "observation_granularity": "observation_granularity",
                "observed_at": "observed_at", "retailer_listing_id_snapshot": "retailer_listing_id_snapshot",
                "seller_id_external": "seller_id_external_snapshot", "seller_name": "seller_name_snapshot",
                "item_condition": "item_condition", "price_type": "price_type",
                "variant_config_fingerprint": "variant_config_fingerprint_snapshot",
            }.items():
                self.assertEqual(result.pop(field), spec[column])
            self.assertIsNotNone(self._instant(result.pop("ingested_at")))
        return result

    def test_price_intelligence_and_ordered_batches(self):
        highlights = self._request_pair("/api/price-radar")
        self.assertEqual((highlights["total"], highlights["quarantined_count"]), (22, 2))
        self.assertTrue(highlights["is_demo_data"])
        tied = self._request_pair("/api/products/cam-sony-a7iv/price-radar")["price_radar"]["offers"]
        self.assertEqual([offer["retailer"] for offer in tied if offer["price"] == 184990],
                         ["Croma", "Reliance Digital"])
        self._request_pair("/api/price-radar", query={"category": "smartphones", "q": "Apple"})
        for offset in (0, 7, 21, 22):
            for filters in ({}, {"category_ids": ["smartphones"]}, {"product_ids": list(reversed(self.ids))}):
                a = self.memory.offers.list_active_variant_entries(offset=offset, limit=7, **filters)
                b = self.repos.offers.list_active_variant_entries(offset=offset, limit=7, **filters)
                self.assertEqual([entry["product_id"] for entry in a], [entry["product_id"] for entry in b])

        for options in ({}, {"include_unavailable": False}, {"include_unverified": False}, {"include_quarantined": True}):
            a = self.memory.offers.get_offers_by_product_ids(self.ids, **options)
            b = self.repos.offers.get_offers_by_product_ids(self.ids, **options)
            self.assertEqual(list(a), list(b))
            for pid in a:
                for bundle, postgres in ((a[pid], False), (b[pid], True)):
                    bundle["offers"] = [self._offer(o, postgres=postgres) for o in bundle["offers"]]
                self.assertEqual(a[pid], b[pid], (pid, options))

        requested = list(reversed(self.ids))
        for filters in ({}, {"start_date": "2026-07-15", "end_date": "2026-09-12"}, {"retailer": "Amazon India"}):
            a = self.memory.price_history.get_histories_by_product_ids(requested, **filters)
            b = self.repos.price_history.get_histories_by_product_ids(requested, **filters)
            self.assertEqual(list(a), list(b))
            self.assertEqual(a, {pid: [self._history_point(pid, p, postgres=True) for p in points] for pid, points in b.items()})
        q_pid = "lap-zenbook-14"
        self.assertEqual(self.repos.price_history.get_history(q_pid), [])
        self.assertEqual(self.repos.price_history.count_quarantined_series(), 1)
        self.assertEqual(self.memory.price_history.get_history(q_pid, include_quarantined=True), [
            self._history_point(q_pid, p, postgres=True)
            for p in self.repos.price_history.get_history(q_pid, include_quarantined=True)
        ])
        for pid in self.ids:
            with self.subTest(pid=pid):
                a = resolve_effective_price(self.memory.products.get_by_id(pid), repositories=self.memory, as_of_date=FROZEN_DATE)
                b = resolve_effective_price(self.repos.products.get_by_id(pid), repositories=self.repos, as_of_date=FROZEN_DATE)
                self.assertEqual(a, b)

    def test_offer_page_serializes_only_complete_requested_bundles(self):
        filters = {"offset": 1, "limit": 2, "category_ids": ["smartphones"], "product_ids": self.ids[::-1]}
        expected = self.memory.offers.list_active_variant_entries(**filters)
        self.assertEqual(len(expected), 2)
        with patch.object(postgres_module, "_serialize_offer_row", wraps=postgres_module._serialize_offer_row) as serialize:
            actual = self.repos.offers.list_active_variant_entries(**filters)
        self.assertEqual([item["product_id"] for item in actual], [item["product_id"] for item in expected])
        self.assertEqual(serialize.call_count, sum(len(item["offers"]) for item in expected))
        for a, b in zip(expected, actual):
            self.assertEqual([self._offer(o) for o in a["offers"]], [self._offer(o, postgres=True) for o in b["offers"]])

    def test_discovery_history_counts_match_active_repository_points(self):
        requested = self.ids[::-1] + ["missing-test-variant", self.ids[0]]
        expected = {pid: len(points) for pid, points in self.memory.price_history.get_histories_by_product_ids(requested).items()}
        for repo in (self.memory.price_history, self.repos.price_history):
            actual = repo.count_history_points_by_product_ids(requested)
            self.assertEqual(list(actual), list(expected))
            self.assertEqual(actual, expected)
            self.assertEqual(repo.count_history_points_by_product_ids([]), {})
            self.assertNotIn("lap-zenbook-14", actual)

    def test_discoveries_eligibility_and_api_errors(self):
        discovery = self._request_pair("/api/discoveries")
        self.assertEqual(discovery, self._request_pair("/api/discoveries"))
        cards = [card for bucket in discovery["buckets"].values() for card in bucket]
        ids = [card["product"]["id"] for card in cards]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(set(ids) <= set(self.ids))
        featured_ids = [card["product"]["id"] for card in discovery["featured_mix"]]
        self.assertEqual(len(featured_ids), len(set(featured_ids)))
        self.assertTrue(set(featured_ids) <= set(ids))
        quarantined_offers = set(self.manifest.quarantined_offers)
        quarantined_history = set(self.manifest.quarantined_history)
        self.assertTrue(all(not card["has_price_radar"] for card in cards if card["product"]["id"] in quarantined_offers))
        self.assertTrue(all(not card["has_price_history"] for card in cards if card["product"]["id"] in quarantined_history))
        for path in ("/api/products/missing", "/api/categories/missing", "/api/missing"):
            self.assertIn("error", self._request_pair(path, status=404))
        for query in ({"max_price": "-1"}, {"max_price": "not-a-number"}, {"limit": 0}, {"offset": -1}, {"limit": "x"}):
            self.assertIn("error", self._request_pair("/api/products", query=query, status=400))
        self._request_pair("/api/recommend", payload={"category_id": "missing"}, status=400)
        self._request_pair("/api/compare", payload={}, status=400)
        for repository in (self.memory.price_history, self.repos.price_history):
            with self.assertRaises(InvalidRepositoryQueryError):
                repository.get_histories_by_product_ids(["missing"], start_date="bad")
        with (
            patch.object(InMemoryProductRepository, "_ensure_available", side_effect=DataSourceUnavailableError),
            patch.object(self.ro_manager, "_open_readonly_session", side_effect=OperationalError(None, None, Exception("offline"))),
        ):
            self.assertEqual(self._request_pair("/api/products", status=503), {
                "error": "Product data repository is temporarily unavailable.",
            })

    def test_representative_query_counts_and_timings(self):
        queries, checkouts = [], []

        def on_sql(_conn, _cursor, statement, _params, _context, _many):
            queries.append(statement)

        def on_checkout(*_args):
            checkouts.append(1)

        engine = self.ro_manager.engine
        event.listen(engine, "before_cursor_execute", on_sql)
        event.listen(engine, "checkout", on_checkout)
        try:
            for path, payload, budget in (
                ("/api/products?limit=10", None, 4),
                ("/api/products/lap-air-m3-13", None, 5),
                ("/api/search?q=macbok", None, 7),
                ("/api/recommend", {"category_id": "laptops", "answers": {"usage": "programming", "budget": 100000}}, 3),
                ("/api/price-radar", None, 8),
                ("/api/discoveries", None, 6),
            ):
                with self.subTest(path=path):
                    timings = {}
                    for name, client in (("memory", self.memory_client), ("postgres", self.postgres_client)):
                        samples = []
                        for _ in range(4):
                            queries.clear()
                            checkouts.clear()
                            start = perf_counter()
                            response = client.get(path) if payload is None else client.post(path, json=payload)
                            samples.append(1000 * (perf_counter() - start))
                            self.assertEqual(response.status_code, 200)
                            if name == "postgres":
                                self.assertLessEqual(len(queries), budget)
                                self.assertEqual(len(checkouts), 1)
                                self.assertEqual(engine.pool.checkedout(), 0)
                        timings[name] = median(samples[1:])
                    if os.getenv("TECHWISEE_PARITY_PROFILE") == "1":
                        print(f"PARITY PROFILE {path}: {len(queries)} SQL, {len(checkouts)} checkout, "
                              f"median memory={timings['memory']:.2f} ms PostgreSQL={timings['postgres']:.2f} ms", flush=True)
        finally:
            event.remove(engine, "before_cursor_execute", on_sql)
            event.remove(engine, "checkout", on_checkout)
