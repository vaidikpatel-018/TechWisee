"""
TechWisee Intelligent Catalog Search Engine.

Supports:
- Exact product matches prioritized first.
- Partial searches, model numbers (e.g. 'rtx4070', 'xm5', 'a7iv'), and brand names.
- Typo/spelling-tolerant fuzzy matching via SequenceMatcher.
- Similar products in the same category and cross-brand alternatives.
- Suggested searches and contextual personalization invitations.
"""

from difflib import SequenceMatcher
from functools import lru_cache, partial
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from backend.categories.registry import CATEGORIES
from backend.repositories import (
    OfferRepository,
    ProductRepository,
    RepositoryContainer,
    resolve_repositories,
)


SUGGESTED_QUERIES: List[Dict[str, str]] = [
    {"query": "MacBook Air M3", "label": "MacBook Air M3"},
    {"query": "iPhone 16 Pro", "label": "iPhone 16 Pro"},
    {"query": "OLED TV", "label": "OLED TV"},
    {"query": "Sony XM5", "label": "Sony XM5"},
    {"query": "RTX 4070", "label": "RTX 4070"},
    {"query": "USB-C Monitor", "label": "USB-C Monitor"},
    {"query": "Keychron", "label": "Keychron"},
    {"query": "Camera", "label": "Mirrorless Cameras"},
]

PREVIEW_SUGGESTED_QUERIES: List[Dict[str, str]] = [
    {"query": "Galaxy A56", "label": "Galaxy A56"},
    {"query": "IdeaPad Slim 5", "label": "IdeaPad Slim 5"},
    {"query": "Canon EOS R50", "label": "Canon EOS R50"},
    {"query": "WH-CH720N", "label": "WH-CH720N"},
    {"query": "Logitech G502", "label": "Logitech G502"},
    {"query": "JBL Flip 7", "label": "JBL Flip 7"},
    {"query": "Sony DualSense", "label": "Sony DualSense"},
    {"query": "Camera", "label": "Cameras"},
]

