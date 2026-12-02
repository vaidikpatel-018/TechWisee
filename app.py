"""
TechWisee — Intelligent Electronics Discovery & Decision-Support Platform
Flask application serving the Python recommendation, search, Price Radar,
comparison, and Best Time to Buy APIs alongside the modular SPA frontend.
"""

import os
from flask import Flask, jsonify, render_template, request, send_from_directory

from backend.categories.registry import CATEGORIES, list_categories_summary
from backend.data.catalog import DATA_SOURCE, LAST_UPDATED, PRODUCTS, get_product_by_id, get_products_by_category
from backend.engine.comparator import compare_products
from backend.engine.discoveries import get_todays_discoveries
from backend.engine.price_radar import get_price_radar_for_product, list_price_radar_highlights
from backend.engine.price_timing import predict_best_time_to_buy
from backend.engine.profiler import build_tech_profile
from backend.engine.recommender import recommend_products
from backend.engine.search import rank_products_by_query, search_catalog

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
TEMPLATE_DIR = os.path.join(BASE_DIR, "templates")

app = Flask(__name__, static_folder=STATIC_DIR, template_folder=TEMPLATE_DIR)
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0


@app.after_request
def _no_cache_dev_assets(response):
    if request.path.startswith("/static/js/") or request.path.startswith("/static/css/"):
        response.headers["Cache-Control"] = "no-store, max-age=0"
    return response


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/static/images/<path:filename>")
def serve_image(filename: str):
    local_img_dir = os.path.join(STATIC_DIR, "images")
    local_path = os.path.join(local_img_dir, filename)
    if os.path.isfile(local_path):
        return send_from_directory(local_img_dir, filename)
    return jsonify({"error": "Image not found"}), 404


@app.route("/api/health")
def api_health():
    return jsonify({
        "status": "ok",
        "platform": "TechWisee",
        "total_categories": len(CATEGORIES),
        "total_products": len(PRODUCTS),
        "data_source": DATA_SOURCE,
        "last_updated": LAST_UPDATED,
    })


@app.route("/api/categories")
def api_categories():
    return jsonify({
        "categories": list_categories_summary(),
        "total": len(CATEGORIES),
    })


@app.route("/api/categories/<category_id>")
def api_category_detail(category_id: str):
    cat = CATEGORIES.get(category_id)
    if not cat:
        return jsonify({"error": f"Category '{category_id}' not found."}), 404
    products = get_products_by_category(category_id)
    brands = sorted({p["brand"] for p in products})
    return jsonify({
        "category": cat,
        "product_count": len(products),
        "available_brands": brands,
    })


@app.route("/api/products")
def api_products():
    category_id = request.args.get("category")
    brand = request.args.get("brand")
    max_price = request.args.get("max_price", type=int)
    query = (request.args.get("q") or "").strip()

    items = get_products_by_category(category_id) if category_id else list(PRODUCTS)
    if brand:
        items = [p for p in items if p["brand"].lower() == brand.lower()]
    if max_price is not None:
        items = [p for p in items if p["price"] <= max_price]
    if query:
        items = rank_products_by_query(items, query)
    return jsonify({
        "products": items,
        "total": len(items),
        "is_demo_data": True,
        "data_source": DATA_SOURCE,
    })


@app.route("/api/search")
def api_search():
    query = request.args.get("q", "")
    category_id = request.args.get("category")
    max_price = request.args.get("max_price", type=int)
    return jsonify(search_catalog(query=query, category_id=category_id, max_price=max_price))


@app.route("/api/discoveries")
def api_discoveries():
    return jsonify(get_todays_discoveries())


@app.route("/api/price-radar")
def api_price_radar_list():
    category_id = request.args.get("category")
    query = request.args.get("q")
    return jsonify(list_price_radar_highlights(category_id=category_id, query=query))


@app.route("/api/products/<product_id>")
def api_product_detail(product_id: str):
    product = get_product_by_id(product_id)
    if not product:
        return jsonify({"error": "Product not found"}), 404
    return jsonify({
        "product": product,
        "best_time_to_buy": predict_best_time_to_buy(product),
        "price_radar": get_price_radar_for_product(product),
    })


@app.route("/api/products/<product_id>/best-time-to-buy")
def api_best_time_to_buy(product_id: str):
    product = get_product_by_id(product_id)
    if not product:
        return jsonify({"error": "Product not found"}), 404
    return jsonify({
        "product_id": product_id,
        "best_time_to_buy": predict_best_time_to_buy(product),
    })


@app.route("/api/products/<product_id>/price-radar")
def api_product_price_radar(product_id: str):
    product = get_product_by_id(product_id)
    if not product:
        return jsonify({"error": "Product not found"}), 404
    return jsonify({
        "product_id": product_id,
        "product": product,
        "price_radar": get_price_radar_for_product(product),
    })


@app.route("/api/profile", methods=["POST"])
def api_profile():
    data = request.get_json(silent=True) or {}
    category_id = data.get("category_id")
    if not category_id or category_id not in CATEGORIES:
        return jsonify({"error": "Valid category_id is required."}), 400
    answers = data.get("answers") or {}
    mandatory_flags = data.get("mandatory_flags") or {}
    profile = build_tech_profile(category_id, answers, mandatory_flags)
    return jsonify({"profile": profile})


@app.route("/api/recommend", methods=["POST"])
def api_recommend():
    data = request.get_json(silent=True) or {}
    category_id = data.get("category_id")
    if not category_id or category_id not in CATEGORIES:
        return jsonify({"error": "Valid category_id is required."}), 400
    answers = data.get("answers") or {}
    mandatory_flags = data.get("mandatory_flags") or {}
    limit = int(data.get("limit", 8))
    try:
        result = recommend_products(category_id, answers, mandatory_flags, limit=limit)
        return jsonify(result)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/compare", methods=["POST"])
def api_compare():
    data = request.get_json(silent=True) or {}
    product_a_id = data.get("product_a_id")
    product_b_id = data.get("product_b_id")
    answers = data.get("answers") or {}
    if not product_a_id or not product_b_id:
        return jsonify({"error": "Both product_a_id and product_b_id are required."}), 400
    try:
        comparison = compare_products(product_a_id, product_b_id, answers)
        return jsonify(comparison)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True, use_reloader=False, threaded=True)
