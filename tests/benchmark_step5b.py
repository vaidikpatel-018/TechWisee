"""Opt-in local profiling. Run from the repository root with the disposable DB configured."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes
import gc
import json
import math
import os
from pathlib import Path
import platform
from statistics import median
import sys
from threading import local
from time import perf_counter
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["TECHWISEE_STORAGE_BACKEND"] = "memory"

from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError

from app import create_app
from backend.db.config import DatabaseConfig, load_migration_database_url
from backend.db.session import create_readonly_engine
from backend.demo_migration import apply_demo_migration
from backend.repositories import create_default_repositories
from benchmark_step5b_data import SyntheticCatalogue
from postgres_test_safety import MIGRATOR, _endpoint
from test_postgres_integration_step4c import PostgresDemoFixture


class BenchmarkFixture(PostgresDemoFixture, unittest.TestCase):
    pass


def verify_development_separation(target):
    url = load_migration_database_url()
    if url.database != "techwisee" or url.username != MIGRATOR or _endpoint(url) != _endpoint(target.url_for(MIGRATOR)):
        raise RuntimeError("Development connection configuration does not match the expected server and role.")
    engine = create_readonly_engine(DatabaseConfig(url=url))
    try:
        with engine.connect() as conn:
            row = conn.execute(text("""
                SELECT current_database(), current_user, inet_server_addr()::text, inet_server_port(),
                       pg_postmaster_start_time(), oid, current_setting('transaction_read_only')
                FROM pg_database WHERE datname = current_database()
            """)).one()
            if row[:2] != ("techwisee", MIGRATOR) or row[2:5] != target._identity[:3] or row[5] == target._identity[3] or row[6] != "on":
                raise RuntimeError("Could not establish separate read-only development database identity.")
    finally:
        engine.dispose()


def process_memory():
    if sys.platform != "win32":
        return {}
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in
            ("peak", "rss", "peak_paged", "paged", "peak_nonpaged", "nonpaged", "pagefile", "peak_pagefile")
        ]

    counters = Counters()
    counters.size = ctypes.sizeof(counters)
    get_process = ctypes.windll.kernel32.GetCurrentProcess
    get_process.restype = wintypes.HANDLE
    get_memory = ctypes.windll.psapi.GetProcessMemoryInfo
    get_memory.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    if not get_memory(get_process(), ctypes.byref(counters), counters.size):
        return {}
    return {"rss_mib": round(counters.rss / 2**20, 1), "process_peak_rss_mib": round(counters.peak / 2**20, 1)}


def summarize(samples):
    times = sorted(s["ms"] for s in samples)
    return {"n": len(samples), "min_ms": times[0], "median_ms": median(times),
            "p95_ms": times[math.ceil(.95 * len(times)) - 1], "max_ms": times[-1],
            "sql": sorted({s["sql"] for s in samples}), "checkouts": sorted({s["checkouts"] for s in samples}),
            "returned": sorted({s["returned"] for s in samples}), "bytes": sorted({s["bytes"] for s in samples}),
            "errors": sum(s["status"] != 200 for s in samples)}


def operations(memory, size):
    if size == 126:
        first, second, exact, partial = "lap-air-m3-13", "lap-nitro-v15", "lap-air-m3-13", "macbok"
    else:
        first, second, exact, partial = "bench-00001", "bench-00013", "X00001", "synthetic laptops"
        first, second = [p["id"] for p in memory.products.list_by_category("laptops", limit=2)]
        exact = memory.products.get_by_id(first)["model"]
    brand = memory.products.get_by_id(first)["brand"]
    return {
        "catalogue": ("/api/products", {"limit": 30}, None, "products"),
        "deep_page": ("/api/products", {"offset": size // 2, "limit": 30}, None, "products"),
        "category_brand": ("/api/products", {"category": "laptops", "brand": brand, "max_price": 200000, "limit": 30}, None, "products"),
        "detail": (f"/api/products/{first}", {}, None, "product"),
        "exact_search": ("/api/search", {"q": exact}, None, "exact_matches"),
        "partial_search": ("/api/search", {"q": partial}, None, "exact_matches"),
        "recommend": ("/api/recommend", {}, {"category_id": "laptops", "answers": {"usage": "programming", "budget": 150000}}, "recommendations"),
        "compare": ("/api/compare", {}, {"product_a_id": first, "product_b_id": second}, "rows"),
        "radar": ("/api/price-radar", {}, None, "items"),
        "radar_category": ("/api/price-radar", {"category": "laptops"}, None, "items"),
        "timing": (f"/api/products/{first}/best-time-to-buy", {}, None, "best_time_to_buy"),
        "discoveries": ("/api/discoveries", {}, None, "featured_mix"),
        "offer_page": None,
    }


class Measurements:
    def __init__(self, engine=None):
        self.engine = engine
        self.local = local()

    def __enter__(self):
        if self.engine is not None:
            event.listen(self.engine, "before_cursor_execute", self.sql)
            event.listen(self.engine, "checkout", self.checkout)
        return self

    def __exit__(self, *_):
        if self.engine is not None:
            event.remove(self.engine, "before_cursor_execute", self.sql)
            event.remove(self.engine, "checkout", self.checkout)

    def sql(self, _conn, _cursor, statement, parameters, _context, _many):
        rows = getattr(self.local, "statements", None)
        if rows is not None:
            rows.append((statement, parameters))

    def checkout(self, *_):
        self.local.checkout_count = getattr(self.local, "checkout_count", 0) + 1

    def request(self, client, repos, operation, size):
        self.local.statements = []
        self.local.checkout_count = 0
        start = perf_counter()
        if operation is None:
            rows = repos.offers.list_active_variant_entries(offset=size // 2, limit=30)
            status, returned, byte_count = 200, len(rows), None
        else:
            path, query, payload, field = operation
            response = client.get(path, query_string=query) if payload is None else client.post(path, json=payload)
            status, byte_count = response.status_code, len(response.data)
            obj = response.get_json().get(field)
            returned = len(obj) if isinstance(obj, list) else int(obj is not None)
        return {"ms": (perf_counter() - start) * 1e3, "status": status,
                "returned": returned, "bytes": byte_count, "sql": len(self.local.statements),
                "checkouts": self.local.checkout_count}


def profile(fixture, memory, size, samples, warmups, concurrency):
    ops = operations(memory, size)
    timings, plans, pool = {}, {}, {}
    for name, repos in (("memory", memory), ("postgres", fixture.repos)):
        app = create_app(repos)
        client = app.test_client()
        engine = fixture.ro_manager.engine if name == "postgres" else None
        timings[name] = {}
        with Measurements(engine) as measure:
            for key, operation in ops.items():
                results = [measure.request(client, repos, operation, size) for _ in range(warmups + samples)]
                summary = summarize(results[warmups:])
                if any(s["status"] != 200 for s in results):
                    raise RuntimeError(f"{name} {key} returned an unexpected HTTP status")
                timings[name][key] = summary
                print(f"{size} {name} {key}: {summary['median_ms']:.1f} ms median", flush=True)
                if engine is not None and key in ("category_brand", "detail", "timing", "offer_page", "radar_category"):
                    queries = list(measure.local.statements)
                    with engine.connect() as conn:
                        measure.local.statements = None
                        plans[key] = [
                            conn.exec_driver_sql("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + statement, params).scalar_one()
                            for statement, params in queries if statement.lstrip().upper().startswith(("SELECT ", "WITH "))
                        ]
                if engine is not None and engine.pool.checkedout():
                    raise RuntimeError("Request leaked a database checkout")
            if engine is not None and concurrency:
                mix = ("partial_search", "recommend", "catalogue", "detail", "radar_category")

                def worker(i):
                    return measure.request(app.test_client(), repos, ops[mix[i % len(mix)]], size)

                for workers in (1, 5, 10, 20):
                    start = perf_counter()
                    with ThreadPoolExecutor(max_workers=workers) as executor:
                        work = list(executor.map(worker, range(20)))
                    pool[workers] = dict(summarize(work), throughput=20 / (perf_counter() - start),
                                         checked_out_after=engine.pool.checkedout())
                    if pool[workers]["checked_out_after"]:
                        raise RuntimeError("Concurrent requests leaked a database checkout")
                # Fail after acquiring a verified connection and exercise Flask teardown.
                def fail_in_view():
                    with fixture.ro_manager.read_session() as session:
                        session.execute(text("SELECT 1"))
                        raise OperationalError(None, None, RuntimeError("synthetic failure"))

                failure_app = create_app(repos)
                failure_app.add_url_rule("/_benchmark_failure", view_func=fail_in_view)
                failure = failure_app.test_client().get("/_benchmark_failure")
                pool["failed_request"] = {"status": failure.status_code, "checked_out_after": engine.pool.checkedout()}
                if pool["failed_request"] != {"status": 503, "checked_out_after": 0}:
                    raise RuntimeError("Failed request cleanup check failed")
    return {"requests": timings, "plans": plans, "concurrency": pool}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", nargs="+", type=int, choices=(126, 3000, 10000), default=[126, 3000, 10000])
    parser.add_argument("--samples", type=int, default=7)
    parser.add_argument("--warmups", type=int, default=2)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--concurrency-size", type=int, choices=(0, 126, 3000, 10000), default=3000)
    args = parser.parse_args()
    if args.samples < 1 or args.warmups < 1:
        parser.error("Sample and warm-up counts must be positive.")
    fixture = BenchmarkFixture()
    report = {"config": {"python": platform.python_version(), "os": platform.platform(),
                         "processor": platform.processor(), "logical_cpus": os.cpu_count(),
                         "samples": args.samples, "warmups": args.warmups, "concurrency_size": args.concurrency_size},
              "sizes": {}}
    ready = False
    try:
        # Validate all targets before Alembic or fixture setup is allowed to write.
        from postgres_test_safety import load_verified_test_database
        target = load_verified_test_database(verify_roles=True)
        verify_development_separation(target)
        with patch("test_postgres_integration_step4c.load_verified_test_database", return_value=target):
            fixture.setUpClass()
        ready = True
        for size in args.sizes:
            fixture.reset_test_catalogue()
            start = perf_counter()
            if size == 126:
                apply_demo_migration(target_db=fixture.test_db_name, confirm_apply=True, database_url=fixture.admin_url)
                memory = create_default_repositories()
            else:
                synthetic = SyntheticCatalogue(size)
                synthetic.seed(fixture)
                memory = synthetic.memory()
                del synthetic
            gc.collect()
            footprint = process_memory()
            with fixture.admin_engine.connect() as conn:
                counts = {table: conn.exec_driver_sql(f"SELECT count(*) FROM public.{table}").scalar_one() for table in
                          ("categories", "product_variants", "product_evaluations", "retailer_offers", "price_observations", "quarantine_records")}
            setup = perf_counter() - start
            print(f"Benchmarking {size} variants with {counts['retailer_offers']} offers and "
                  f"{counts['price_observations']} observations", flush=True)
            fixture.open_read_repositories()
            try:
                result = profile(fixture, memory, size, args.samples, args.warmups, size == args.concurrency_size)
            finally:
                fixture.tearDown()
            result.update(counts=counts, setup_seconds=setup, memory_after_setup=footprint, memory_after_requests=process_memory())
            report["sizes"][size] = result
            args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
            del memory
            gc.collect()
    finally:
        try:
            if ready:
                fixture.reset_test_catalogue()
        finally:
            fixture.doClassCleanups()


if __name__ == "__main__":
    main()