CATEGORY_ALIASES: Dict[str, str] = {
    "laptop": "laptops",
    "laptops": "laptops",
    "notebook": "laptops",
    "macbook": "laptops",
    "phone": "smartphones",
    "phones": "smartphones",
    "smartphone": "smartphones",
    "smartphones": "smartphones",
    "mobile": "smartphones",
    "tv": "televisions",
    "tvs": "televisions",
    "television": "televisions",
    "televisions": "televisions",
    "oled": "televisions",
    "monitor": "monitors",
    "monitors": "monitors",
    "display": "monitors",
    "camera": "cameras",
    "cameras": "cameras",
    "mirrorless": "cameras",
    "headphone": "headphones",
    "headphones": "headphones",
    "earbud": "headphones",
    "earbuds": "headphones",
    "anc": "headphones",
    "mic": "microphones",
    "mics": "microphones",
    "microphone": "microphones",
    "microphones": "microphones",
    "keyboard": "keyboards",
    "keyboards": "keyboards",
    "mouse": "mice",
    "mice": "mice",
    "speaker": "speakers",
    "speakers": "speakers",
    "tablet": "tablets",
    "tablets": "tablets",
    "ipad": "tablets",
    "gaming": "gaming",
    "controller": "gaming",
    "gamepad": "gaming",
}


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _compact(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def _tokens(text: str) -> List[str]:
    return [t for t in re.split(r"[^a-z0-9]+", (text or "").lower()) if t]


def _product_searchable_fields(product: Dict[str, Any]) -> Dict[str, Any]:
    cat_obj = CATEGORIES.get(product["category"], {})
    spec_text = " ".join(str(v) for v in product.get("specs", {}).values() if v is not None)
    highlight_text = " ".join(product.get("highlights", []))
    combined = " ".join([
        product["id"],
        product["brand"],
        product["model"],
        product["full_name"],
        product["category"],
        cat_obj.get("name", ""),
        spec_text,
        highlight_text,
        product.get("description", ""),
    ])
    return {
        "full_name_low": _norm(product["full_name"]),
        "model_low": _norm(product["model"]),
        "brand_low": _norm(product["brand"]),
        "id_low": _norm(product["id"]),
        "cat_low": _norm(f"{product['category']} {cat_obj.get('name', '')}"),
        "specs_low": _norm(spec_text),
        "desc_low": _norm(f"{highlight_text} {product.get('description', '')}"),
        "compact_name": _compact(f"{product['full_name']} {product['id']}"),
        "compact_specs": _compact(spec_text),
        "tokens": list(dict.fromkeys(_tokens(combined))),
        "name_tokens": list(dict.fromkeys(_tokens(f"{product['full_name']} {product['brand']} {product['model']}"))),
    }


def _query_scorer(query: str) -> Callable[[Dict[str, Any]], Tuple[float, str, Optional[str]]]:
    @lru_cache(maxsize=8192)
    def similarity(token: str, candidate: str) -> float:
        return SequenceMatcher(None, token, candidate).ratio()

    return partial(_score_product, q_low=_norm(query), q_compact=_compact(query),
                   q_tokens=_tokens(query), similarity=similarity)


def _descending_number(value: Optional[float]) -> tuple:
    return (1,) if value is None else (0, -value)


def _score_product(
    product: Dict[str, Any], *, q_low: str, q_compact: str, q_tokens: List[str],
    similarity: Callable[[str, str], float],
) -> Tuple[float, str, Optional[str]]:
    """
    Return (score, match_tier, corrected_token_hint).
    Higher score = stronger match. Score == 0 means non-match.
    """
    if not q_low:
        return (1.0, "catalog", None)

    f = _product_searchable_fields(product)
    rating = product.get("rating")

    def rated(score: float) -> float:
        return score + rating if rating is not None else score

    # Tier 1: Exact name / model / ID / exact phrase in name
    if q_low in (f["id_low"], f["full_name_low"], f["model_low"]):
        return (rated(1000.0), "exact", None)
    if q_compact and q_compact in (_compact(product["full_name"]), _compact(product["model"]), _compact(product["id"])):
        return (rated(960.0), "exact", None)
    if len(q_low) >= 3 and q_low in f["full_name_low"]:
        pos_bonus = 40.0 if f["full_name_low"].startswith(q_low) else 20.0
        return (rated(860.0 + pos_bonus), "exact", None)

    # Exact brand or category alias match
    if q_low == f["brand_low"]:
        return (rated(780.0), "exact_brand", None)
    if CATEGORY_ALIASES.get(q_low) == product["category"]:
        return (rated(720.0), "exact_category", None)

    # Spec or description exact substring (e.g. "RTX 4070", "USB-C")
    if len(q_low) >= 2 and (q_low in f["specs_low"] or (len(q_compact) >= 3 and q_compact in f["compact_specs"])):
        return (rated(680.0), "spec_match", None)

    if not q_tokens:
        return (0.0, "none", None)

    # Token-by-token evaluation (supports partial tokens, model numbers, and typos)
    token_scores: List[float] = []
    fuzzy_corrections: List[str] = []
    exact_token_hits = 0
    partial_token_hits = 0
    fuzzy_token_hits = 0

    for qt in q_tokens:
        best_tok_score = 0.0
        best_correction: Optional[str] = None
        qt_compact = _compact(qt)

        # Check exact / substring token hits in name tokens first
        if any(nt == qt for nt in f["name_tokens"]):
            best_tok_score = 120.0
            exact_token_hits += 1
        elif any(nt.startswith(qt) or qt in nt for nt in f["name_tokens"] if len(qt) >= 2):
            best_tok_score = 92.0
            partial_token_hits += 1
        elif qt_compact and len(qt_compact) >= 2 and qt_compact in f["compact_name"]:
            best_tok_score = 95.0
            partial_token_hits += 1
        elif any(t == qt for t in f["tokens"]):
            best_tok_score = 75.0
            exact_token_hits += 1
        elif len(qt) >= 3 and any(qt in t for t in f["tokens"]):
            best_tok_score = 62.0
            partial_token_hits += 1
        elif len(qt) >= 4:
            # Fuzzy typo tolerance against name/brand/model/category tokens
            best_ratio = 0.0
            best_cand = ""
            for cand in f["name_tokens"] + _tokens(f["cat_low"]):
                if abs(len(cand) - len(qt)) > 3:
                    continue
                ratio = similarity(qt, cand)
                if ratio > best_ratio:
                    best_ratio = ratio
                    best_cand = cand
            if best_ratio >= 0.74:
                best_tok_score = 52.0 * best_ratio
                fuzzy_token_hits += 1
                if best_cand and best_cand != qt:
                    best_correction = best_cand

        if best_tok_score > 0:
            token_scores.append(best_tok_score)
            if best_correction:
                fuzzy_corrections.append(best_correction)

    if not token_scores:
        return (0.0, "none", None)

    coverage = len(token_scores) / len(q_tokens)
    # Require strong coverage for multi-word queries so unrelated single common words don't flood
    if len(q_tokens) >= 2 and coverage < 0.5:
        return (0.0, "none", None)
    if len(q_tokens) == 1 and len(q_tokens[0]) <= 2 and exact_token_hits == 0 and partial_token_hits == 0:
        return (0.0, "none", None)

    total_score = rated((sum(token_scores) * coverage) + (exact_token_hits * 30.0))
    if exact_token_hits == len(q_tokens) and coverage == 1.0:
        tier = "exact" if any(t in f["name_tokens"] for t in q_tokens) else "partial"
        total_score += 200.0
    elif fuzzy_token_hits > 0 and exact_token_hits == 0 and partial_token_hits == 0:
        tier = "fuzzy"
    else:
        tier = "partial"

    hint = " ".join(dict.fromkeys(fuzzy_corrections)) if fuzzy_corrections else None
    return (total_score, tier, hint)


def _with_search_meta(
    product: Dict[str, Any],
    tier: str,
    radar: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    offers = radar.get("offers", []) if radar else []
    lowest_radar_price = min((o["price"] for o in offers), default=None) if offers else None
    return {
        **product,
        "match_tier": tier,
        "has_price_radar": bool(radar),
        "radar_lowest_price": lowest_radar_price,
    }


def rank_products_by_query(products: List[Dict[str, Any]], query: str) -> List[Dict[str, Any]]:
    """Filter and rank a list of products with exact matches first and fuzzy fallback."""
    if not (query or "").strip():
        return list(products)
    scored: List[Tuple[float, Dict[str, Any]]] = []
    score_product = _query_scorer(query)
    for p in products:
        score, _, _ = score_product(p)
        if score > 0:
            scored.append((score, p))
    scored.sort(key=lambda pair: (
        -pair[0], _descending_number(pair[1].get("rating")),
        pair[1].get("price") is None, pair[1].get("price"),
    ))
    return [p for _, p in scored]


def search_catalog(
    query: str = "",
    category_id: Optional[str] = None,
    max_price: Optional[int] = None,
    *,
    product_repo: Optional[ProductRepository] = None,
    offer_repo: Optional[OfferRepository] = None,
    repositories: Optional[RepositoryContainer] = None,
) -> Dict[str, Any]:
    """
    Perform structured catalog search backed by `ProductRepository` & `OfferRepository`.
    Uses batch offer lookup instead of per-product N+1 queries.
    """
    repos = resolve_repositories(repositories, product_repo=product_repo, offer_repo=offer_repo)
    prod_meta = repos.products.get_metadata()
    is_demo = bool(prod_meta.get("is_demo_data", True))
    data_origin = prod_meta.get("data_origin", "demo")
    is_preview = bool(prod_meta.get("preview_mode", False))
    suggestions = PREVIEW_SUGGESTED_QUERIES if is_preview else SUGGESTED_QUERIES

    q = (query or "").strip()
    valid_category = bool(category_id and category_id in CATEGORIES)
    pool = (
        repos.products.list_by_category(category_id, max_price=max_price)  # type: ignore[arg-type]
        if valid_category
        else repos.products.list_all(max_price=max_price)
    )

    if not q:
        browse_limit = 24 if (is_preview and valid_category) else 12
        popular = sorted(pool, key=lambda p: (
            _descending_number(p.get("rating")), _descending_number(p.get("review_count")),
        ))[:browse_limit]
        offer_map = (
            repos.offers.get_offers_by_product_ids([p["id"] for p in popular])
            if popular
            else {}
        )
        payload = {
            "query": "",
            "exact_matches": [_with_search_meta(p, "popular", offer_map.get(p["id"])) for p in popular],
            "similar_in_category": [],
            "cross_brand_alternatives": [],
            "primary_category": category_id if valid_category else None,
            "did_you_mean": None,
            "personalization_prompt": (
                {
                    "category_id": category_id,
                    "category_name": CATEGORIES[category_id]["name"],  # type: ignore[index]
                    "title": f"Personalize {CATEGORIES[category_id]['name']} picks",  # type: ignore[index]
                    "description": f"Answer a few quick questions to filter {CATEGORIES[category_id]['name']} by your exact workflow and budget.",  # type: ignore[index]
                    "cta_label": "Find My Match",
                }
                if valid_category
                else {
                    "category_id": None,
                    "category_name": "Electronics",
                    "title": "Not sure which specs matter most?",
                    "description": "Use Find My Match to narrow all 12 categories by real-world usage and strict budget.",
                    "cta_label": "Find My Match",
                }
            ),
            "suggested_queries": suggestions,
            "total_matches": len(popular),
            "is_demo_data": is_demo,
            "data_origin": data_origin,
        }
        if is_preview:
            payload["preview_mode"] = True
            payload["preview_label"] = prod_meta.get("preview_label")
        return payload

    scored_items: List[Tuple[float, str, Optional[str], Dict[str, Any]]] = []
    score_product = _query_scorer(q)
    for p in pool:
        score, tier, hint = score_product(p)
        if score > 0:
            scored_items.append((score, tier, hint, p))

    scored_items.sort(key=lambda item: (
        -item[0], _descending_number(item[3].get("rating")), _descending_number(item[3].get("review_count")),
    ))

    if scored_items and scored_items[0][1] == "exact":
        top_cat = scored_items[0][3]["category"]
        scored_items = [
            item for item in scored_items
            if item[1] in ("exact", "exact_brand", "spec_match")
            or (item[3]["category"] == top_cat and item[0] >= 180.0)
        ]

    top_scored = scored_items[:12]
    matched_ids = {item[3]["id"] for item in top_scored}

    did_you_mean: Optional[str] = None
    if scored_items and all(item[1] == "fuzzy" for item in scored_items[:3]):
        hints = [item[2] for item in scored_items if item[2]]
        if hints:
            did_you_mean = hints[0]

    similar_raw: List[Dict[str, Any]] = []
    other_brand_raw: List[Dict[str, Any]] = []
    primary_cat_id: Optional[str] = category_id if valid_category else None

    if top_scored:
        anchor = top_scored[0][3]
        primary_cat_id = anchor["category"]
        anchor_price = anchor.get("price")
        anchor_brand = anchor["brand"]

        cat_peers = [
            p for p in pool if p["category"] == primary_cat_id and p["id"] not in matched_ids
        ]

        def _peer_rank(peer: Dict[str, Any]) -> tuple:
            rating = peer.get("rating")
            price = peer.get("price")
            if anchor_price is None:
                return _descending_number(rating)
            if price is None:
                return (1, _descending_number(rating))
            distance_cost = (abs(price - anchor_price) / max(anchor_price, 1)) * 3.5
            score = rating * 2.0 - distance_cost if rating is not None else -distance_cost
            return (0, (-score,))

        ranked_peers = sorted(cat_peers, key=_peer_rank)
        similar_raw = ranked_peers[:4]

        similar_ids = {p["id"] for p in similar_raw}
        other_brands = [
            p
            for p in ranked_peers
            if p["brand"].lower() != anchor_brand.lower() and p["id"] not in similar_ids
        ]
        if len(other_brands) < 3:
            other_brands = [p for p in ranked_peers if p["brand"].lower() != anchor_brand.lower()]
        other_brand_raw = other_brands[:4]

    elif not primary_cat_id:
        q_low = _norm(q)
        for alias, cid in CATEGORY_ALIASES.items():
            if SequenceMatcher(None, q_low, alias).ratio() >= 0.72:
                primary_cat_id = cid
                break

    # Single batch offer lookup across all returned search matches & peer strips
    all_out_ids = (
        [item[3]["id"] for item in top_scored]
        + [p["id"] for p in similar_raw]
        + [p["id"] for p in other_brand_raw]
    )
    radar_map = repos.offers.get_offers_by_product_ids(all_out_ids) if all_out_ids else {}

    exact_matches = [
        _with_search_meta(item[3], item[1], radar_map.get(item[3]["id"]))
        for item in top_scored
    ]
    similar_in_category = [
        _with_search_meta(p, "similar", radar_map.get(p["id"]))
        for p in similar_raw
    ]
    cross_brand_alternatives = [
        _with_search_meta(p, "alternative_brand", radar_map.get(p["id"]))
        for p in other_brand_raw
    ]

    cat_meta = CATEGORIES.get(primary_cat_id) if primary_cat_id else None
    personalization_prompt = (
        {
            "category_id": primary_cat_id,
            "category_name": cat_meta["name"],
            "title": f"Tailor {cat_meta['name']} to your exact budget & use",
            "description": (
                f"Answer a quick 60-second {cat_meta['name']} questionnaire so TechWisee can enforce your must-haves and score matches."
            ),
            "cta_label": f"Find My {cat_meta['name']} Match",
        }
        if cat_meta
        else {
            "category_id": None,
            "category_name": "Electronics",
            "title": "Not sure what specs fit your routine?",
            "description": "Try Find My Match to get ranked recommendations across 12 categories with strict budget protection.",
            "cta_label": "Find My Match",
        }
    )

    payload = {
        "query": q,
        "exact_matches": exact_matches,
        "similar_in_category": similar_in_category,
        "cross_brand_alternatives": cross_brand_alternatives,
        "primary_category": primary_cat_id,
        "did_you_mean": did_you_mean,
        "personalization_prompt": personalization_prompt,
        "suggested_queries": suggestions,
        "total_matches": len(scored_items),
        "is_demo_data": is_demo,
        "data_origin": data_origin,
    }
    if is_preview:
        payload["preview_mode"] = True
        payload["preview_label"] = prod_meta.get("preview_label")
    return payload
