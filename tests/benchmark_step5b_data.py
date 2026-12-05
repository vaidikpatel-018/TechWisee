"""Deterministic synthetic data for the guarded Step 5B benchmark only."""

from collections import defaultdict
from copy import deepcopy
from datetime import date, datetime, timedelta
from random import Random

from sqlalchemy import insert, text

from backend.data.catalog import CANONICAL_PRODUCTS
from backend.db.models import (
    Brand, Category, DataSource, ProductEvaluation, ProductFamily,
    ProductVariant, QuarantineRecord, Retailer, RetailerOffer,
)
from backend.demo_migration import build_demo_source_manifest
from backend.demo_migration.mapper import map_and_validate_manifest
from backend.repositories import RepositoryContainer
from backend.repositories.in_memory import InMemoryOfferRepository, InMemoryPriceHistoryRepository, InMemoryProductRepository

SYNTHETIC_SOURCE = "Synthetic Step 5B benchmark"
FIRST_DAY = date(2026, 11, 1)
DAYS_PER_OFFER = {3000: 30, 10000: 2}
RETAILERS = ("Synthetic Direct", "Synthetic Market", "Synthetic Outlet")
STATES = (("in_stock", "In Stock (Demo)"), ("limited_stock", "Limited Stock (Demo)"),
          ("out_of_stock", "Out of Stock"), ("unknown", "Unknown"))


