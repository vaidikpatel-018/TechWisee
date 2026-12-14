"""
TechWisee — Intelligent Electronics Discovery & Decision-Support Platform.

Flask application factory serving the Python recommendation, search, Price Radar,
comparison, and Best Time to Buy APIs alongside the modular SPA frontend. All data
access runs through the injected RepositoryContainer (no direct legacy data imports).
"""

import os
from typing import Optional
from flask import Flask, jsonify, render_template, request, send_from_directory

from backend.categories.registry import CATEGORIES, list_categories_summary
from backend.engine.comparator import compare_products
from backend.engine.discoveries import get_todays_discoveries
from backend.engine.price_radar import get_price_radar_for_product, list_price_radar_highlights
from backend.engine.price_timing import predict_best_time_to_buy
from backend.engine.profiler import build_tech_profile
from backend.engine.recommender import ALGORITHM_VERSION, recommend_diagnostic_products, recommend_products
from backend.engine.search import rank_products_by_query, search_catalog
from backend.normalization.public_beta_images import PREVIEW_IMAGE_DIR
from backend.db.session import bind_session_teardown
from backend.repositories import (
    APP_EXTENSION_KEY,
    DB_MANAGER_EXTENSION_KEY,
    InvalidRepositoryQueryError,
    RepositoryContainer,
    RepositoryError,
    create_configured_repositories,
    create_default_repositories,
    resolve_repositories,
)
from backend.repositories.in_memory import InMemoryOfferRepository, InMemoryPriceHistoryRepository, InMemoryProductRepository

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
TEMPLATE_DIR = os.path.join(BASE_DIR, "templates")


