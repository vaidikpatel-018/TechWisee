"""Loopback-only synthetic price and specification previews."""

from datetime import datetime, timezone
from pathlib import Path

from flask import jsonify, request

from backend.categories.registry import CATEGORIES
from backend.data.compat import format_product_title
from backend.engine.comparator import compare_products
from backend.engine.recommender import recommend_products
from backend.integration.contracts import parse_json, read_json, utc_stamp
from backend.integration.identity_crosswalk import reviewed_rows
from backend.integration.price_provider import BoundedProvider, LocalCollector, project, unavailable
from backend.repositories import RepositoryContainer
from backend.repositories.in_memory import InMemoryOfferRepository, InMemoryPriceHistoryRepository, InMemoryProductRepository


EXTENSION = "techwisee_collector_preview"
LOOPBACK = {"localhost", "127.0.0.1", "::1"}


def _repos(rows):
    products = [{
        "id": row["id"], "name": row["name"], "model": row["name"],
        "full_name": format_product_title(row["brand"], row["name"]),
        "brand": row["brand"],
        "category": row["category"], "objective_specs": row["objective_specs"], "evaluations": {},
        "data_origin": "external", "is_demo": False, "spec_verification": "verified", "price": None,
        "publication": {"eligible": True, "capabilities": {"objective_specifications": True,
            "specification_comparison": row["grants"]["comparison"], "personalized_recommendations": row["grants"]["recommendations"],
            "verified_current_prices": False, "retailer_purchase_links": False}},
    } for row in rows]
    return RepositoryContainer(InMemoryProductRepository(products), InMemoryOfferRepository({}, {}),
                               InMemoryPriceHistoryRepository({}, {}))


class SyntheticPreview:
    def __init__(self, *, provider, crosswalk, clock, deadline=0.7):
        self.provider = BoundedProvider(provider, deadline)
        self.crosswalk = crosswalk
        self.clock = clock

    def close(self):
        return self.provider.close()

    def inventory(self):
        try:
            return reviewed_rows(self.crosswalk(), self.clock())
        except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
            return None

    def prices(self, chosen, purpose):
        quotes, failure = self.provider.lookup([row["listing"] for row in chosen], purpose)
        current = self.inventory() or {}
        result = {}
        grant = "recommendations" if purpose == "recommendation" else "comparison"
        for row in chosen:
            product_id = row["id"]
            listing = row["listing"]
            latest = current.get(product_id)
            if not latest or not latest["grants"][grant] or latest["listing"] != listing or (
                latest["objective_specs"] != row["objective_specs"]
            ):
                result[product_id] = unavailable("permission_denied")
                continue
            quote = quotes.get(listing)
            result[product_id] = (unavailable(failure) if quote is None else
                project(quote, listing, self.clock(), allow_history=latest["grants"]["history"]))
        return result

    def recommend(self, category, answers, flags, rows):
        eligible = [row for row in rows.values() if row["category"] == category and row["grants"]["recommendations"]]
        spec_answers = {key: value for key, value in answers.items() if key != "budget"}
        spec_flags = {key: value for key, value in flags.items() if key != "budget"}
        ranked = recommend_products(category, spec_answers, spec_flags, limit=5, repositories=_repos(eligible))
        shortlist = ranked["recommendations"]
        prices = self.prices([rows[item["id"]] for item in shortlist], "recommendation")
        return {
            "schema_version": 1, "synthetic": True, "priced_catalogue": False, "shortlist_limit": 5,
            "price_basis": "specification_shortlist_only",
            "specification_shortlist": [{key: item[key] for key in ("id", "model", "rank", "reasons", "compromise_note")}
                                       for item in shortlist],
            "prices": prices, "strict_budget_requested": flags.get("budget") is True,
            "budget_eligible_ids": [],
            "budget_note": "Synthetic observations do not qualify for budget matching.",
        }

    def compare(self, ids, rows):
        selected = [rows.get(product_id) for product_id in ids]
        if any(row is None or not row["grants"]["comparison"] for row in selected):
            raise ValueError("Two eligible fixture products are required")
        compared = compare_products(*ids, repositories=_repos(selected))
        return {"schema_version": 1, "synthetic": True, "product_ids": ids,
                "comparison": {key: compared[key] for key in ("category_id", "category_name", "product_a", "product_b",
                                                               "rows", "key_differences", "advantages", "verdict")},
                "prices": self.prices(selected, "comparison")}

    def preview_catalog(self, rows):
        eligible = [row for row in rows.values() if row["grants"]["private_preview"]][:5]
        prices = self.prices(eligible, "recommendation") if eligible else {}
        products = []
        for row in eligible:
            products.append({
                "id": row["id"],
                "name": row["name"],
                "full_name": format_product_title(row["brand"], row["name"]),
                "model": row["name"],
                "brand": row["brand"],
                "category": row["category"],
                "description": "Synthetic local test fixture for private collector preview.",
                "image": "/static/images/placeholder-product.svg",
                "specs": dict(row["objective_specs"]),
                "objective_specs": dict(row["objective_specs"]),
                "is_demo": False,
                "synthetic": True,
                "price": None,
                "effective_price": None,
                "collector_price": prices.get(row["id"], unavailable("no_eligible_source")),
                "publication": {
                    "eligible": True,
                    "capabilities": {
                        "objective_specifications": True,
                        "specification_comparison": bool(row["grants"]["comparison"]),
                        "personalized_recommendations": bool(row["grants"]["recommendations"]),
                        "verified_current_prices": False,
                        "retailer_purchase_links": False,
                    },
                },
                "highlights": [],
                "caveats": [],
            })
        return products