class SyntheticCatalogue:
    def __init__(self, size):
        self.size = size
        self.days = DAYS_PER_OFFER[size]
        self.mapped = map_and_validate_manifest(build_demo_source_manifest())
        inputs = {p["id"]: p for p in CANONICAL_PRODUCTS}
        by_category = defaultdict(list)
        for spec in self.mapped.product_variants:
            by_category[spec["category_id"]].append(spec)
        self.categories = list(by_category)
        self.evals = defaultdict(list)
        for metric in self.mapped.product_evaluations:
            self.evals[metric["variant_id"]].append(metric)
        rng = Random(50502)
        self.products, self.variants = [], []
        for index in range(size):
            category = self.categories[index % len(self.categories)]
            cohort = index // len(self.categories)
            templates = by_category[category]
            template = templates[cohort % len(templates)]
            pid = f"bench-{index:05d}"
            brand = f"Synthetic Brand {cohort % 19:02d}"
            model = f"Synthetic {category} X{index:05d}"
            display = f"{brand} {model}"
            price = max(500, 100 * round(float(template["reference_price_amount"]) * rng.uniform(.68, 1.38) / 100))
            rating = round(rng.uniform(3.7, 4.95), 2)
            reviews = rng.randint(5, 8000)
            desc = f"Synthetic benchmark variant {model}."
            record = deepcopy(inputs[template["id"]])
            record.update(id=pid, brand=brand, model=model, full_name=display, price=price,
                          reference_price_inr=price, rating=rating, review_count=reviews,
                          description=desc, purchase_url=None, data_source=SYNTHETIC_SOURCE)
            self.products.append(record)
            variant = dict(template, id=pid, family_id=f"fam-{pid}", brand_name=brand,
                           model=model, full_name=display, description=desc, purchase_url=None,
                           internal_dedup_key=pid, catalog_position=index, reference_price_amount=price,
                           rating=rating, review_count=reviews, variant_label=f"Synthetic configuration {index}")
            self.variants.append((variant, template["id"]))

    def offer_sets(self):
        for i, record in enumerate(self.products):
            pid = record["id"]
            offers = []
            for n, retailer in enumerate(RETAILERS):
                status, label = STATES[(i + n) % len(STATES)]
                offers.append({
                    "retailer": retailer, "price": record["price"] + (n - 1) * 100, "original_price": None,
                    "listing_url": f"https://example.invalid/benchmark/{pid}/{n}", "availability": label,
                    "last_verified": "2026-11-01T08:00:00+00:00", "currency": "INR",
                    "is_demo": True, "data_origin": "demo", "offer_verification": "unverified",
                    "discount_verified": False, "availability_status": status,
                })
            yield i, pid, offers

    def memory(self):
        active, q_offers, histories, q_history = {}, {}, {}, {}
        for i, pid, offers in self.offer_sets():
            bundle = {"variant_label": f"Synthetic configuration {i}", "offers": offers}
            points = [
                {"year": 2026, "month": 11, "observed_date": (FIRST_DAY + timedelta(days=day)).isoformat(),
                 "observation_granularity": "date", "retailer": offer["retailer"], "price": offer["price"] + day}
                for day in range(self.days) for offer in offers
            ]
            if i % 50:
                active[pid], histories[pid] = bundle, points
            else:
                q_offers[pid] = {"original_entry": bundle, "conflict_reason": "Synthetic benchmark mismatch.",
                                 "conflicting_fields": ["storage_gb"]}
                q_history[pid] = {"history": points, "conflict_reason": "Synthetic benchmark mismatch."}
        categories = {p["id"]: p["category"] for p in self.products}
        return RepositoryContainer(
            InMemoryProductRepository(self.products, data_source=SYNTHETIC_SOURCE),
            InMemoryOfferRepository(active_entries=active, quarantined_entries=q_offers, product_categories=categories),
            InMemoryPriceHistoryRepository(active_series=histories, quarantined_series=q_history),
        )

    def seed(self, fixture):
        # The runner only accepts the existing verified, checkout-guarded fixture.
        fixture.target.check_url(fixture.admin_engine.url)
        with fixture.admin_engine.begin() as conn:
            def bulk(model, rows):
                for start in range(0, len(rows), 1000):
                    conn.execute(insert(model), rows[start:start + 1000])

            def ids(model, key, rows):
                return dict(conn.execute(insert(model).returning(getattr(model, key), model.id), rows).all())

            source = conn.execute(insert(DataSource).returning(DataSource.id), {
                "source_key": "synthetic-step5b", "display_name": SYNTHETIC_SOURCE,
                "source_kind": "demo_seed", "default_data_origin": "demo", "trust_tier": "unverified",
            }).scalar_one()
            bulk(Category, list(self.mapped.categories))
            brands = ids(Brand, "canonical_name", [
                {"canonical_name": name, "slug": name.lower().replace(" ", "-")}
                for name in sorted({x["brand"] for x in self.products})
            ])
            retailers = ids(Retailer, "display_name", [
                {"display_name": name, "slug": name.lower().replace(" ", "-"), "integration_mode": "demo"}
                for name in RETAILERS
            ])
            bulk(ProductFamily, [
                {"id": v["family_id"], "category_id": v["category_id"], "brand_id": brands[v["brand_name"]],
                 "family_name": v["model"], "normalized_name": v["model"].lower()}
                for v, _ in self.variants
            ])
            bulk(ProductVariant, [
                dict({k: val for k, val in v.items() if k != "brand_name"},
                     brand_id=brands[v["brand_name"]], primary_source_id=source)
                for v, _ in self.variants
            ])
            bulk(ProductEvaluation, [
                dict(metric, variant_id=v["id"], source_id=source)
                for v, template_id in self.variants for metric in self.evals[template_id]
            ])
            quarantine = ids(QuarantineRecord, "conflict_dedup_key", [
                {"conflict_dedup_key": f"{scope}:{v['id']}", "variant_id": v["id"], "source_id": source,
                 "entity_scope": scope, "conflict_type": "synthetic_mismatch", "conflicting_fields": ["storage_gb"],
                 "conflict_reason": "Synthetic benchmark mismatch.", "original_payload": {}, "data_origin": "demo"}
                for v, _ in self.variants[::50] for scope in ("offer_bundle", "price_history_series")
            ])
            bulk(RetailerOffer, [
                {"variant_id": pid, "source_id": source, "retailer_id": retailers[offer["retailer"]],
                 "retailer_listing_id": f"synthetic:{pid}:{n}", "listing_url": offer["listing_url"],
                 "offer_scope": "platform_selected", "price_amount": offer["price"],
                 "availability_status": offer["availability_status"], "availability_label": offer["availability"],
                 "source_reported_at": datetime.fromisoformat(offer["last_verified"]), "is_demo": True, "data_origin": "demo",
                 "offer_verification": "unverified", "variant_match_confidence": "demo_illustrative",
                 "is_quarantined": not bool(i % 50),
                 "quarantine_record_id": quarantine.get(f"offer_bundle:{pid}"),
                 "quarantine_entity_scope": None if i % 50 else "offer_bundle"}
                for i, pid, offers in self.offer_sets() for n, offer in enumerate(offers)
            ])
            # Set-based insertion avoids materializing 270,000 DB-bound dictionaries.
            conn.execute(text("""
                INSERT INTO price_observations (
                    variant_id, retailer_id, retailer_offer_id, source_id, is_demo, data_origin, verification_status,
                    is_quarantined, quarantine_record_id, quarantine_entity_scope, observation_granularity,
                    observed_date, observed_price_amount, price_type
                )
                SELECT o.variant_id, o.retailer_id, o.id, o.source_id, true, 'demo', 'unverified',
                    q.id IS NOT NULL, q.id, q.entity_scope, 'date', CAST(:start AS date) + days.n,
                    o.price_amount + days.n, 'listing'
                FROM retailer_offers o CROSS JOIN generate_series(0, :days - 1) AS days(n)
                LEFT JOIN quarantine_records q ON q.variant_id = o.variant_id AND q.entity_scope = 'price_history_series'
                WHERE o.source_id = :source
            """), {"days": self.days, "start": FIRST_DAY, "source": source})
            conn.exec_driver_sql("ANALYZE public.product_variants, public.product_evaluations, public.retailer_offers, public.price_observations, public.quarantine_records, public.brands")