def create_app(repositories: Optional[RepositoryContainer] = None, *, collector_preview=None) -> Flask:
    """Create and configure a Flask application backed by `repositories`."""
    application = Flask(__name__, static_folder=STATIC_DIR, template_folder=TEMPLATE_DIR)
    application.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0
    collector_mode = os.environ.get("TECHWISEE_COLLECTOR_PRICING", "off")
    if collector_mode not in {"off", "synthetic_preview"} or (collector_mode == "off" and collector_preview is not None):
        raise ValueError("Invalid collector preview configuration")
    if collector_mode == "synthetic_preview":
        if (os.environ.get("TECHWISEE_STORAGE_BACKEND", "memory") != "memory"
                or os.environ.get("TECHWISEE_CATALOGUE_MODE", "default") != "default"
                or os.environ.get("TECHWISEE_CATALOGUE_PREVIEW")):
            raise ValueError("Collector preview requires the default memory catalogue")
        repositories = repositories or create_default_repositories()
        if (type(repositories.products) is not InMemoryProductRepository
                or type(repositories.offers) is not InMemoryOfferRepository
                or type(repositories.price_history) is not InMemoryPriceHistoryRepository
                or repositories.products.is_private_preview
                or repositories.products.get_metadata().get("catalogue_mode") == "real_only"):
            raise ValueError("Collector preview is isolated from other catalogue modes")
        from backend.integration.preview import build_preview, register
        register(application, collector_preview or build_preview(os.environ))
    if repositories is not None:
        container = repositories
        managers = []
        seen_ids = set()
        for repo in (container.products, container.offers, container.price_history):
            mgr = getattr(repo, "session_manager", None)
            if mgr is not None and id(mgr) not in seen_ids:
                seen_ids.add(id(mgr))
                managers.append(mgr)
    else:
        container, session_mgr = create_configured_repositories()
        managers = [session_mgr] if session_mgr is not None else []

    application.extensions[APP_EXTENSION_KEY] = container
    if managers:
        application.extensions[DB_MANAGER_EXTENSION_KEY] = managers[0]
        for mgr in managers:
            bind_session_teardown(application, mgr)  # type: ignore[arg-type]

    def _repos() -> RepositoryContainer:
        return resolve_repositories(application.extensions.get(APP_EXTENSION_KEY))

    private_preview = (
        isinstance(container.products, InMemoryProductRepository)
        and container.products.is_private_preview
    )
    if private_preview:
        @application.before_request
        def _require_local_preview():
            if request.remote_addr not in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
                return jsonify({"error": "Private catalogue preview is restricted to loopback clients."}), 403

    @application.after_request
    def _no_cache_dev_assets(response):
        if request.path.startswith("/static/js/") or request.path.startswith("/static/css/"):
            response.headers["Cache-Control"] = "no-store, max-age=0"
        return response

    @application.route("/")
    def index():
        host = request.host or ""
        local_host = host.split("]")[0][1:] if host.startswith("[") else host.split(":")[0]
        collector_preview_enabled = (
            "techwisee_collector_preview" in application.extensions
            and request.remote_addr in ("127.0.0.1", "::1", "::ffff:127.0.0.1")
            and local_host in ("localhost", "127.0.0.1", "::1")
        )
        return render_template("index.html", collector_preview_enabled=collector_preview_enabled)

    @application.route("/static/images/<path:filename>")
    def serve_image(filename: str):
        local_img_dir = os.path.join(STATIC_DIR, "images")
        local_path = os.path.join(local_img_dir, filename)
        if os.path.isfile(local_path):
            return send_from_directory(local_img_dir, filename)
        return jsonify({"error": "Image not found"}), 404

    @application.route("/api/preview/photo/<product_id>")
    def serve_preview_photo(product_id: str):
        products = _repos().products
        if private_preview:
            product = products.get_by_id(product_id)
            if product and product.get("image_attribution"):
                response = send_from_directory(PREVIEW_IMAGE_DIR, f"{product_id}.jpg", mimetype="image/jpeg")
                response.cache_control.private = True
                return response
        return jsonify({"error": "Image not found"}), 404

    @application.route("/api/health")
    def api_health():
        repos = _repos()
        meta = repos.products.get_metadata()
        payload = {
            "status": "ok",
            "platform": "TechWisee",
            "total_categories": len(CATEGORIES),
            "total_products": repos.products.count(),
            "schema_version": meta["schema_version"],
            "recommender_version": ALGORITHM_VERSION,
            "data_source": meta["data_source"],
            "data_origin": meta["data_origin"],
            "last_updated": meta["last_updated"],
        }
        if meta.get("preview_mode"):
            payload["preview_mode"] = True
            payload["preview_label"] = meta.get("preview_label")
        if meta.get("catalogue_mode"):
            payload["catalogue_mode"] = meta.get("catalogue_mode")
        return jsonify(payload)

    @application.route("/api/categories")
    def api_categories():
        return jsonify({
            "categories": list_categories_summary(),
            "total": len(CATEGORIES),
        })

    @application.route("/api/categories/<category_id>")
    def api_category_detail(category_id: str):
        cat = CATEGORIES.get(category_id)
        if not cat:
            return jsonify({"error": f"Category '{category_id}' not found."}), 404
        repos = _repos()
        return jsonify({
            "category": cat,
            "product_count": repos.products.count(category_id=category_id),
            "available_brands": repos.products.get_brands_by_category(category_id),
        })

    @application.route("/api/products")
    def api_products():
        repos = _repos()
        meta = repos.products.get_metadata()
        category_id = request.args.get("category")
        brand = request.args.get("brand")
        raw_max_price = request.args.get("max_price")
        max_price = None
        if raw_max_price is not None and raw_max_price != "":
            try:
                max_price = int(raw_max_price)
            except ValueError:
                return jsonify({"error": "max_price must be an integer."}), 400
        raw_offset = request.args.get("offset", default="0")
        raw_limit = request.args.get("limit")
        try:
            offset = int(raw_offset)
            limit = int(raw_limit) if raw_limit is not None and raw_limit != "" else None
        except ValueError:
            return jsonify({"error": "offset and limit must be integers."}), 400

        query = (request.args.get("q") or "").strip()

        if query:
            # Filter before text search while validating pagination cleanly
            if offset < 0 or (limit is not None and limit <= 0):
                raise InvalidRepositoryQueryError("Invalid pagination offset or limit.")
            items = (
                repos.products.list_by_category(category_id, brand=brand, max_price=max_price)
                if category_id
                else repos.products.list_all(brand=brand, max_price=max_price)
            )
            items = rank_products_by_query(items, query)
            if limit is not None:
                items = items[offset : offset + limit]
            elif offset:
                items = items[offset:]
        else:
            items = (
                repos.products.list_by_category(
                    category_id, brand=brand, max_price=max_price, offset=offset, limit=limit
                )
                if category_id
                else repos.products.list_all(
                    brand=brand, max_price=max_price, offset=offset, limit=limit
                )
            )

        payload = {
            "products": items,
            "total": len(items),
            "is_demo_data": bool(meta["is_demo_data"]),
            "data_origin": meta["data_origin"],
            "data_source": meta["data_source"],
        }
        if meta.get("preview_mode"):
            payload["preview_mode"] = True
            payload["preview_label"] = meta.get("preview_label")
        if meta.get("catalogue_mode"):
            payload["catalogue_mode"] = meta.get("catalogue_mode")
        return jsonify(payload)

    @application.route("/api/search")
    def api_search():
        query = request.args.get("q", "")
        category_id = request.args.get("category")
        max_price = request.args.get("max_price", type=int)
        return jsonify(
            search_catalog(
                query=query,
                category_id=category_id,
                max_price=max_price,
                repositories=_repos(),
            )
        )

    @application.route("/api/discoveries")
    def api_discoveries():
        return jsonify(get_todays_discoveries(repositories=_repos()))

    @application.route("/api/price-radar")
    def api_price_radar_list():
        category_id = request.args.get("category")
        query = request.args.get("q")
        return jsonify(
            list_price_radar_highlights(
                category_id=category_id,
                query=query,
                repositories=_repos(),
            )
        )

    @application.route("/api/products/<product_id>")
    def api_product_detail(product_id: str):
        repos = _repos()
        product = repos.products.get_by_id(product_id)
        if not product:
            return jsonify({"error": "Product not found"}), 404
        return jsonify({
            "product": product,
            "best_time_to_buy": predict_best_time_to_buy(product, repositories=repos),
            "price_radar": get_price_radar_for_product(product, repositories=repos),
        })

    @application.route("/api/products/<product_id>/best-time-to-buy")
    def api_best_time_to_buy(product_id: str):
        repos = _repos()
        product = repos.products.get_by_id(product_id)
        if not product:
            return jsonify({"error": "Product not found"}), 404
        return jsonify({
            "product_id": product_id,
            "best_time_to_buy": predict_best_time_to_buy(product, repositories=repos),
        })

    @application.route("/api/products/<product_id>/price-radar")
    def api_product_price_radar(product_id: str):
        repos = _repos()
        product = repos.products.get_by_id(product_id)
        if not product:
            return jsonify({"error": "Product not found"}), 404
        return jsonify({
            "product_id": product_id,
            "product": product,
            "price_radar": get_price_radar_for_product(product, repositories=repos),
        })

    @application.route("/api/profile", methods=["POST"])
    def api_profile():
        data = request.get_json(silent=True) or {}
        category_id = data.get("category_id")
        if not category_id or category_id not in CATEGORIES:
            application.logger.warning("POST /api/profile rejected invalid category_id=%r", category_id)
            return jsonify({"error": "Valid category_id is required."}), 400
        answers = data.get("answers")
        mandatory_flags = data.get("mandatory_flags")
        if answers is not None and not isinstance(answers, dict):
            return jsonify({"error": "answers must be a JSON object."}), 400
        if mandatory_flags is not None and not isinstance(mandatory_flags, dict):
            return jsonify({"error": "mandatory_flags must be a JSON object."}), 400
        try:
            profile = build_tech_profile(category_id, answers or {}, mandatory_flags or {})
            return jsonify({"profile": profile})
        except Exception as exc:
            application.logger.exception("POST /api/profile failed for category_id=%s", category_id)
            return jsonify({"error": str(exc)}), 400

    @application.route("/api/recommend", methods=["POST"])
    def api_recommend():
        data = request.get_json(silent=True) or {}
        category_id = data.get("category_id")
        if not category_id or category_id not in CATEGORIES:
            application.logger.warning("POST /api/recommend rejected invalid category_id=%r", category_id)
            return jsonify({"error": "Valid category_id is required."}), 400
        answers = data.get("answers")
        mandatory_flags = data.get("mandatory_flags")
        if answers is not None and not isinstance(answers, dict):
            return jsonify({"error": "answers must be a JSON object."}), 400
        if mandatory_flags is not None and not isinstance(mandatory_flags, dict):
            return jsonify({"error": "mandatory_flags must be a JSON object."}), 400
        try:
            raw_limit = data.get("limit", 8)
            limit = int(8 if raw_limit is None else raw_limit)
            include_relaxed = bool(data.get("include_relaxed_alternatives", False))
            allow_budget_preview = bool(data.get("allow_budget_violation_preview", False))
            result = recommend_products(
                category_id,
                answers or {},
                mandatory_flags or {},
                limit=limit,
                include_relaxed_alternatives=include_relaxed,
                allow_budget_violation_preview=allow_budget_preview,
                repositories=_repos(),
            )
            return jsonify(result)
        except (ValueError, TypeError) as exc:
            application.logger.warning("POST /api/recommend bad input for category_id=%s: %s", category_id, exc)
            return jsonify({"error": str(exc)}), 400
        except RepositoryError:
            raise
        except Exception as exc:
            application.logger.exception("POST /api/recommend failed for category_id=%s", category_id)
            return jsonify({"error": "Unable to complete recommendations right now."}), 500

    @application.route("/api/diagnostic/recommend", methods=["POST"])
    def api_diagnostic_recommend():
        if os.environ.get("TECHWISEE_STORAGE_BACKEND", "memory").strip().lower() != "memory":
            return jsonify({"error": "Diagnostic recommendation preview is restricted to memory backend."}), 403
        if request.remote_addr not in ("127.0.0.1", "::1", "::ffff:127.0.0.1", None):
            return jsonify({"error": "Diagnostic recommendation preview is restricted to loopback clients."}), 403
        repos = _repos()
        meta = repos.products.get_metadata() or {}
        if getattr(repos.products, "session_manager", None) is not None or not meta.get("preview_mode") or meta.get("data_origin") != "external":
            return jsonify({"error": "Diagnostic recommendation preview requires local external preview mode."}), 403

        data = request.get_json(silent=True) or {}
        category_id = data.get("category_id")
        if not category_id:
            return jsonify({"error": "category_id is required."}), 400
        answers = data.get("answers", {})
        mandatory_flags = data.get("mandatory_flags", {})
        if not isinstance(answers, dict) or (mandatory_flags is not None and not isinstance(mandatory_flags, dict)):
            return jsonify({"error": "answers and mandatory_flags must be JSON objects."}), 400
        try:
            raw_limit = data.get("limit", 8)
            limit = int(8 if raw_limit is None else raw_limit)
            result = recommend_diagnostic_products(
                category_id,
                answers,
                mandatory_flags or {},
                limit=limit,
                repositories=repos,
            )
            return jsonify(result)
        except PermissionError as exc:
            return jsonify({"error": str(exc)}), 403
        except (ValueError, TypeError) as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception:
            application.logger.exception("POST /api/diagnostic/recommend failed for category_id=%s", category_id)
            return jsonify({"error": "Unable to complete diagnostic recommendation check right now."}), 500

    @application.route("/api/compare", methods=["POST"])
    def api_compare():
        data = request.get_json(silent=True) or {}
        product_a_id = data.get("product_a_id")
        product_b_id = data.get("product_b_id")
        answers = data.get("answers")
        if not product_a_id or not product_b_id:
            return jsonify({"error": "Both product_a_id and product_b_id are required."}), 400
        if answers is not None and not isinstance(answers, dict):
            return jsonify({"error": "answers must be a JSON object."}), 400
        try:
            comparison = compare_products(product_a_id, product_b_id, answers or {}, repositories=_repos())
            return jsonify(comparison)
        except ValueError as exc:
            application.logger.warning("POST /api/compare validation error (%s vs %s): %s", product_a_id, product_b_id, exc)
            return jsonify({"error": str(exc)}), 400
        except RepositoryError:
            raise
        except Exception:
            application.logger.exception("POST /api/compare failed (%s vs %s)", product_a_id, product_b_id)
            return jsonify({"error": "Unable to complete comparison right now."}), 500

    @application.errorhandler(InvalidRepositoryQueryError)
    def handle_invalid_repo_query(err):
        application.logger.warning("Invalid repository query on %s: %s", request.path, err)
        if request.path.startswith("/api/"):
            return jsonify({"error": str(err)}), 400
        return render_template("index.html"), 400

    @application.errorhandler(RepositoryError)
    def handle_repo_unavailable(err):
        application.logger.error("Repository outage on %s: %s", request.path, err)
        if request.path.startswith("/api/"):
            return jsonify({"error": "Product data repository is temporarily unavailable."}), 503
        return render_template("index.html"), 503

    @application.errorhandler(404)
    def handle_404(err):
        if request.path.startswith("/api/"):
            return jsonify({"error": f"API endpoint '{request.path}' not found."}), 404
        return render_template("index.html"), 404

    @application.errorhandler(500)
    def handle_500(err):
        application.logger.exception("Unhandled server error on %s", request.path)
        if request.path.startswith("/api/"):
            return jsonify({"error": "Internal server error while processing your request."}), 500
        return render_template("index.html"), 500

    return application


app = create_app()


if __name__ == "__main__":
    try:
        app.run(host="127.0.0.1", port=5000, debug=True, use_reloader=False, threaded=True)
    finally:
        preview = app.extensions.get("techwisee_collector_preview")
        if preview is not None:
            preview.close()