def build_preview(environ):
    fixed = environ.get("TECHWISEE_COLLECTOR_FIXTURE_AS_OF")
    if fixed:
        stamp = utc_stamp(fixed)
        clock = lambda: stamp
    else:
        clock = lambda: datetime.now(timezone.utc)
    source = environ.get("TECHWISEE_COLLECTOR_CROSSWALK")
    path = Path(source).resolve() if source else None

    def load_crosswalk():
        if path is None:
            raise ValueError("Fixture crosswalk is unavailable")
        return read_json(path)

    return SyntheticPreview(provider=LocalCollector(environ.get("TECHWISEE_COLLECTOR_ROOT"), clock),
                            crosswalk=load_crosswalk, clock=clock)


def _is_loopback():
    # Trust the actual peer and loopback Host, never client-supplied forwarding headers.
    host = request.host
    local_host = host.split("]")[0][1:] if host.startswith("[") else host.split(":")[0]
    return request.remote_addr in {"127.0.0.1", "::1", "::ffff:127.0.0.1"} and local_host in LOOPBACK


def register(app, preview):
    app.extensions[EXTENSION] = preview

    def invoke(purpose):
        if not _is_loopback():
            return jsonify({"error": "Synthetic preview is available on loopback only."}), 403
        if request.content_length is None or not 1 <= request.content_length <= 16 * 1024 or not request.is_json:
            return jsonify({"error": "Expected bounded diagnostic JSON."}), 400
        try:
            payload = parse_json(request.stream.read(16 * 1024 + 1), 16 * 1024)
            if not isinstance(payload, dict):
                raise ValueError("Expected an object")
            rows = preview.inventory()
            if rows is None:
                return jsonify({"error": "Fixture authority is unavailable.", "synthetic": True}), 503
            if purpose == "comparison":
                ids = payload.get("product_ids")
                if (not isinstance(ids, list) or len(ids) != 2 or not all(isinstance(value, str) for value in ids)
                        or len(set(ids)) != 2):
                    raise ValueError("Expected two distinct IDs")
                result = preview.compare(ids, rows)
            else:
                category, answers, flags = payload.get("category_id"), payload.get("answers", {}), payload.get("mandatory_flags", {})
                if (not isinstance(category, str) or category not in CATEGORIES or not isinstance(answers, dict)
                        or not isinstance(flags, dict) or any(type(value) is not bool for value in flags.values())):
                    raise ValueError("Invalid recommendation inputs")
                result = preview.recommend(category, answers, flags, rows)
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            return jsonify({"error": "Invalid synthetic preview request."}), 400
        response = jsonify(result)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/diagnostic/collector/preview")
    def collector_preview_catalog():
        if not _is_loopback():
            return jsonify({"error": "Synthetic preview is available on loopback only."}), 403
        rows = preview.inventory()
        if rows is None:
            return jsonify({"error": "Fixture authority is unavailable.", "synthetic": True}), 503
        response = jsonify({
            "schema_version": 1,
            "synthetic": True,
            "enabled": True,
            "label": "Synthetic Collector Preview (local test fixtures)",
            "products": preview.preview_catalog(rows),
        })
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/diagnostic/collector/recommend")
    def collector_recommendation():
        return invoke("recommendation")

    @app.post("/api/diagnostic/collector/compare")
    def collector_comparison():
        return invoke("comparison")
